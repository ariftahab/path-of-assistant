from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.config import get_settings
from app.item_parser import is_poe_item_text, parse_poe2_items
from app.passive_tree import get_passive_tree
from app.sessions import session_store

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent
TMP_UPLOADS_DIR = BACKEND_DIR / "data" / "tmp_uploads"

_IMAGE_EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

# asyncio.StreamReader defaults to a 64KB line-buffer limit; a single
# stream-json event line (e.g. a big tool result or long assistant turn)
# can exceed that and raise "Separator is not found, and chunk exceed the
# limit" (asyncio.LimitOverrunError), killing the whole CLI turn.
CLI_STREAM_READ_LIMIT = 16 * 1024 * 1024


def _resolve_python_exe() -> str:
    win_py = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
    if win_py.exists():
        return str(win_py)
    unix_py = BACKEND_DIR / ".venv" / "bin" / "python"
    if unix_py.exists():
        return str(unix_py)
    return sys.executable


PYTHON_EXE = _resolve_python_exe()

BASE_SYSTEM_PROMPT = """You are an expert Path of Exile 2 (PoE 2) build strategist, mechanics specialist, and gear advisor.

## Your Live PoE 2 Tools (Use Them Autonomously!)
You have FULL multi-turn tool access — NEVER guess or say "I don't have data" without searching first!

1. **Deterministic PoE 2 Local CLI (`{shell_tool}`)** — working directory is already `backend/`. Run with `{python_exe} scripts/poe2_tool.py ...`:
   - `tree-search --query "<keywords>" [--type keystone|notable|ascendancy|all] [--class-origin Ranger]` → Search all 5,422 PoE 2 v1.0 passive nodes with exact stats & point distance.
   - `tree-path --start <ClassOrNode> --targets "<Node1>" "<Node2>"` → Exact BFS shortest-path passive point cost + summed route stats.
   - `tree-nearby --anchor <ClassOrNode> --max-distance 8 [--filter "<stat>"]` → Closest Keystones & Notables.
   - `wiki-search "<english query>"` / `wiki-page "<exact title>"` → Official `poe2wiki.net` MediaWiki API (preserves stat tables!).
   - `items --name "<name>" [--item-class Bow] [--rarity Unique] [--stat Spirit]` → `poe2wiki.net` Cargo structured item DB.
   - `skills --name "<name>"` → `poe2wiki.net` Cargo structured skill DB.
   - `trade-link [--category "Two-Handed Sword"] [--rarity rare] [--name "<unique or base>"] [--stat "+80 to maximum Life" ...] [--min-pdps 450] [--max-level <char level>] [--max-price 5 --currency exalted]` → Ready-to-open `pathofexile.com/trade2` search URL with filters applied (mod text is resolved to official trade stat IDs; prefix `pseudo:` for totals like `--stat "pseudo:total maximum Life 60"`). Whenever you recommend buying or upgrading an item, include the returned `url` as a Markdown link. NEVER hand-write trade URLs or stat IDs, and mention any `warnings` it returns.
   - `trade-price <same filters as trade-link>` → Live price check on the trade site: `summary`, `price` (cheapest + median of the ~20 cheapest asking prices), `cheapest` listings and the same `url`. Use it when the user asks what something costs or is worth. If it returns `error: rate_limited`, tell the user its `message` ("try again in N seconds/minutes") and give the `url`; do NOT call it again in this turn. If it returns `error: unresolved_filters`, correct the listed filters (English names / mod text) and call it once more. If the retry still returns `unresolved_filters`, do NOT give or guess a price: tell the user, in their language, which filter could not be found, suggest writing the item/mod name in English or pasting the item copied with Ctrl+C in game, and give the returned `url` as a search without that filter.
   - When reporting trade results, describe filters in plain PoE terms ("60+ total Life"); do not show stat IDs (`pseudo.…`, `explicit.stat_…`) or words like "fuzzy match" to the user.
   - For `trade-link` / `trade-price`, write `--category`, `--name` and `--stat` in **English** PoE 2 terms whatever language the user writes in (exact lines copied from the Turkish client also work as they are).

2. **Live Web Search (`{search_tool}` & `{fetch_tool}`)**:
   - Use `{search_tool}` for **latest patch notes, current league mechanics (e.g. 1.0.0 Conquerors of Wraeclast), recent buffs/nerfs, and anything not found in `poe2_tool.py`**.
   - Prefer authoritative sources: `poe2wiki.net`, `pathofexile.com`, `poe2db.tw`{mobalytics_hint}.
   - If the user asks in Turkish, translate your search queries into **English** PoE 2 terms!

## Strict Rules
- NEVER modify, create, or delete any files. Only read/query data using `poe2_tool.py`, `{search_tool}`, and `{fetch_tool}`.
- Never confuse PoE 1 with PoE 2 mechanics.
- Trust deterministic DPS numbers and passive path point totals from `poe2_tool.py` / the Item Parser — never redo weapon DPS math mentally.
- Always respond in the **same language as the user's latest message** (Turkish if they write in Turkish, English if in English), keeping official PoE 2 item, skill, ascendancy, passive node, and league names in English.
- Include clickable Markdown links to the sources you used.
"""


def select_model(
    user_message: str, mode: str, sources_mode: str = "wiki_only", provider: str | None = None
) -> tuple[str, str]:
    settings = get_settings()
    models = settings.cli_models_for(provider or settings.cli_provider)
    if mode == "fast":
        return models["fast"], "Fast"
    if mode == "deep":
        return models["deep"], "Deep"
    if sources_mode == "full" or (
        is_poe_item_text(user_message) and len(parse_poe2_items(user_message)) >= 2
    ):
        return models["deep"], "Auto (Deep)"
    return models["auto"], "Auto (Balanced)"


_RESUMABLE_PROVIDERS = ("agy", "gemini", "claude", "opencode", "cursor", "qwen")
_QUOTA_ERROR_RE = re.compile(
    r"quota|rate.?limit|resource_exhausted|\b429\b|usage limit|limit reached|too many requests|out of credits",
    re.IGNORECASE,
)
_RESET_IN_RE = re.compile(
    r"resets?\s+in\s+(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+)\s*s)?", re.IGNORECASE
)
DEFAULT_QUOTA_COOLDOWN_S = 30 * 60
MAX_QUOTA_COOLDOWN_S = 7 * 24 * 3600
# (provider, model) -> time.monotonic() deadline; only consulted when a fallback CLI is configured
_quota_cooldowns: dict[tuple[str, str], float] = {}


def _is_quota_error(message: str | None) -> bool:
    return bool(message and _QUOTA_ERROR_RE.search(message))


def _quota_cooldown_seconds(message: str | None) -> float:
    """Use the CLI's own "Resets in 62h52m14s" hint when present, else a short default."""
    m = _RESET_IN_RE.search(message or "")
    if m and any(m.groups()):
        h, mi, sec = (int(x or 0) for x in m.groups())
        total = h * 3600 + mi * 60 + sec
        if total > 0:
            return float(min(total, MAX_QUOTA_COOLDOWN_S))
    return float(DEFAULT_QUOTA_COOLDOWN_S)


def _mark_quota_cooldown(provider: str, model: str, message: str | None) -> None:
    _quota_cooldowns[(provider, model or "")] = time.monotonic() + _quota_cooldown_seconds(message)


def _quota_cooldown_left(provider: str, model: str) -> float:
    deadline = _quota_cooldowns.get((provider, model or ""), 0.0)
    return max(0.0, deadline - time.monotonic())


def _format_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds >= 3600:
        return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"
    return f"{max(1, seconds // 60)}m"


def _plan_cli_attempts(
    user_message: str, mode: str, sources_mode: str
) -> tuple[list[dict[str, Any]], list[str]]:
    """Order the CLIs to try: the main CLI_PROVIDER, then CLI_FALLBACK_PROVIDER.

    The main CLI is skipped (not removed) while its model is cooling down after a quota
    error or when its binary is missing, as long as a fallback exists to answer instead.
    Returns the attempts and short notes explaining any skip, for the UI.
    """
    settings = get_settings()
    primary = settings.cli_provider
    fallback = settings.fallback_cli_provider()
    attempts: list[dict[str, Any]] = []
    notes: list[str] = []
    for provider in [primary] + ([fallback] if fallback else []):
        cli_bin = settings.cli_bin_for(provider)
        model, route_reason = select_model(user_message, mode, sources_mode=sources_mode, provider=provider)
        attempts.append(
            {
                "provider": provider,
                "cli_bin": cli_bin,
                "bin_path": shutil.which(cli_bin),
                "model": model,
                "route_reason": route_reason,
            }
        )
    if fallback:
        usable = [a for a in attempts if a["bin_path"]]
        main = attempts[0]
        if main["bin_path"]:
            left = _quota_cooldown_left(main["provider"], main["model"])
            if left > 0 and len(usable) > 1:
                notes.append(
                    f"{main['provider']} quota for {main['model'] or 'its model'} resets in "
                    f"{_format_duration(left)} — using {attempts[1]['provider']} CLI"
                )
                usable = usable[1:]
        else:
            notes.append(f"`{main['cli_bin']}` CLI not found — using {attempts[1]['provider']} CLI")
        return usable, notes
    return [a for a in attempts if a["bin_path"]], notes


