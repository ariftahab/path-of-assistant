"""Fetch and parse Path of Exile 2 build guides from Maxroll.gg into the Build Guide schema.

Supports:
- Guide URLs:   https://maxroll.gg/poe2/build-guides/<slug>
- Planner URLs: https://maxroll.gg/poe2/planner/<id>

Extracts every profile/tier (e.g. "Level 1-41", "Mid Investment", "High investment"),
equipment items & stat priorities, skills & supports, passive tree keystones/notables,
and Lexical guide notes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import Counter
from typing import Any
from urllib.parse import urlparse

import httpx

from app.build_guide import _gem_name, _stage_levels, suggest_stage
from app.cache import cache
from app.passive_tree import get_passive_tree
from app.pob_engine import installed_pob2_stamp
from app.pob_item_text import base_name, stat_goal, stat_lines, unique_name

logger = logging.getLogger(__name__)

MAXROLL_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

_REMIX_CONTEXT_RE = re.compile(r"window\.__remixContext\s*=\s*(\{.*?\});\s*(?:</script>|\n)", re.S)
_PLANNER_ID_RE = re.compile(r"/poe2/planner/([a-zA-Z0-9_-]+)", re.I)

# Maxroll equipment slot key -> app paperdoll slot key
_SLOT_MAP: dict[str, str] = {
    "Weapon": "mainHand",
    "Offhand": "offHand",
    "Weapon2": "mainHandSwap",
    "Offhand2": "offHandSwap",
    "Helm": "helmet",
    "BodyArmour": "body",
    "Gloves": "gloves",
    "Boots": "boots",
    "Amulet": "amulet",
    "Belt": "belt",
    "Ring": "leftRing",
    "Ring2": "rightRing",
    "Flask1": "flask1",
    "Flask2": "flask2",
    "Charm1": "charm1",
    "Charm2": "charm2",
    "Charm3": "charm3",
}

# The game's class codes ("StrFourb"); an ascendancy such as "Warrior2" already holds the class name
_CLASS_MAP: dict[str, str] = {
    "dexfour": "Ranger",
    "dexfourb": "Huntress",
    "strfourb": "Warrior",
    "strdexfour": "Duelist",
    "strdexfourb": "Mercenary",
    "intfour": "Witch",
    "intfourb": "Sorceress",
    "dexintfour": "Shadow",
    "dexintfourb": "Monk",
}

# Readable labels of common stats, for when PoB2 is not there to name them
_STAT_OVERRIDES: dict[str, str] = {
    "base_maximum_life": "Maximum Life",
    "base_maximum_mana": "Maximum Mana",
    "base_maximum_energy_shield": "Maximum Energy Shield",
    "base_movement_velocity_+%": "Movement Speed",
    "base_item_found_rarity_+%": "Item Rarity",
    "base_fire_damage_resistance_%": "Fire Resistance",
    "base_cold_damage_resistance_%": "Cold Resistance",
    "base_lightning_damage_resistance_%": "Lightning Resistance",
    "base_chaos_damage_resistance_%": "Chaos Resistance",
    "base_resist_all_elements_%": "Elemental Resistances",
    "local_physical_damage_+%": "Increased Physical Damage",
    "local_minimum_added_physical_damage": "Added Physical Damage",
    "local_maximum_added_physical_damage": "Added Physical Damage",
    "local_attack_speed_+%": "Attack Speed",
    "local_critical_strike_chance_+%": "Critical Hit Chance",
    "local_base_evasion_rating": "Evasion Rating",
    "local_evasion_rating_+%": "Increased Evasion Rating",
    "local_base_physical_damage_reduction_rating": "Armour",
    "local_physical_damage_reduction_rating_+%": "Increased Armour",
    "local_energy_shield": "Energy Shield",
    "local_energy_shield_+%": "Increased Energy Shield",
    "additional_strength": "Strength",
    "additional_dexterity": "Dexterity",
    "additional_intelligence": "Intelligence",
    "additional_all_attributes": "All Attributes",
    "base_spirit": "Spirit",
    "maximum_spirit": "Spirit",
    "local_all_skills_level_+": "Level of all Skills",
    "melee_skill_gem_level_+": "Level of all Melee Skills",
    "projectile_skill_gem_level_+": "Level of all Projectile Skills",
    "spell_skill_gem_level_+": "Level of all Spell Skills",
    "minion_skill_gem_level_+": "Level of all Minion Skills",
}


def validate_maxroll_url(url: str) -> tuple[str, str]:
    """Validate a Maxroll PoE 2 URL. Returns ``(clean_url, kind)`` where kind is ``'guide'`` or ``'planner'``."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Enter a valid https://maxroll.gg/poe2/... link.")
    host = (parsed.hostname or "").lower()
    if host not in {"maxroll.gg", "www.maxroll.gg"}:
        raise ValueError("Only maxroll.gg links are supported.")
    path = parsed.path.lower()
    if "/poe2/planner/" in path:
        if not _PLANNER_ID_RE.search(parsed.path):
            raise ValueError("Could not find a Maxroll PoE 2 planner ID in that URL.")
        return parsed.geturl(), "planner"
    if "/poe2/build-guides/" in path:
        return parsed.geturl(), "guide"
    raise ValueError("The link must point to a Path of Exile 2 build guide or planner on maxroll.gg.")


def _stat_goal(stat_id: str) -> tuple[str, str] | None:
    """(key, text) of a wanted stat; None for one that can't be put into words."""
    label = _STAT_OVERRIDES.get(stat_id)
    return stat_goal(stat_id) or ((label, label) if label else None)


def _unique_names_on_page(*trees: Any) -> dict[str, str]:
    """{unique id: name} from the item links in the guide's texts."""
    names: dict[str, str] = {}
    todo = list(trees)
    while todo:
        node = todo.pop()
        if isinstance(node, dict):
            if node.get("embedType") == "poe2-unique-item" and node.get("id") and node.get("text"):
                names[str(node["id"])] = str(node["text"]).strip()
            todo.extend(node.values())
        elif isinstance(node, list):
            todo.extend(node)
    return names


def _flatten_lexical(node: Any, limit: int = 800) -> str:
    """Extract plain readable text from a Maxroll Lexical rich-text JSON object."""
    parts: list[str] = []

    def walk(cur: Any) -> None:
        if len(" ".join(parts)) >= limit:
            return
        if isinstance(cur, dict):
            if isinstance(cur.get("text"), str) and cur["text"]:
                parts.append(cur["text"])
            for child in cur.get("children") or []:
                walk(child)
            if cur.get("type") in {"paragraph", "listitem", "heading"}:
                parts.append("\n")
        elif isinstance(cur, list):
            for item in cur:
                walk(item)

    if isinstance(node, dict):
        walk(node.get("root") or node)
    text = "".join(parts) if parts else ""
    lines = [" ".join(line.split()) for line in text.splitlines()]
    joined = " ".join(line for line in lines if line)
    return joined[:limit].strip()


def _resolve_class(raw_class: str, raw_asc: str) -> tuple[str, str]:
    """("StrFourb", "Warrior2") -> ("Warrior", "Warbringer")."""
    code = re.match(r"([A-Za-z]+)(\d*)", (raw_asc or "").strip())
    if code:
        for known in get_passive_tree().classes:
            if known["name"].lower() == code[1].lower():
                number = int(code[2] or 0)
                names = known["ascendancies"]
                return known["name"], names[number - 1] if 0 < number <= len(names) else ""
    raw_class = (raw_class or "").strip()
    return _CLASS_MAP.get(raw_class.lower(), raw_class), ""