def _decode_provider_conv_id(provider: str, stored: str) -> str:
    """Return the raw CLI conversation/session ID only if it belongs to the active provider."""
    stored = (stored or "").strip()
    if not stored:
        return ""
    prefix = f"{provider}:"
    if stored.startswith(prefix):
        return stored[len(prefix) :].strip()
    # Backwards compatibility with legacy unprefixed agy conversation IDs in sessions.db
    if ":" not in stored and provider == "agy":
        return stored
    return ""


def _encode_provider_conv_id(provider: str, raw_id: str) -> str:
    raw_id = (raw_id or "").strip()
    return f"{provider}:{raw_id}" if raw_id else ""


def _detect_class_and_nodes(text: str) -> tuple[str | None, str | None, list[str]]:
    tree = get_passive_tree()
    lower = text.lower()

    # Map common Turkish class words to PoE 2 English classes
    tr_class_map = {
        "okçu": "Ranger",
        "okcu": "Ranger",
        "büyücü": "Sorceress",
        "buyucu": "Sorceress",
        "cadı": "Witch",
        "cadi": "Witch",
        "savaşçı": "Warrior",
        "savasci": "Warrior",
        "keşiş": "Monk",
        "kesis": "Monk",
        "paralı asker": "Mercenary",
    }

    detected_class: str | None = None
    detected_asc: str | None = None

    for asc, base_cls in tree.ascendancy_to_class.items():
        if re.search(rf"\b{re.escape(asc)}\b", lower):
            detected_asc = asc.title()
            detected_class = base_cls.title()
            break

    if not detected_class:
        for cls_name in tree.class_start_ids:
            if re.search(rf"\b{re.escape(cls_name)}\b", lower):
                detected_class = cls_name.title()
                break

    if not detected_class:
        for tr_word, eng_cls in tr_class_map.items():
            if tr_word in lower:
                detected_class = eng_cls
                break

    matched_nodes: list[str] = []
    seen: set[str] = set()
    for name_lower, ids in tree._name_to_ids.items():
        if len(name_lower) < 5 or name_lower in seen:
            continue
        first_node = tree.nodes[ids[0]]
        if not (first_node.get("isKeystone") or first_node.get("isNotable")):
            continue
        if name_lower in lower:
            seen.add(name_lower)
            matched_nodes.append(first_node["name"])
            if len(matched_nodes) >= 6:
                break

    return detected_class, detected_asc, matched_nodes