def _resolve_passives(
    passives_data: dict[str, Any] | None, class_name: str = "", ascendancy: str = ""
) -> dict[str, Any]:
    if not isinstance(passives_data, dict):
        return {"total_selected": 0, "selected_ids": [], "keystones": [], "notables": []}
    variants = passives_data.get("variants") or []
    active_idx = passives_data.get("active")
    if not isinstance(active_idx, int) or active_idx < 0 or active_idx >= len(variants):
        active_idx = 0
    if not variants:
        return {"total_selected": 0, "selected_ids": [], "keystones": [], "notables": []}
    variant = variants[active_idx] if isinstance(variants[active_idx], dict) else {}
    history = variant.get("history") or []
    if not isinstance(history, list) or not history:
        return {"total_selected": 0, "selected_ids": [], "keystones": [], "notables": []}

    tree = get_passive_tree().for_character(class_name, ascendancy)
    selected_ids: list[str] = []
    seen: set[str] = set()
    keystones: list[dict[str, Any]] = []
    notables: list[dict[str, Any]] = []

    for entry in history:
        raw_id = entry.get("id") if isinstance(entry, dict) else entry
        if raw_id is None:
            continue
        nid = tree.canonical_id(str(raw_id).strip())
        if not nid or nid in seen:
            continue
        seen.add(nid)
        selected_ids.append(nid)
        node = tree.nodes.get(nid)
        if not node:
            continue
        if node.get("isKeystone"):
            keystones.append({"id": nid, "name": node["name"], "stats": node.get("stats", [])})
        elif node.get("isNotable"):
            notables.append({"id": nid, "name": node["name"], "stats": node.get("stats", [])})

    return {
        "total_selected": len(selected_ids),
        "selected_ids": selected_ids,
        "keystones": keystones,
        "notables": notables[:40],
    }


def _parse_skills(skills_data: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(skills_data, dict):
        return []
    steps = skills_data.get("steps") or []
    if not steps:
        return []
    step_idx = skills_data.get("step")
    if not isinstance(step_idx, int) or step_idx < 0 or step_idx >= len(steps):
        step_idx = 0
    step = steps[step_idx] if isinstance(steps[step_idx], dict) else {}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for group in step.get("skills") or []:
        if not isinstance(group, dict):
            continue
        gems = [g for g in (group.get("gems") or []) if isinstance(g, dict) and g.get("id")]
        if not gems:
            continue
        active_name = _gem_name(gems[0].get("id"))
        if not active_name or active_name.lower() in {"punch", "bow shot"} or active_name in seen:
            continue
        seen.add(active_name)
        supports = []
        for sg in gems[1:10]:
            sname = _gem_name(sg.get("id"))
            if sname:
                supports.append(sname)
        out.append({"name": active_name, "levels": [0, 100], "supports": supports})
    return out


def _parse_slot_entry(
    item: dict[str, Any] | None, priority: dict[str, Any] | None, unique_names: dict[str, str]
) -> dict[str, Any] | None:
    item = item if isinstance(item, dict) else {}
    priority = priority if isinstance(priority, dict) else {}
    stats = item.get("stats") if isinstance(item.get("stats"), dict) else {}

    def lines(*groups: str) -> dict[str, str]:
        total: Counter[str] = Counter()
        for group in groups:
            values = stats.get(group)
            total.update({k: v for k, v in (values if isinstance(values, dict) else {}).items() if isinstance(v, (int, float))})
        return stat_lines(total)

    base = base_name(str(item.get("base") or ""))
    explicit = lines("explicit", "crafted", "fractured")
    unique = ""
    if str(item.get("rarity") or "").lower() == "unique":
        unique = (
            str(item.get("name") or "").strip()
            or unique_names.get(str(item.get("unique") or ""), "")
            or unique_name(base, list(explicit.values()))
        )

    # The author's stat priority, most important first
    wants: dict[str, str] = {}
    for bucket in ("required", "optional"):
        for entry in priority.get(bucket) or []:
            goal = _stat_goal(str(entry.get("id") or "")) if isinstance(entry, dict) else None
            if goal and goal[1] not in wants.values():
                wants.setdefault(*goal)
    if len(wants) < 4:  # too few to go by: add mods of the example item
        for key, line in explicit.items():
            if len(wants) < 6:
                wants.setdefault(key, line)

    notes = [
        f"{label}: " + ", ".join(found.values())
        for label, found in (("Runes", lines("rune")), ("Enchant", lines("enchant")))
        if found
    ]
    if not (unique or base or wants or notes):
        return None
    return {"unique": unique, "base": base, "levels": [0, 100], "wants": list(wants.values())[:8], "notes": notes}


def _parse_profile_stage(
    profile: dict[str, Any], items_map: dict[str, Any], unique_names: dict[str, str], global_intro: str = ""
) -> dict[str, Any] | None:
    if not isinstance(profile, dict):
        return None
    name = str(profile.get("name") or "").strip() or "Main Build"
    class_name, ascendancy = _resolve_class(
        str(profile.get("class") or ""), str(profile.get("ascendancy") or "")
    )
    eq = profile.get("equipment") or {}
    variants = eq.get("variants") or []
    active = eq.get("active")
    if not isinstance(active, int) or not 0 <= active < len(variants):
        active = 0
    eq_var = variants[active] if variants and isinstance(variants[active], dict) else {}
    slot_ids = eq_var.get("items") or {}
    priorities = eq_var.get("priority") or {}

    slots: dict[str, list[dict[str, Any]]] = {}
    for mr_slot, paperdoll_slot in _SLOT_MAP.items():
        raw_id = slot_ids.get(mr_slot)
        item = items_map.get(str(raw_id)) if raw_id is not None else None
        prio = priorities.get(mr_slot) if isinstance(priorities, dict) else None
        entry = _parse_slot_entry(item, prio, unique_names)
        if entry:
            slots[paperdoll_slot] = [entry]

    skills = _parse_skills(profile.get("skills"))
    passives = _resolve_passives(profile.get("passives"), class_name, ascendancy)

    widget_notes = profile.get("widgetNotes") or {}
    desc_parts = []
    if isinstance(widget_notes, dict):
        for key in ("equipment", "skills", "passives", "general"):
            txt = _flatten_lexical(widget_notes.get(key), 350)
            if txt:
                desc_parts.append(txt)
    description = " ".join(desc_parts)[:1000] or global_intro

    if not (slots or skills or passives.get("total_selected")):
        return None
    return {
        "name": name,
        "description": description,
        "slots": slots,
        "skills": skills,
        "passives": passives,
    }


def parse_maxroll_planner_profile(
    planner_profile: dict[str, Any],
    url: str,
    title_override: str = "",
    author_override: str = "",
    page: Any = None,
) -> dict[str, Any]:
    """Parse a Maxroll ``plannerProfile`` object into the app's Build Guide schema."""
    if not isinstance(planner_profile, dict):
        raise ValueError("Maxroll planner profile data is missing or invalid.")
    raw_data = planner_profile.get("data")
    if isinstance(raw_data, str):
        data = json.loads(raw_data)
    elif isinstance(raw_data, dict):
        data = raw_data
    else:
        raise ValueError("Maxroll planner profile has no build data.")

    items_map = data.get("items") or {}
    if not isinstance(items_map, dict):
        items_map = {}

    global_intro = ""
    global_notes = data.get("globalNotes") or {}
    if isinstance(global_notes, dict):
        global_intro = _flatten_lexical(global_notes.get("intro"), 600)

    unique_names = _unique_names_on_page(data, page)
    stages: list[dict[str, Any]] = []
    opened = None
    for index, profile in enumerate(data.get("profiles") or []):
        stage = _parse_profile_stage(profile, items_map, unique_names, global_intro)
        if stage:
            if index == data.get("activeProfile"):
                opened = len(stages)
            stages.append(stage)

    if not stages:
        raise ValueError("This Maxroll guide contains no readable gear, skills, or passive tiers.")

    author = (
        author_override
        or str(data.get("author") or "").strip()
        or str((planner_profile.get("user") or {}).get("username") or "").strip()
    )
    guide_name = (
        title_override
        or str(planner_profile.get("name") or "").strip()
        or "Maxroll PoE 2 Build Guide"
    )

    return {
        "name": guide_name,
        "source": "maxroll",
        "source_url": url,
        "author": author,
        "stages": stages,
        "stage": len(stages) - 1 if opened is None else opened,  # the last one is the endgame
    }


_LEVELING = re.compile(r"campaign|levell?ing|\bacts?\b|early game", re.I)
_MAPS_FROM_LEVEL = 65
_MAPS = re.compile(r"\bend ?game\b|\bmap(?:s|ping)?\b", re.I)
# A character that reaches maps has 64 points from levels and 24 from the campaign
_MAPS_FROM_PASSIVES = 88


def _before_maps(stage: dict[str, Any]) -> bool:
    """A stage of the campaign: by its name or levels, else by a passive tree too small for a character in maps."""
    levels = _stage_levels(stage)
    if _LEVELING.search(stage["name"]) or (levels and levels[1] < _MAPS_FROM_LEVEL):
        return True
    passives = (stage.get("passives") or {}).get("total_selected") or 0
    return 0 < passives < _MAPS_FROM_PASSIVES and not _MAPS.search(stage["name"])


def stage_for_level(guide: dict[str, Any], level: int | None) -> int:
    """The stage for a character of this level; the one the author opened for a character we don't know."""
    stages, opened = guide["stages"], guide["stage"]
    if level is None:
        return opened
    spans = [_stage_levels(s) for s in stages]
    early = [i for i, s in enumerate(stages) if _before_maps(s)]
    late = [i for i in range(len(stages)) if i not in early]
    if level >= _MAPS_FROM_LEVEL:
        return opened if opened in late else (late or early[-1:])[0]
    not_over = [i for i in early if not spans[i] or spans[i][1] >= level] or early
    if not not_over:
        return 0
    return not_over[suggest_stage({"stages": [stages[i] for i in not_over]}, level)]


def parse_maxroll_html(html: str, url: str) -> dict[str, Any]:
    """Extract and parse a Maxroll PoE 2 build guide from its HTML (``window.__remixContext``)."""
    match = _REMIX_CONTEXT_RE.search(html or "")
    if not match:
        raise ValueError("Could not find guide data on this Maxroll page.")
    try:
        remix = json.loads(match.group(1))
    except ValueError as exc:
        raise ValueError("Maxroll page data could not be parsed.") from exc

    post = (
        remix.get("state", {})
        .get("loaderData", {})
        .get("branch-posts", {})
        .get("post")
        or {}
    )
    title = str(post.get("title") or "").strip()
    author_obj = post.get("author") or post.get("wpAuthor") or {}
    author = (
        str(author_obj.get("name") or author_obj.get("displayName") or "").strip()
        if isinstance(author_obj, dict)
        else ""
    )

    planner_profile: dict[str, Any] | None = None

    def find_planner(blocks: Any) -> None:
        nonlocal planner_profile
        if planner_profile or not isinstance(blocks, list):
            return
        for blk in blocks:
            if not isinstance(blk, dict):
                continue
            if isinstance(blk.get("plannerProfile"), dict):
                planner_profile = blk["plannerProfile"]
                return
            find_planner(blk.get("innerBlocks"))

    find_planner(post.get("gutenbergBlock"))
    if not planner_profile:
        raise ValueError("This Maxroll page has no build planner to read.")

    return parse_maxroll_planner_profile(
        planner_profile, url, title_override=title, author_override=author, page=post
    )


def _check_found(resp: httpx.Response) -> None:
    if resp.status_code == 404:
        raise ValueError("Maxroll has no guide at this link.")
    resp.raise_for_status()


async def fetch_and_parse_maxroll_guide(url: str) -> dict[str, Any]:
    """Fetch a Maxroll PoE 2 build guide or planner URL (with 12h cache) and parse all tiers."""
    validated_url, kind = validate_maxroll_url(url)
    cache_key = cache.make_key("maxroll_guide_v1", f"{validated_url} {installed_pob2_stamp()}")
    cached = await cache.get(cache_key)
    if cached is not None:
        return {**cached, "cached": True}

    async with httpx.AsyncClient(
        timeout=30.0,
        follow_redirects=True,
        headers=MAXROLL_HEADERS,
    ) as client:
        if kind == "planner":
            pid = _PLANNER_ID_RE.search(validated_url)
            assert pid is not None
            api_url = f"https://planners.maxroll.gg/profiles/poe2/{pid.group(1)}"
            resp = await client.get(api_url)
            _check_found(resp)
            parsed = await asyncio.to_thread(parse_maxroll_planner_profile, resp.json(), validated_url)
        else:
            resp = await client.get(validated_url)
            _check_found(resp)
            parsed = await asyncio.to_thread(parse_maxroll_html, resp.text or "", validated_url)

    await cache.set(cache_key, parsed)
    return {**parsed, "cached": False}