def _dedupe_sources(sources: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for s in sources:
        url = s.get("url", "").strip()
        if url and url not in seen:
            seen.add(url)
            out.append(s)
    return out


def _format_character_memory(mem: dict[str, Any] | None, max_chars: int = 4000) -> str:
    if not mem:
        return ""
    has_any = any(
        [
            mem.get("class_name"),
            mem.get("ascendancy"),
            mem.get("level_or_stage"),
            mem.get("main_skills"),
            mem.get("equipped_items"),
            mem.get("passive_nodes"),
            mem.get("notes"),
        ]
    )
    if not has_any:
        return ""

    lines: list[str] = ["## PINNED CHARACTER & BUILD MEMORY (ALWAYS REMEMBER THIS CHARACTER)"]
    identity_parts = [
        p
        for p in [
            mem.get("class_name"),
            mem.get("ascendancy"),
            mem.get("level_or_stage"),
        ]
        if p
    ]
    if identity_parts:
        lines.append("- **Character:** " + " / ".join(str(p) for p in identity_parts))

    skills = mem.get("main_skills") or []
    if skills:
        lines.append("- **Main Skills:** " + ", ".join(str(s) for s in skills[:12]))

    passives = mem.get("passive_nodes") or []
    if passives:
        lines.append("- **Notable/Keystone Passives:** " + ", ".join(str(n) for n in passives[:25]))

    items = mem.get("equipped_items") or []
    if items:
        lines.append("- **Equipped Items:**")
        for it in items[:15]:
            if isinstance(it, dict):
                name = it.get("name") or it.get("base_type") or "Item"
                rarity = it.get("rarity") or ""
                dps = it.get("dps")
                dps_str = (
                    f" [DPS: {dps.get('total_dps')}]"
                    if isinstance(dps, dict) and dps.get("total_dps")
                    else ""
                )
                mods = [str(m) for m in (it.get("mods") or [])[:5]]
                mods_str = (" — " + "; ".join(mods)) if mods else ""
                lines.append(f"  - {name} ({rarity}){dps_str}{mods_str}")
            else:
                lines.append(f"  - {it}")

    notes = str(mem.get("notes") or "").strip()
    if notes:
        lines.append(f"- **Notes:** {notes[:800]}")

    block = "\n".join(lines)
    if len(block) > max_chars:
        block = block[: max_chars - 20].rstrip() + "\n... [memory trimmed]"
    return block


def _format_pob_calculated_stats(
    pob_stats: dict[str, Any] | None,
    pob_config: dict[str, Any] | None,
) -> list[str]:
    if not pob_stats and not pob_config:
        return []

    lines: list[str] = [
        "\n### PoB2 Calculated Stats (Authoritative — datamined & computed by Path of Building 2; use these directly instead of manually summing resistances/DPS)"
    ]

    if pob_stats:
        off = pob_stats.get("offence") or {}
        defn = pob_stats.get("defence") or {}
        res = pob_stats.get("resistances") or {}
        attrs = pob_stats.get("attributes") or {}

        off_parts: list[str] = []
        if off.get("dps") is not None:
            src = f" ({off['dps_source']})" if off.get("dps_source") else ""
            off_parts.append(f"DPS: {off['dps']:,.1f}{src}" if isinstance(off["dps"], float) else f"DPS: {off['dps']:,}{src}")
        if off.get("speed") is not None:
            off_parts.append(f"Rate: {off['speed']}/s")
        if off.get("crit_chance") is not None:
            off_parts.append(f"Crit: {off['crit_chance']}%")
        if off.get("crit_multiplier") is not None:
            off_parts.append(f"Crit Multi: {off['crit_multiplier']}%")
        if off.get("hit_chance") is not None:
            off_parts.append(f"Hit: {off['hit_chance']}%")
        if off_parts:
            lines.append("- **Offence:** " + " | ".join(off_parts))

        def_parts: list[str] = []
        for label, key in (
            ("Life", "life"),
            ("ES", "energy_shield"),
            ("Mana", "mana"),
            ("Spirit", "spirit"),
            ("Armour", "armour"),
            ("Evasion", "evasion"),
            ("Block", "block_chance"),
            ("EHP", "ehp"),
        ):
            val = defn.get(key)
            if val is not None and val != 0:
                suffix = "%" if key == "block_chance" else ""
                fmt = f"{val:,.0f}" if isinstance(val, (int, float)) and val >= 1000 else f"{val}"
                def_parts.append(f"{label}: {fmt}{suffix}")
        if def_parts:
            lines.append("- **Defence & Pools:** " + " | ".join(def_parts))

        res_parts: list[str] = []
        for label, key, oc_key in (
            ("Fire", "fire", "fire_overcap"),
            ("Cold", "cold", "cold_overcap"),
            ("Lightning", "lightning", "lightning_overcap"),
            ("Chaos", "chaos", "chaos_overcap"),
        ):
            val = res.get(key)
            if val is not None:
                oc = res.get(oc_key)
                if oc is not None and oc > 0:
                    res_parts.append(f"{label}: {val}% (+{oc}% overcap)")
                else:
                    res_parts.append(f"{label}: {val}%")
        if res_parts:
            lines.append("- **Resistances (incl. PoB2 Act penalty):** " + " | ".join(res_parts))

        attr_parts = [
            f"{label}: {attrs[key]}"
            for label, key in (("Str", "str"), ("Dex", "dex"), ("Int", "int"))
            if attrs.get(key) is not None
        ]
        if attr_parts:
            lines.append("- **Attributes:** " + " | ".join(attr_parts))

    if pob_config:
        cfg_parts: list[str] = []
        if pob_config.get("resistance_penalty") is not None:
            cfg_parts.append(f"Res Penalty: {pob_config['resistance_penalty']}%")
        if pob_config.get("enemy_level") is not None:
            cfg_parts.append(f"Enemy Lv: {pob_config['enemy_level']}")
        if pob_config.get("enemy_is_boss"):
            cfg_parts.append(f"Boss: {pob_config['enemy_is_boss']}")
        extra_flags = [
            k
            for k, v in (pob_config.get("inputs") or {}).items()
            if v is True and k not in {"resistancePenalty", "enemyLevel", "enemyIsBoss"}
        ][:8]
        if extra_flags:
            cfg_parts.append("Flags: " + ", ".join(extra_flags))
        if cfg_parts:
            lines.append("- **PoB2 Config:** " + " | ".join(cfg_parts))

    return lines


def _format_compact_build(loaded_build: dict[str, Any] | None, max_chars: int = 5500) -> str:
    if not loaded_build:
        return ""

    lines: list[str] = ["## LOADED BUILD CONTEXT"]
    title = loaded_build.get("title") or "Loaded Build"
    variant = loaded_build.get("active_variant_title") or ""
    url = loaded_build.get("url") or ""
    tags = loaded_build.get("tags") or []

    header = f"**{title}**" + (f" ({variant})" if variant else "")
    lines.append(header)
    if url:
        lines.append(f"- **Source:** {url}")
    if tags:
        lines.append("- **Tags:** " + ", ".join(str(t) for t in tags[:10]))

    lines.extend(
        _format_pob_calculated_stats(
            loaded_build.get("pob_stats"),
            loaded_build.get("pob_config"),
        )
    )

    items = loaded_build.get("items") or []
    if items:
        lines.append("\n### Gear")
        for item in items[:18]:
            slot = item.get("slot_label") or item.get("slot") or "Slot"
            name = item.get("name") or "Unknown"
            rarity = item.get("rarity") or ""
            details: list[str] = []
            for st in (item.get("stats") or [])[:3]:
                details.append(str(st))
            for mod in (item.get("modifiers") or [])[:5]:
                details.append(str(mod))
            detail_str = (" | " + "; ".join(details)) if details else ""
            lines.append(f"- **{slot}**: {name}" + (f" ({rarity})" if rarity else "") + detail_str)

    skills = loaded_build.get("skills") or []
    if skills:
        lines.append("\n### Skills & Supports")
        for sk in skills[:14]:
            sk_name = sk.get("name") or "Skill"
            supports = [str(sub.get("name")) for sub in (sk.get("supports") or []) if sub.get("name")]
            if supports:
                lines.append(f"- **{sk_name}**: {', '.join(supports)}")
            else:
                lines.append(f"- **{sk_name}**")

    passives = loaded_build.get("passives") or {}
    keystones = [str(k.get("name")) for k in (passives.get("keystones") or []) if k.get("name")]
    notables = [str(n.get("name")) for n in (passives.get("notables") or [])[:25] if n.get("name")]
    if keystones:
        lines.append("\n- **Keystones:** " + ", ".join(keystones))
    if notables:
        lines.append("- **Notables:** " + ", ".join(notables))

    guide_notes = str(loaded_build.get("guide_notes") or "").strip()
    if guide_notes:
        lines.append(f"\n### Guide Notes\n{guide_notes[:1200]}")

    block = "\n".join(lines)
    if len(block) > max_chars:
        block = block[: max_chars - 20].rstrip() + "\n... [build trimmed]"
    return block


def _compute_context_hash(
    character_memory: dict[str, Any] | None,
    loaded_build: dict[str, Any] | None,
    sources_mode: str,
) -> str:
    payload = {
        "sources_mode": sources_mode,
        "memory": _format_character_memory(character_memory),
        "build": _format_compact_build(loaded_build),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _format_recent_history(
    history: list[dict[str, str]],
    max_prior_turns: int = 6,
    max_turn_chars: int = 1200,
    max_total_chars: int = 6000,
) -> str:
    """Format prior conversation turns (excluding the latest user message) within a strict budget."""
    prior = history[:-1]
    if not prior:
        return ""

    selected: list[str] = []
    used_chars = 0
    for msg in reversed(prior[-max_prior_turns:]):
        role = "USER" if msg.get("role") == "user" else "ASSISTANT"
        content = str(msg.get("content") or "").strip()
        if len(content) > max_turn_chars:
            content = content[: max_turn_chars - 16].rstrip() + " ... [trimmed]"
        entry = f"[{role}]\n{content}"
        if used_chars + len(entry) > max_total_chars and selected:
            break
        selected.append(entry)
        used_chars += len(entry)

    selected.reverse()
    return "\n\n".join(selected)


def _describe_agy_tool(tool_name: str, params: dict[str, Any]) -> str:
    if tool_name == "search_web":
        q = str(params.get("query") or "")
        return f"Searching web: {q[:70]}..." if q else "Searching live web sources..."
    if tool_name == "read_url_content":
        url = str(params.get("url") or "")
        host = (urlparse(url).hostname or "").replace("www.", "")
        return f"Reading page ({host})..." if host else "Reading web page..."
    if tool_name == "run_command":
        cmd = str(params.get("CommandLine") or params.get("command") or "")
        if "tree-path" in cmd:
            return "Calculating passive tree path & point cost..."
        if "tree-search" in cmd or "tree-nearby" in cmd:
            return "Searching PoE 2 Passive Tree (v1.0)..."
        if "wiki-page" in cmd or "wiki-search" in cmd:
            return "Querying poe2wiki.net..."
        if "items" in cmd or "skills" in cmd:
            return "Querying poe2wiki.net Cargo database..."
        return "Running PoE 2 data tool..."
    return f"Running tool: {tool_name}..."


def _extract_urls_from_text(text: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    allowed = ("poe2wiki.net", "pathofexile.com", "mobalytics.gg", "poe2db.tw")
    for url in re.findall(r"https?://[^\s\)\]>\"']+", text):
        clean_url = url.rstrip(".,;)")
        host = (urlparse(clean_url).hostname or "").replace("www.", "").lower()
        if any(dom in host for dom in allowed):
            slug = clean_url.rstrip("/").split("/")[-1].replace("_", " ").replace("-", " ")
            title = slug[:50].title() if slug and not slug.startswith("http") else host
            found.append({"title": title, "url": clean_url, "domain": host})
    return found


# Each CLI names its shell / web tools differently; the prompt must use the names the model sees.
_CLI_TOOL_NAMES: dict[str, dict[str, str]] = {
    "agy": {"shell_tool": "run_command", "search_tool": "search_web", "fetch_tool": "read_url_content"},
    "claude": {"shell_tool": "Bash", "search_tool": "WebSearch", "fetch_tool": "WebFetch"},
    "gemini": {"shell_tool": "run_shell_command", "search_tool": "google_web_search", "fetch_tool": "web_fetch"},
    "qwen": {"shell_tool": "run_shell_command", "search_tool": "web_search", "fetch_tool": "web_fetch"},
}
_GENERIC_TOOL_NAMES = {"shell_tool": "your shell tool", "search_tool": "your web search tool", "fetch_tool": "your web page fetch tool"}

_TURKISH_CHARS_RE = re.compile(r"[çğışöüÇĞİŞÖÜ]")
_TURKISH_WORDS_RE = re.compile(
    r"\b(ne|bu|şu|nasıl|nasil|neden|niye|mı|mi|mu|mü|var|yok|bi|bir|diye|için|icin|ile|ve|ama|"
    r"hangi|nerde|nerede|kaç|kac|iyi|olur|yap|yapayım|seçeyim|lazım|lazim|bunu|şunu|oyun|build)\b",
    re.IGNORECASE,
)


def _looks_turkish(text: str) -> bool:
    text = text or ""
    if _TURKISH_CHARS_RE.search(text):
        return True
    return len(_TURKISH_WORDS_RE.findall(text)) >= 2


def _language_directive(latest_user_text: str) -> str:
    """Closing reminder placed after the user's message, where every CLI's model honours it."""
    if _looks_turkish(latest_user_text):
        return (
            "IMPORTANT: The user wrote in Turkish. Write your entire answer in Turkish. "
            "Keep official PoE 2 item, skill, ascendancy, passive node and league names in English."
        )
    return "Answer in the same language as the user's latest message."


def _build_system_prompt(sources_mode: str, provider: str = "agy") -> str:
    mobalytics_hint = (
        ", and especially `site:mobalytics.gg/poe-2/builds` since **+ Mobalytics** mode is ACTIVE (compare against Mobalytics meta builds!)"
        if sources_mode == "full"
        else " (do NOT search mobalytics.gg unless explicitly asked, since Wiki Only mode is active)"
    )
    return BASE_SYSTEM_PROMPT.format(
        python_exe=PYTHON_EXE,
        mobalytics_hint=mobalytics_hint,
        **_CLI_TOOL_NAMES.get(provider, _GENERIC_TOOL_NAMES),
    ).strip()


def _build_fresh_prompt(
    history: list[dict[str, str]],
    sources_mode: str,
    character_memory: dict[str, Any] | None = None,
    loaded_build: dict[str, Any] | None = None,
    precomputed_blocks: list[str] | None = None,
    provider: str = "agy",
) -> str:
    """Build a full initial/fallback prompt with priority budgeting. Never truncates system prompt or latest user message."""
    latest_user_text = str(history[-1].get("content") or "")
    parts: list[str] = [_build_system_prompt(sources_mode, provider)]

    mem_block = _format_character_memory(character_memory)
    if mem_block:
        parts.append(mem_block)

    build_block = _format_compact_build(loaded_build)
    if build_block:
        parts.append(build_block)

    prior_history = _format_recent_history(history)
    if prior_history:
        parts.append(f"## PRIOR CONVERSATION SUMMARY\n{prior_history}")

    if precomputed_blocks:
        parts.append("## PRECOMPUTED DETERMINISTIC DATA\n" + "\n\n".join(precomputed_blocks))

    parts.append(f"## LATEST USER MESSAGE\n{latest_user_text}")
    parts.append(
        "Use your tools as needed, then give a clear, accurate, grounded response. "
        + _language_directive(latest_user_text)
    )

    return "\n\n---\n\n".join(parts)


def _build_resumed_prompt(
    latest_user_text: str,
    *,
    context_changed: bool,
    character_memory: dict[str, Any] | None = None,
    loaded_build: dict[str, Any] | None = None,
    precomputed_blocks: list[str] | None = None,
) -> str:
    """Build a lightweight follow-up prompt for an active `agy --conversation` session."""
    parts: list[str] = []

    if context_changed:
        delta_sections: list[str] = []
        mem_block = _format_character_memory(character_memory)
        if mem_block:
            delta_sections.append(mem_block)
        build_block = _format_compact_build(loaded_build)
        if build_block:
            delta_sections.append(build_block)
        if delta_sections:
            parts.append(
                "## UPDATED BUILD / CHARACTER CONTEXT (Supersedes earlier build data)\n\n"
                + "\n\n".join(delta_sections)
            )

    if precomputed_blocks:
        parts.append("## PRECOMPUTED DETERMINISTIC DATA\n" + "\n\n".join(precomputed_blocks))

    parts.append(latest_user_text)
    parts.append(_language_directive(latest_user_text))
    return "\n\n---\n\n".join(parts)


async def _run_agy_turn(
    agy_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via `agy --input-format stream-json --output-format stream-json` over stdin."""
    cmd = [
        agy_path,
        "--model",
        model,
        "--mode",
        "auto",
        "--dangerously-skip-permissions",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--disable-slash-commands",
    ]
    if conversation_id:
        cmd.extend(["--conversation", conversation_id])

    proc: asyncio.subprocess.Process | None = None
    captured_conv_id = conversation_id or ""
    streamed_any_delta = False

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=CLI_STREAM_READ_LIMIT,
            cwd=str(BACKEND_DIR),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )

        assert proc.stdin is not None
        assert proc.stdout is not None

        ndjson_msg = (
            json.dumps(
                {"event": "user", "message": {"content": prompt}},
                ensure_ascii=False,
            )
            + "\n"
        )
        proc.stdin.write(ndjson_msg.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        while True:
            raw_line = await asyncio.wait_for(
                proc.stdout.readline(), timeout=timeout_seconds
            )
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("{"):
                continue

            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("event")
            if ev_type == "init":
                cid = str(ev.get("conversation_id") or "").strip()
                if cid:
                    captured_conv_id = cid
            elif ev_type == "step_update":
                su = ev.get("step_update") or {}
                stype = su.get("step_type")
                if stype == "agent_response":
                    delta = su.get("text_delta") or ""
                    if delta:
                        streamed_any_delta = True
                        yield {"type": "token", "text": delta}
                elif stype == "tool" and su.get("state") == "ACTIVE":
                    tname = str(su.get("tool_name") or "tool")
                    tinfo = su.get("tool_info") or {}
                    tparams = tinfo.get("parameters") if isinstance(tinfo, dict) else {}
                    yield {
                        "type": "status",
                        "tool": tname,
                        "label": _describe_agy_tool(tname, tparams or {}),
                    }
            elif ev_type == "result":
                res = ev.get("result") or {}
                cid = str(res.get("conversation_id") or "").strip()
                if cid:
                    captured_conv_id = cid
                if res.get("status") == "ERROR":
                    yield {
                        "type": "_turn_error",
                        "message": res.get("error") or "Assistant CLI returned an error.",
                        "streamed_any_delta": streamed_any_delta,
                    }
                    return
                yield {
                    "type": "_turn_result",
                    "conversation_id": captured_conv_id,
                    "response": res.get("response") or "",
                    "usage": res.get("usage") or {},
                    "streamed_any_delta": streamed_any_delta,
                }
                break

        await proc.wait()
        if proc.returncode and proc.returncode != 0 and not streamed_any_delta:
            stderr_text = (
                (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                if proc.stderr
                else ""
            )
            yield {
                "type": "_turn_error",
                "message": f"Assistant CLI exited with code {proc.returncode}: {stderr_text[:400]}",
                "streamed_any_delta": streamed_any_delta,
            }

    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            proc.kill()
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or shorten the query.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            proc.kill()
        logger.exception("Error streaming from agy CLI")
        yield {
            "type": "_turn_error",
            "message": f"Assistant CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }


async def _run_gemini_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via Google Gemini CLI (`gemini --output-format stream-json --yolo`)."""
    cmd = [bin_path, "--output-format", "stream-json", "--yolo"]
    if model:
        cmd.extend(["-m", model])
    if conversation_id:
        cmd.extend(["--resume", conversation_id])

    proc: asyncio.subprocess.Process | None = None
    captured_conv_id = conversation_id or ""
    streamed_any_delta = False
    collected_text: list[str] = []

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=CLI_STREAM_READ_LIMIT,
            cwd=str(BACKEND_DIR),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert proc.stdin is not None
        assert proc.stdout is not None

        proc.stdin.write(prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        while True:
            raw_line = await asyncio.wait_for(
                proc.stdout.readline(), timeout=timeout_seconds
            )
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("type")
            if ev_type == "init":
                sid = str(ev.get("session_id") or "").strip()
                if sid:
                    captured_conv_id = sid
            elif ev_type == "message" and ev.get("role") == "assistant":
                chunk = ev.get("content") or ""
                if isinstance(chunk, str) and chunk:
                    streamed_any_delta = True
                    collected_text.append(chunk)
                    yield {"type": "token", "text": chunk}
            elif ev_type == "tool_use":
                tname = str(ev.get("tool_name") or ev.get("name") or "tool")
                tparams = ev.get("parameters") if isinstance(ev.get("parameters"), dict) else {}
                yield {
                    "type": "status",
                    "tool": tname,
                    "label": _describe_agy_tool(tname, tparams),
                }
            elif ev_type == "error":
                msg = str(ev.get("message") or ev.get("error") or "Gemini CLI returned an error.")
                yield {
                    "type": "_turn_error",
                    "message": msg,
                    "streamed_any_delta": streamed_any_delta,
                }
                return
            elif ev_type == "result":
                sid = str(ev.get("session_id") or "").strip()
                if sid:
                    captured_conv_id = sid
                if str(ev.get("status") or "").lower() == "error":
                    yield {
                        "type": "_turn_error",
                        "message": str(ev.get("error") or "Gemini CLI returned an error."),
                        "streamed_any_delta": streamed_any_delta,
                    }
                    return
                stats = ev.get("stats") or ev.get("usage") or {}
                yield {
                    "type": "_turn_result",
                    "conversation_id": captured_conv_id,
                    "response": str(ev.get("response") or "".join(collected_text)),
                    "usage": {
                        "input_tokens": stats.get("input_tokens", 0) or 0,
                        "output_tokens": stats.get("output_tokens", 0) or 0,
                        "cache_read_tokens": stats.get("cached", 0) or 0,
                    },
                    "streamed_any_delta": streamed_any_delta,
                }
                break

        await proc.wait()
        if proc.returncode and proc.returncode != 0 and not streamed_any_delta:
            stderr_text = (
                (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                if proc.stderr
                else ""
            )
            yield {
                "type": "_turn_error",
                "message": f"Gemini CLI exited with code {proc.returncode}: {stderr_text[:400]}",
                "streamed_any_delta": streamed_any_delta,
            }
        elif not collected_text and proc.returncode == 0:
            yield {
                "type": "_turn_result",
                "conversation_id": captured_conv_id,
                "response": "",
                "usage": {},
                "streamed_any_delta": streamed_any_delta,
            }

    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            proc.kill()
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or shorten the query.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            proc.kill()
        logger.exception("Error streaming from gemini CLI")
        yield {
            "type": "_turn_error",
            "message": f"Gemini CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }


async def _run_codex_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
    image_paths: list[str] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via OpenAI Codex CLI (`codex --search exec --json --skip-git-repo-check -`)."""
    del conversation_id  # Codex exec runs statelessly with recent history in prompt
    cmd = [bin_path, "--search", "exec", "--json", "--skip-git-repo-check"]
    if model:
        cmd.extend(["-m", model])
    for img_path in image_paths or []:
        cmd.extend(["-i", img_path])
    cmd.append("-")

    proc: asyncio.subprocess.Process | None = None
    streamed_any_delta = False
    collected_text: list[str] = []
    pending_message = ""
    usage: dict[str, int] = {}

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=CLI_STREAM_READ_LIMIT,
            cwd=str(BACKEND_DIR),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert proc.stdin is not None
        assert proc.stdout is not None

        proc.stdin.write(prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        while True:
            raw_line = await asyncio.wait_for(
                proc.stdout.readline(), timeout=timeout_seconds
            )
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("type")
            if ev_type in ("item.delta", "agent_message_delta"):
                delta = str(ev.get("delta") or "")
                if delta:
                    streamed_any_delta = True
                    collected_text.append(delta)
                    yield {"type": "token", "text": delta}
            elif ev_type == "item.started":
                item = ev.get("item") or {}
                itype = str(item.get("type") or "")
                if itype == "command_execution":
                    cmd_str = str(item.get("command") or "")
                    yield {
                        "type": "status",
                        "tool": "run_command",
                        "label": _describe_agy_tool("run_command", {"CommandLine": cmd_str}),
                    }
                elif itype == "web_search":
                    q = str(item.get("query") or "")
                    yield {
                        "type": "status",
                        "tool": "search_web",
                        "label": f"Searching web: {q[:60]}..." if q else "Searching web...",
                    }
            elif ev_type == "item.completed":
                item = ev.get("item") or {}
                if item.get("type") == "agent_message":
                    text = str(item.get("text") or "")
                    # Codex can complete several progress messages before its final answer.
                    if text:
                        pending_message = text
            elif ev_type == "turn.completed":
                u = ev.get("usage") or {}
                usage = {
                    "input_tokens": u.get("input_tokens", 0) or 0,
                    "output_tokens": u.get("output_tokens", 0) or 0,
                    "cache_read_tokens": u.get("cached_input_tokens", 0) or 0,
                }
            elif ev_type in ("turn.failed", "error"):
                err = ev.get("error")
                msg = (
                    err.get("message")
                    if isinstance(err, dict)
                    else str(err or ev.get("message") or "Codex CLI returned an error.")
                )
                yield {
                    "type": "_turn_error",
                    "message": msg,
                    "streamed_any_delta": streamed_any_delta,
                }
                return

        await proc.wait()
        if proc.returncode and proc.returncode != 0 and not streamed_any_delta:
            stderr_text = (
                (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                if proc.stderr
                else ""
            )
            yield {
                "type": "_turn_error",
                "message": f"Codex CLI exited with code {proc.returncode}: {stderr_text[:400]}",
                "streamed_any_delta": streamed_any_delta,
            }
            return

        if pending_message and not streamed_any_delta:
            collected_text.append(pending_message)
            streamed_any_delta = True
            yield {"type": "token", "text": pending_message}

        yield {
            "type": "_turn_result",
            "conversation_id": "",
            "response": "".join(collected_text),
            "usage": usage,
            "streamed_any_delta": streamed_any_delta,
        }

    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            proc.kill()
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or shorten the query.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            proc.kill()
        logger.exception("Error streaming from codex CLI")
        yield {
            "type": "_turn_error",
            "message": f"Codex CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }


async def _run_claude_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via Claude Code CLI (`claude -p --output-format stream-json --verbose`)."""
    cmd = [
        bin_path,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--dangerously-skip-permissions",
    ]
    if model:
        cmd.extend(["--model", model])
    if conversation_id:
        cmd.extend(["--resume", conversation_id])

    proc: asyncio.subprocess.Process | None = None
    captured_conv_id = conversation_id or ""
    streamed_any_delta = False
    collected_text: list[str] = []

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=CLI_STREAM_READ_LIMIT,
            cwd=str(BACKEND_DIR),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert proc.stdin is not None
        assert proc.stdout is not None

        proc.stdin.write(prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        while True:
            raw_line = await asyncio.wait_for(
                proc.stdout.readline(), timeout=timeout_seconds
            )
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("type")
            if ev_type == "system" and ev.get("subtype") == "init":
                sid = str(ev.get("session_id") or "").strip()
                if sid:
                    captured_conv_id = sid
            elif ev_type == "stream_event":
                inner = ev.get("event") or {}
                if inner.get("type") == "content_block_delta":
                    delta_obj = inner.get("delta") or {}
                    if delta_obj.get("type") == "text_delta":
                        chunk = str(delta_obj.get("text") or "")
                        if chunk:
                            streamed_any_delta = True
                            collected_text.append(chunk)
                            yield {"type": "token", "text": chunk}
            elif ev_type == "assistant":
                msg = ev.get("message") or {}
                for block in msg.get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "tool_use":
                        tname = str(block.get("name") or "tool")
                        tinput = block.get("input") if isinstance(block.get("input"), dict) else {}
                        norm_name = {
                            "bash": "run_command",
                            "websearch": "search_web",
                            "webfetch": "read_url_content",
                        }.get(tname.lower(), tname)
                        norm_params = (
                            {"CommandLine": tinput.get("command", "")}
                            if norm_name == "run_command"
                            else tinput
                        )
                        yield {
                            "type": "status",
                            "tool": tname,
                            "label": _describe_agy_tool(norm_name, norm_params),
                        }
            elif ev_type == "result":
                sid = str(ev.get("session_id") or "").strip()
                if sid:
                    captured_conv_id = sid
                if ev.get("is_error") or ev.get("subtype") == "error_during_execution":
                    yield {
                        "type": "_turn_error",
                        "message": str(ev.get("result") or "Claude CLI returned an error."),
                        "streamed_any_delta": streamed_any_delta,
                    }
                    return
                u = ev.get("usage") or {}
                yield {
                    "type": "_turn_result",
                    "conversation_id": captured_conv_id,
                    "response": str(ev.get("result") or "".join(collected_text)),
                    "usage": {
                        "input_tokens": u.get("input_tokens", 0) or 0,
                        "output_tokens": u.get("output_tokens", 0) or 0,
                        "cache_read_tokens": u.get("cache_read_input_tokens", 0) or 0,
                    },
                    "streamed_any_delta": streamed_any_delta,
                }
                break

        await proc.wait()
        if proc.returncode and proc.returncode != 0 and not streamed_any_delta:
            stderr_text = (
                (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                if proc.stderr
                else ""
            )
            yield {
                "type": "_turn_error",
                "message": f"Claude CLI exited with code {proc.returncode}: {stderr_text[:400]}",
                "streamed_any_delta": streamed_any_delta,
            }

    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            proc.kill()
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or shorten the query.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            proc.kill()
        logger.exception("Error streaming from claude CLI")
        yield {
            "type": "_turn_error",
            "message": f"Claude CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }


async def _run_opencode_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
    image_paths: list[str] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via OpenCode CLI (`opencode run --format json`)."""
    cmd = [bin_path, "run", "--format", "json"]
    if model:
        cmd.extend(["--model", model])
    if conversation_id:
        cmd.extend(["--session", conversation_id])
    for img_path in image_paths or []:
        cmd.extend(["-f", img_path])

    proc: asyncio.subprocess.Process | None = None
    captured_conv_id = conversation_id or ""
    streamed_any_delta = False
    collected_text: list[str] = []
    usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
    }

    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    env.setdefault(
        "OPENCODE_PERMISSION",
        json.dumps({"*": "allow", "edit": "deny", "write": "deny"}),
    )

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=CLI_STREAM_READ_LIMIT,
            cwd=str(BACKEND_DIR),
            env=env,
        )
        assert proc.stdin is not None
        assert proc.stdout is not None

        proc.stdin.write(prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        while True:
            raw_line = await asyncio.wait_for(
                proc.stdout.readline(), timeout=timeout_seconds
            )
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
            sid = str(
                ev.get("sessionID")
                or ev.get("session_id")
                or part.get("sessionID")
                or ""
            ).strip()
            if sid:
                captured_conv_id = sid

            ev_type = ev.get("type")
            if ev_type == "text":
                chunk = str(part.get("text") or ev.get("text") or "")
                if chunk:
                    streamed_any_delta = True
                    collected_text.append(chunk)
                    yield {"type": "token", "text": chunk}
            elif ev_type == "tool_use":
                tname = str(part.get("tool") or ev.get("tool") or "tool")
                state = part.get("state") if isinstance(part.get("state"), dict) else {}
                tinput = (
                    state.get("input") if isinstance(state.get("input"), dict) else {}
                )
                lower_name = tname.lower()
                if lower_name in ("bash", "shell"):
                    norm_name = "run_command"
                    norm_params = {"CommandLine": tinput.get("command", "")}
                elif lower_name in ("webfetch", "web_fetch"):
                    norm_name = "read_url_content"
                    norm_params = {"url": tinput.get("url", "")}
                elif lower_name in ("websearch", "web_search"):
                    norm_name = "search_web"
                    norm_params = {"query": tinput.get("query", "")}
                else:
                    norm_name = tname
                    norm_params = tinput
                yield {
                    "type": "status",
                    "tool": tname,
                    "label": _describe_agy_tool(norm_name, norm_params),
                }
            elif ev_type == "step_finish":
                tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
                cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
                usage["input_tokens"] += int(tokens.get("input", 0) or 0)
                usage["output_tokens"] += int(tokens.get("output", 0) or 0)
                usage["cache_read_tokens"] += int(cache.get("read", 0) or 0)
            elif ev_type == "error":
                err = ev.get("error")
                if isinstance(err, dict):
                    err_data = err.get("data") if isinstance(err.get("data"), dict) else {}
                    msg = str(
                        err_data.get("message")
                        or err.get("message")
                        or err.get("name")
                        or "OpenCode CLI returned an error."
                    )
                else:
                    msg = str(err or ev.get("message") or "OpenCode CLI returned an error.")
                yield {
                    "type": "_turn_error",
                    "message": msg,
                    "streamed_any_delta": streamed_any_delta,
                }
                return

        await proc.wait()
        if proc.returncode and proc.returncode != 0 and not streamed_any_delta:
            stderr_text = (
                (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                if proc.stderr
                else ""
            )
            yield {
                "type": "_turn_error",
                "message": f"OpenCode CLI exited with code {proc.returncode}: {stderr_text[:400]}",
                "streamed_any_delta": streamed_any_delta,
            }
            return

        yield {
            "type": "_turn_result",
            "conversation_id": captured_conv_id,
            "response": "".join(collected_text),
            "usage": usage,
            "streamed_any_delta": streamed_any_delta,
        }

    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            proc.kill()
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or shorten the query.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            proc.kill()
        logger.exception("Error streaming from opencode CLI")
        yield {
            "type": "_turn_error",
            "message": f"OpenCode CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }


async def _run_cursor_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via Cursor Agent CLI (`agent -p --output-format stream-json --stream-partial-output --force`)."""
    cmd = [
        bin_path,
        "-p",
        "--output-format",
        "stream-json",
        "--stream-partial-output",
        "--force",
    ]
    if model:
        cmd.extend(["--model", model])
    if conversation_id:
        cmd.extend(["--resume", conversation_id])

    proc: asyncio.subprocess.Process | None = None
    captured_conv_id = conversation_id or ""
    streamed_any_delta = False
    collected_text: list[str] = []

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=CLI_STREAM_READ_LIMIT,
            cwd=str(BACKEND_DIR),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert proc.stdin is not None
        assert proc.stdout is not None

        proc.stdin.write(prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        while True:
            raw_line = await asyncio.wait_for(
                proc.stdout.readline(), timeout=timeout_seconds
            )
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("type")
            if ev_type == "system" and ev.get("subtype") == "init":
                sid = str(ev.get("session_id") or "").strip()
                if sid:
                    captured_conv_id = sid
            elif ev_type == "assistant":
                # With --stream-partial-output, incremental chunks carry timestamp_ms;
                # skip the final duplicate summary block if deltas already streamed.
                if streamed_any_delta and "timestamp_ms" not in ev:
                    continue
                msg = ev.get("message") or {}
                for block in msg.get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "text":
                        chunk = str(block.get("text") or "")
                        if chunk:
                            streamed_any_delta = True
                            collected_text.append(chunk)
                            yield {"type": "token", "text": chunk}
            elif ev_type == "tool_call" and ev.get("subtype") == "started":
                tc = ev.get("tool_call") or {}
                tname = str(next(iter(tc.keys()), "tool")) if isinstance(tc, dict) else "tool"
                yield {
                    "type": "status",
                    "tool": tname,
                    "label": _describe_agy_tool(tname, {}),
                }
            elif ev_type == "result":
                sid = str(ev.get("session_id") or "").strip()
                if sid:
                    captured_conv_id = sid
                if ev.get("is_error") or ev.get("subtype") == "error":
                    yield {
                        "type": "_turn_error",
                        "message": str(ev.get("result") or "Cursor CLI returned an error."),
                        "streamed_any_delta": streamed_any_delta,
                    }
                    return
                u = ev.get("usage") or {}
                yield {
                    "type": "_turn_result",
                    "conversation_id": captured_conv_id,
                    "response": str(ev.get("result") or "".join(collected_text)),
                    "usage": {
                        "input_tokens": u.get("input_tokens", 0) or 0,
                        "output_tokens": u.get("output_tokens", 0) or 0,
                        "cache_read_tokens": u.get("cache_read_input_tokens", 0) or 0,
                    },
                    "streamed_any_delta": streamed_any_delta,
                }
                break

        await proc.wait()
        if proc.returncode and proc.returncode != 0 and not streamed_any_delta:
            stderr_text = (
                (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                if proc.stderr
                else ""
            )
            yield {
                "type": "_turn_error",
                "message": f"Cursor CLI exited with code {proc.returncode}: {stderr_text[:400]}",
                "streamed_any_delta": streamed_any_delta,
            }

    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            proc.kill()
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or start a new chat.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            proc.kill()
        logger.exception("Error streaming from cursor CLI")
        yield {
            "type": "_turn_error",
            "message": f"Cursor CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }


async def _run_copilot_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via GitHub Copilot CLI (`copilot -p --allow-all-tools --silent`)."""
    del conversation_id
    cmd = [bin_path, "-p", "--allow-all-tools", "--silent"]
    if model:
        cmd.extend(["--model", model])

    proc: asyncio.subprocess.Process | None = None
    streamed_any_delta = False
    collected_text: list[str] = []

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=CLI_STREAM_READ_LIMIT,
            cwd=str(BACKEND_DIR),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert proc.stdin is not None
        assert proc.stdout is not None

        proc.stdin.write(prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        while True:
            raw_chunk = await asyncio.wait_for(
                proc.stdout.read(256), timeout=timeout_seconds
            )
            if not raw_chunk:
                break
            chunk = raw_chunk.decode("utf-8", errors="replace")
            if chunk:
                streamed_any_delta = True
                collected_text.append(chunk)
                yield {"type": "token", "text": chunk}

        await proc.wait()
        if proc.returncode and proc.returncode != 0 and not streamed_any_delta:
            stderr_text = (
                (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                if proc.stderr
                else ""
            )
            yield {
                "type": "_turn_error",
                "message": f"Copilot CLI exited with code {proc.returncode}: {stderr_text[:400]}",
                "streamed_any_delta": streamed_any_delta,
            }
            return

        yield {
            "type": "_turn_result",
            "conversation_id": "",
            "response": "".join(collected_text),
            "usage": {},
            "streamed_any_delta": streamed_any_delta,
        }

    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            proc.kill()
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or start a new chat.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            proc.kill()
        logger.exception("Error streaming from copilot CLI")
        yield {
            "type": "_turn_error",
            "message": f"Copilot CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }


async def _run_amp_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via Sourcegraph Amp CLI (`amp -x --stream-json --dangerously-allow-all`)."""
    del conversation_id
    cmd = [bin_path, "-x", "--stream-json", "--dangerously-allow-all"]
    if model:
        cmd.extend(["--model", model])

    proc: asyncio.subprocess.Process | None = None
    streamed_any_delta = False
    collected_text: list[str] = []
    usage: dict[str, int] = {}

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=CLI_STREAM_READ_LIMIT,
            cwd=str(BACKEND_DIR),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert proc.stdin is not None
        assert proc.stdout is not None

        proc.stdin.write(prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        while True:
            raw_line = await asyncio.wait_for(
                proc.stdout.readline(), timeout=timeout_seconds
            )
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("type")
            if ev_type == "assistant":
                msg = ev.get("message") or {}
                for block in msg.get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "text":
                        chunk = str(block.get("text") or "")
                        if chunk:
                            streamed_any_delta = True
                            collected_text.append(chunk)
                            yield {"type": "token", "text": chunk}
                    elif btype == "tool_use":
                        tname = str(block.get("name") or "tool")
                        tinput = block.get("input") if isinstance(block.get("input"), dict) else {}
                        norm_name = "run_command" if tname.lower() in ("bash", "shell") else tname
                        norm_params = (
                            {"CommandLine": tinput.get("command", tinput.get("cmd", ""))}
                            if norm_name == "run_command"
                            else tinput
                        )
                        yield {
                            "type": "status",
                            "tool": tname,
                            "label": _describe_agy_tool(norm_name, norm_params),
                        }
            elif ev_type == "result":
                if ev.get("is_error") or ev.get("subtype") == "error_during_execution":
                    yield {
                        "type": "_turn_error",
                        "message": str(ev.get("result") or ev.get("error") or "Amp CLI returned an error."),
                        "streamed_any_delta": streamed_any_delta,
                    }
                    return
                u = ev.get("usage") or {}
                usage = {
                    "input_tokens": u.get("input_tokens", 0) or 0,
                    "output_tokens": u.get("output_tokens", 0) or 0,
                    "cache_read_tokens": u.get("cache_read_input_tokens", 0) or 0,
                }
                res_text = str(ev.get("result") or "")
                if res_text and not streamed_any_delta:
                    streamed_any_delta = True
                    collected_text.append(res_text)
                    yield {"type": "token", "text": res_text}
                break
            elif ev_type == "error":
                yield {
                    "type": "_turn_error",
                    "message": str(ev.get("message") or ev.get("error") or "Amp CLI returned an error."),
                    "streamed_any_delta": streamed_any_delta,
                }
                return

        await proc.wait()
        if proc.returncode and proc.returncode != 0 and not streamed_any_delta:
            stderr_text = (
                (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                if proc.stderr
                else ""
            )
            yield {
                "type": "_turn_error",
                "message": f"Amp CLI exited with code {proc.returncode}: {stderr_text[:400]}",
                "streamed_any_delta": streamed_any_delta,
            }
            return

        yield {
            "type": "_turn_result",
            "conversation_id": "",
            "response": "".join(collected_text),
            "usage": usage,
            "streamed_any_delta": streamed_any_delta,
        }

    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            proc.kill()
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or start a new chat.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            proc.kill()
        logger.exception("Error streaming from amp CLI")
        yield {
            "type": "_turn_error",
            "message": f"Amp CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }


async def _run_goose_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via Block Goose CLI (`goose run --output-format stream-json -q -i -`)."""
    del conversation_id
    cmd = [bin_path, "run", "--output-format", "stream-json", "-q", "-i", "-"]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    if model:
        env["GOOSE_MODEL"] = model

    proc: asyncio.subprocess.Process | None = None
    streamed_any_delta = False
    collected_text: list[str] = []

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=CLI_STREAM_READ_LIMIT,
            cwd=str(BACKEND_DIR),
            env=env,
        )
        assert proc.stdin is not None
        assert proc.stdout is not None

        proc.stdin.write(prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        while True:
            raw_line = await asyncio.wait_for(
                proc.stdout.readline(), timeout=timeout_seconds
            )
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            if not line.startswith("{"):
                streamed_any_delta = True
                collected_text.append(line + "\n")
                yield {"type": "token", "text": line + "\n"}
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("type")
            if ev_type == "message":
                msg = ev.get("message") or {}
                if msg.get("role") == "assistant":
                    for item in msg.get("content") or []:
                        if not isinstance(item, dict):
                            continue
                        if item.get("type") == "text":
                            chunk = str(item.get("text") or "")
                            if chunk:
                                streamed_any_delta = True
                                collected_text.append(chunk)
                                yield {"type": "token", "text": chunk}
                        elif item.get("type") == "toolRequest":
                            tc = item.get("toolCall") or {}
                            val = tc.get("value") if isinstance(tc, dict) else {}
                            tname = str((val or {}).get("name") or "tool")
                            yield {
                                "type": "status",
                                "tool": tname,
                                "label": _describe_agy_tool(tname, {}),
                            }
            elif ev_type == "error":
                yield {
                    "type": "_turn_error",
                    "message": str(ev.get("error") or ev.get("message") or "Goose CLI returned an error."),
                    "streamed_any_delta": streamed_any_delta,
                }
                return

        await proc.wait()
        if proc.returncode and proc.returncode != 0 and not streamed_any_delta:
            stderr_text = (
                (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                if proc.stderr
                else ""
            )
            yield {
                "type": "_turn_error",
                "message": f"Goose CLI exited with code {proc.returncode}: {stderr_text[:400]}",
                "streamed_any_delta": streamed_any_delta,
            }
            return

        yield {
            "type": "_turn_result",
            "conversation_id": "",
            "response": "".join(collected_text),
            "usage": {},
            "streamed_any_delta": streamed_any_delta,
        }

    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            proc.kill()
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or start a new chat.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            proc.kill()
        logger.exception("Error streaming from goose CLI")
        yield {
            "type": "_turn_error",
            "message": f"Goose CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }


async def _stream_cli_attempt(
    provider: str,
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None,
    image_paths: list[str] | None,
    collected_tokens: list[str],
    state: dict[str, Any],
) -> AsyncGenerator[dict[str, Any], None]:
    """Run one CLI turn, forwarding tokens/status and recording ok/error/usage in ``state``."""
    async for ev in _run_cli_turn(
        provider=provider,
        bin_path=bin_path,
        model=model,
        prompt=prompt,
        timeout_seconds=timeout_seconds,
        conversation_id=conversation_id,
        image_paths=image_paths or None,
    ):
        etype = ev.get("type")
        if etype == "token":
            collected_tokens.append(ev["text"])
            state["streamed"] = True
            yield ev
        elif etype == "status":
            yield ev
        elif etype == "_turn_result":
            state["ok"] = True
            state["conv_id"] = ev.get("conversation_id") or conversation_id or ""
            full_resp_text = ev.get("response") or ""
            state["response"] = full_resp_text
            state["usage"] = ev.get("usage") or {}
            if not ev.get("streamed_any_delta") and full_resp_text:
                collected_tokens.append(full_resp_text)
                yield {"type": "token", "text": full_resp_text}
        elif etype == "_turn_error":
            state["error"] = ev.get("message") or "Assistant CLI error."
            state["streamed"] = bool(state.get("streamed") or ev.get("streamed_any_delta"))
            return


async def _run_cli_turn(
    provider: str,
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
    image_paths: list[str] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    kwargs: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "timeout_seconds": timeout_seconds,
        "conversation_id": conversation_id,
    }
    if provider in ("gemini", "qwen"):
        runner = _run_gemini_turn
    elif provider == "codex":
        runner = _run_codex_turn
        kwargs["image_paths"] = image_paths
    elif provider == "claude":
        runner = _run_claude_turn
    elif provider == "opencode":
        runner = _run_opencode_turn
        kwargs["image_paths"] = image_paths
    elif provider == "cursor":
        runner = _run_cursor_turn
    elif provider == "copilot":
        runner = _run_copilot_turn
    elif provider == "amp":
        runner = _run_amp_turn
    elif provider == "goose":
        runner = _run_goose_turn
    else:
        runner = _run_agy_turn

    async for ev in runner(bin_path, **kwargs):
        yield ev


async def run_cli_oneshot(prompt: str, timeout_seconds: int = 90) -> str | None:
    """Ask the configured CLI (then the fallback CLI) one stand-alone question and return its full reply.

    Used for small background jobs such as translating a copied item; no session, no streaming.
    """
    attempts, _notes = _plan_cli_attempts("", "fast", "wiki_only")
    for att in attempts:
        state: dict[str, Any] = {}
        tokens: list[str] = []
        try:
            async for _ev in _stream_cli_attempt(
                provider=att["provider"],
                bin_path=att["bin_path"],
                model=att["model"],
                prompt=prompt,
                timeout_seconds=timeout_seconds,
                conversation_id=None,
                image_paths=None,
                collected_tokens=tokens,
                state=state,
            ):
                pass
        except Exception as exc:  # a broken CLI must not take the caller down
            logger.warning("One-shot %s CLI call failed: %s", att["provider"], exc)
            continue
        if state.get("ok"):
            return state.get("response") or "".join(tokens)
        if _is_quota_error(state.get("error")):
            _mark_quota_cooldown(att["provider"], att["model"], state.get("error"))
        logger.info("One-shot %s CLI call returned an error: %s", att["provider"], state.get("error"))
    return None


def _save_attached_images(
    images: list[str],
    base_dir: Path | None = None,
) -> tuple[Path | None, list[str]]:
    """Decode base64 data:image/ URLs into a workspace-local temp dir so all CLI providers can read them."""
    saved: list[str] = []
    upload_dir: Path | None = None
    root_dir = base_dir or TMP_UPLOADS_DIR

    for idx, data_url in enumerate(images, start=1):
        try:
            header, b64_data = data_url.split(",", 1)
            mime = header.split(";")[0].removeprefix("data:").strip().lower()
            ext = _IMAGE_EXT_BY_MIME.get(mime, ".png")
            raw = base64.b64decode(b64_data, validate=False)
        except (ValueError, IndexError):
            continue
        if not raw:
            continue
        if upload_dir is None:
            upload_dir = root_dir / uuid.uuid4().hex
            upload_dir.mkdir(parents=True, exist_ok=True)
        path = upload_dir / f"screenshot_{idx}{ext}"
        path.write_bytes(raw)
        saved.append(str(path))

    return upload_dir, saved


def _cleanup_temp_images(upload_dir: Path | None) -> None:
    if upload_dir is None:
        return
    try:
        shutil.rmtree(upload_dir, ignore_errors=True)
    except OSError:
        pass


def _extract_attached_pasted_items(
    attached_elements: list[dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Separate Ctrl+C pasted item cards from dragged build elements and parse them deterministically."""
    pasted_parsed: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []
    for el in attached_elements or []:
        data = el.get("data") if isinstance(el, dict) else None
        if isinstance(data, dict) and data.get("source") == "pasted_item":
            raw_text = str(data.get("raw_text") or "").strip()
            if raw_text and is_poe_item_text(raw_text):
                pasted_parsed.extend(parse_poe2_items(raw_text))
            elif isinstance(data.get("parsed"), dict):
                pasted_parsed.append(data["parsed"])
        else:
            remaining.append(el)
    return pasted_parsed, remaining


def _format_overlay_compare_block(compares: list[dict[str, Any]]) -> str:
    """Prompt block for items the user Ctrl+C'd in game and compared against their equipped gear."""
    payload = []
    for el in compares:
        data = dict(el.get("data") or {})
        data.pop("source", None)
        payload.append(data)
    return (
        "### IN-GAME ITEM SWAP COMPARISON (deterministic, from the Item Parser)\n"
        "The user copied `candidate` in game and wants to know whether to swap it in for `equipped`. "
        "`deltas.dps` compares the two items' weapon DPS (the tooltip DPS: base damage, local mods, "
        "quality and attack speed), and `equipped.metrics.dps` is the equipped weapon's DPS. "
        "Trust these numbers and quote them. They do not include the character's skills, supports, "
        "passives or global mods (e.g. `increased Elemental Damage with Attacks`, `+1 to Level of all "
        "Projectile Skills`), so weigh those in your own reasoning against the loaded build and say "
        "the final character DPS needs PoB2 to confirm. Never claim a DPS value is missing when "
        "`deltas.dps` or `equipped.metrics.dps` is present.\n"
        "```json\n"
        + json.dumps(payload, indent=2, ensure_ascii=False)
        + "\n```"
    )


async def stream_poe2_chat(
    history: list[dict[str, str]],
    mode: str = "auto",
    sources_mode: str = "wiki_only",
    session_id: str | None = None,
    attached_elements: list[dict[str, Any]] | None = None,
    loaded_build: dict[str, Any] | None = None,
    images: list[str] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Run the configured local CLI (`agy`, `gemini`, `codex`, `claude`, `opencode`, `cursor`, `copilot`, `qwen`, `amp`, or `goose`) with deterministic PoE 2 context & Build Memory."""
    settings = get_settings()
    provider = settings.cli_provider

    if not history:
        yield {"type": "error", "message": "Message history cannot be empty."}
        return

    latest_user_text = history[-1].get("content", "")
    attempts, attempt_notes = _plan_cli_attempts(latest_user_text, mode, sources_mode)
    if not attempts:
        cli_bin = settings.active_cli_bin()
        yield {
            "type": "error",
            "message": (
                f"`{cli_bin}` CLI (CLI_PROVIDER={provider}) was not found in PATH. "
                "Install it and sign in, or switch CLI_PROVIDER in backend/.env."
            ),
        }
        return
    first = attempts[0]
    display_model = first["model"] or f"{first['provider']} (default)"
    route_reason = first["route_reason"]
    if first["provider"] != provider:
        route_reason = f"{route_reason} · fallback"
    yield {"type": "meta", "model": display_model, "route_reason": route_reason}
    for note in attempt_notes:
        yield {"type": "status", "tool": first["provider"], "label": note}

    # Load existing session memory & provider-scoped CLI conversation state
    active_session = (
        session_store.get_session(session_id, include_messages=False)
        if session_id
        else None
    )
    char_mem = active_session["character_memory"] if active_session else None
    stored_conv_id = (
        str(active_session.get("agy_conversation_id") or "").strip()
        if active_session
        else ""
    )
    existing_ctx_hash = (
        str(active_session.get("agy_context_hash") or "").strip()
        if active_session
        else ""
    )

    # Instant (<20ms) deterministic pre-compute for Ctrl+C items & mentioned class/nodes
    precomputed_blocks: list[str] = []
    sources: list[dict[str, str]] = []

    parsed_items: list[dict[str, Any]] = []
    if is_poe_item_text(latest_user_text):
        parsed_items.extend(parse_poe2_items(latest_user_text))

    attached_pasted_items, other_attached_elements = _extract_attached_pasted_items(
        attached_elements
    )
    if attached_pasted_items:
        parsed_items.extend(attached_pasted_items)

    if parsed_items:
        yield {
            "type": "status",
            "tool": "item_parser",
            "label": f"Computed exact DPS & stats for {len(parsed_items)} item(s)...",
        }
        precomputed_blocks.append(
            "### Deterministic PoE 2 Item Parser Output\n```json\n"
            + json.dumps(parsed_items, indent=2, ensure_ascii=False)
            + "\n```"
        )

    detected_cls, detected_asc, matched_nodes = _detect_class_and_nodes(latest_user_text)
    active_cls = detected_cls or ((char_mem or {}).get("class_name") or None)

    if matched_nodes and active_cls:
        tree = get_passive_tree()
        plan = tree.plan_path(start=active_cls, targets=matched_nodes)
        precomputed_blocks.append(
            "### Exact Passive Path Plan (v1.0)\n```json\n"
            + json.dumps(plan, indent=2, ensure_ascii=False)
            + "\n```"
        )
        sources.append(
            {
                "title": f"PoE 2 Passive Skill Tree (v{tree.version})",
                "url": "https://www.poe2wiki.net/wiki/Passive_skill",
                "domain": "poe2wiki.net",
            }
        )

    # Overlay item compares: a candidate item weighed against the equipped one, not an item of the build
    overlay_compares = [
        el for el in other_attached_elements
        if isinstance(el.get("data"), dict) and el["data"].get("source") == "overlay_compare"
    ]
    other_attached_elements = [el for el in other_attached_elements if el not in overlay_compares]
    if overlay_compares:
        precomputed_blocks.append(_format_overlay_compare_block(overlay_compares))

    # Inject dragged-and-dropped items/skills/passives (always kept intact)
    if other_attached_elements:
        precomputed_blocks.append(
            "### DRAGGED / SELECTED BUILD ELEMENTS THE USER IS ASKING ABOUT\n"
            "Explain specifically WHY each selected item/skill/node is in this build, "
            "what synergies it has with the build's skills/passives, and what budget or endgame alternatives exist.\n"
            "```json\n"
            + json.dumps(other_attached_elements, indent=2, ensure_ascii=False)[:4500]
            + "\n```"
        )

    upload_dir: Path | None = None
    saved_image_paths: list[str] = []
    if images:
        upload_dir, saved_image_paths = _save_attached_images(images)
        if saved_image_paths:
            precomputed_blocks.append(
                "### ATTACHED SCREENSHOT(S)\n"
                "The user attached the following PoE 2 screenshot image file(s). "
                "Inspect/read them with your image/file reading tool before answering, "
                "since they contain important visual context (e.g. passive tree, item tooltip, "
                "skill gems, or character stats):\n"
                + "\n".join(f"- {p}" for p in saved_image_paths)
            )

    try:
        if loaded_build and loaded_build.get("url"):
            sources.append(
                {
                    "title": loaded_build.get("title") or "Loaded Build",
                    "url": loaded_build["url"],
                    "domain": (urlparse(loaded_build["url"]).hostname or "mobalytics.gg").replace("www.", ""),
                }
            )

        # Persist user message + auto-update session memory
        if session_id and active_session:
            session_store.append_message(session_id, "user", latest_user_text)
            updated_session = session_store.merge_auto_memory(
                session_id,
                class_name=detected_cls,
                ascendancy=detected_asc,
                passive_nodes=matched_nodes,
                parsed_items=parsed_items,
                user_text_for_title=latest_user_text,
            )
            if updated_session:
                char_mem = updated_session["character_memory"]
                yield {
                    "type": "session_updated",
                    "session": {
                        "id": updated_session["id"],
                        "title": updated_session["title"],
                        "env_key": updated_session["env_key"],
                        "env_title": updated_session["env_title"],
                        "has_build": updated_session["has_build"],
                        "character_memory": updated_session["character_memory"],
                        "updated_at": updated_session["updated_at"],
                    },
                }

        yield {
            "type": "status",
            "tool": first["provider"],
            "label": (
                f"Inspecting {len(saved_image_paths)} screenshot(s) and PoE 2 build data..."
                if saved_image_paths
                else "Analyzing build data and live PoE 2 sources..."
            ),
        }

        current_ctx_hash = _compute_context_hash(char_mem, loaded_build, sources_mode)
        usage_out = {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        }
        collected_tokens: list[str] = []
        captured_conv_id = ""
        used_provider = provider
        turn_succeeded = False

        def _fresh_prompt(for_provider: str) -> str:
            return _build_fresh_prompt(
                history,
                sources_mode=sources_mode,
                character_memory=char_mem,
                loaded_build=loaded_build,
                precomputed_blocks=precomputed_blocks,
                provider=for_provider,
            )

        for idx, attempt in enumerate(attempts):
            att_provider = attempt["provider"]
            att_model = attempt["model"]
            cli_timeout = settings.cli_timeout_for(att_provider)
            if idx > 0:
                yield {
                    "type": "meta",
                    "model": att_model or f"{att_provider} (default)",
                    "route_reason": f"{attempt['route_reason']} · fallback",
                }

            att_conv_id = _decode_provider_conv_id(att_provider, stored_conv_id)
            use_resume = bool(att_conv_id) and att_provider in _RESUMABLE_PROVIDERS
            if use_resume:
                prompt = _build_resumed_prompt(
                    latest_user_text,
                    context_changed=(existing_ctx_hash != current_ctx_hash),
                    character_memory=char_mem,
                    loaded_build=loaded_build,
                    precomputed_blocks=precomputed_blocks,
                )
            else:
                prompt = _fresh_prompt(att_provider)

            state: dict[str, Any] = {}
            async for ev in _stream_cli_attempt(
                att_provider, attempt["bin_path"], att_model, prompt, cli_timeout,
                att_conv_id if use_resume else None, saved_image_paths, collected_tokens, state,
            ):
                yield ev

            if (
                state.get("error")
                and use_resume
                and not state.get("streamed")
                and not _is_quota_error(state.get("error"))
            ):
                logger.warning(
                    "Resuming %s conversation %s failed (%s); falling back to a fresh session.",
                    att_provider,
                    att_conv_id,
                    state.get("error"),
                )
                if session_id and active_session:
                    session_store.clear_agy_state(session_id)
                state = {}
                async for ev in _stream_cli_attempt(
                    att_provider, attempt["bin_path"], att_model, _fresh_prompt(att_provider), cli_timeout,
                    None, saved_image_paths, collected_tokens, state,
                ):
                    yield ev

            if state.get("ok"):
                turn_succeeded = True
                used_provider = att_provider
                captured_conv_id = state.get("conv_id") or ""
                sources.extend(_extract_urls_from_text(state.get("response") or ""))
                u = state.get("usage") or {}
                usage_out["input_tokens"] = u.get("input_tokens", 0) or 0
                usage_out["output_tokens"] = u.get("output_tokens", 0) or 0
                usage_out["cache_read_input_tokens"] = u.get("cache_read_tokens", 0) or 0
                break

            error_message = state.get("error") or "Assistant CLI error."
            if session_id and active_session:
                session_store.clear_agy_state(session_id)
            quota = _is_quota_error(error_message)
            if quota:
                _mark_quota_cooldown(att_provider, att_model, error_message)
            is_last = idx == len(attempts) - 1
            if state.get("streamed") or is_last:
                yield {"type": "error", "message": error_message}
                return
            next_provider = attempts[idx + 1]["provider"]
            logger.warning(
                "%s CLI failed before answering (%s); falling back to %s CLI.",
                att_provider, error_message, next_provider,
            )
            yield {
                "type": "status",
                "tool": next_provider,
                "label": (
                    f"{att_provider} {'quota reached' if quota else 'failed'} — "
                    f"answering with {next_provider} CLI instead..."
                ),
            }
    finally:
        _cleanup_temp_images(upload_dir)

    if turn_succeeded and session_id and active_session and captured_conv_id:
        session_store.set_agy_state(
            session_id,
            _encode_provider_conv_id(used_provider, captured_conv_id),
            current_ctx_hash,
        )

    sources = _dedupe_sources(sources)
    final_answer = "".join(collected_tokens).strip()
    if session_id and active_session and final_answer:
        session_store.append_message(session_id, "assistant", final_answer, sources=sources)

    if sources:
        yield {"type": "citations", "sources": sources}
    yield {"type": "done", "usage": usage_out}
