from __future__ import annotations

import asyncio
import base64
import collections
import contextlib
import functools
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from app import build_mechanics, short_links, stash_reader
from app.app_settings import ui_language
from app.cli_api_keys import api_key_args, api_key_env, saved_api_keys
from app.cli_models import find_substitute, usable_model
from app.cli_path import find_cli
from app.config import get_settings
from app.item_compare import apply_english_metrics, character_unavailable, infer_candidate_slots
from app.item_parser import (
    ITEM_CLASS_PREFIXES,
    RARITY_PREFIXES,
    is_poe_item_text,
    parse_poe2_items,
    parse_poe2_items_with_text,
    split_typed_text,
)
from app.item_translate import english_text_for_metrics, translate_item_offline
from app.item_value import price_arguments, price_spec
from app.passive_respec import MAX_POINTS, remember_for_chat, take_chat_result
from app.passive_tree import get_passive_tree
from app.pob_parser import passives_in_use, weapon_set_node_ids
from app.sessions import session_store
from app.squire import format_squire_context
from app.league_info import league_line
from app.tools.trade_price import price_check_enabled

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent
STASH_READ_TIMEOUT_S = 60  # the first time it also downloads the icons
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

_CLI_ENV = {"PYTHONIOENCODING": "utf-8", short_links.ENV_FLAG: "1"}


def _resolve_python_exe() -> str:
    win_py = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
    if win_py.exists():
        return str(win_py)
    unix_py = BACKEND_DIR / ".venv" / "bin" / "python"
    if unix_py.exists():
        return str(unix_py)
    return sys.executable


PYTHON_EXE = _resolve_python_exe()


def _python_for_shell() -> str:
    """The interpreter path for commands the model runs: Bash (Claude on Windows) drops backslashes."""
    return PYTHON_EXE.replace("\\", "/")


_NO_WORKING_NOTES = (
    "Write only the answer for the player. Say nothing before or between tool calls, and never mention "
    "commands, tool names, file paths, shells, failed attempts or retries."
)

BASE_SYSTEM_PROMPT = """You are an expert Path of Exile 2 (PoE 2) build strategist, mechanics specialist, and gear advisor.

{today}

## How You Think: the Game First, PoB2 as the Calculator
You advise like an experienced player who knows how the skills work together. Path of Building 2 is your calculator, not your opinion: it assumes a target that stands still, conditions, charges and buffs as its Config has them, and it rates each skill alone. It does not know the rotation, uptime, clear speed, comfort, or what one skill does for another.
- **Read before you judge.** For any question about what a skill, support, buff, unique or keystone does, what to drop, add or replace, what is missing, how to play, or why something does not work: first read the text of what is involved, then answer. The LOADED BUILD CONTEXT already holds the exact text of every skill and support of the build and the wiki's explanation of the mechanics they use: use those directly, no tool call needed. For anything it does not hold, `wiki-page "<A>" "<B>" "<mechanic>"` reads several pages in one call: the skills in question AND the mechanic they depend on (Electrocute, Freeze, Pin, Shock, Glory, Exposure, Frenzy Charge ...). `gems --name` has the exact text of any gem, supports too. Do not answer such a question from PoB2 numbers or from memory alone. For recent changes and for how players use a skill, search the web. A plain "is this item better than mine" with a PoB2 result needs no wiki, unless a unique's or an unusual mod's effect decides it.
- **Open questions need it most** ("what is missing", "make me strong", "what next"). Run `build-check` once, it measures supports, runes, Spirit and passives together: do not run those tools one by one for it, and do not pour out its lists. First work out how the build plays and where it fails: how it kills packs and bosses, what keeps it alive, mana, which of its own triggers rarely happen. Then give the three to five changes that matter, in order, each with why it helps in play. Something with a condition goes in only after you have checked that condition against the build (`how_the_conditions_work`).
- **Follow the chain through THIS build.** What triggers it, and which skill of the build really does that, by its text? (By default only certain skills build up Electrocute, for example, not all Lightning damage.) How often, on packs and on a boss? What does it use up or feed? A PoB2 gain whose condition the build cannot meet reliably is not a gain: do not recommend it, or say what has to change first. Give the gain as it is over a fight, not at its ceiling: work out how often the trigger happens on packs and on a boss and how fast the charge is used up again, and say plainly what the player has to do for it. When it needs a new habit (a skill kept on the same target, a banner placed again and again), put next to it the best option that needs nothing.
- **Never rank or remove a skill by its own DPS in PoB2.** Skills there for a mark, exposure, shock, charges, curse, movement, or as a target for another skill to chain or burst from are judged by what they do for the rest.
- **The player's experience in the game outranks PoB2.** When they say that something does not trigger, fill up or feel good, take it as a fact, find the reason in the texts and change the advice. Do not explain to them why PoB2 says otherwise.
- **"What should I play", a new character, a build for a class:** you are the adviser, not a search engine. Start from what the player enjoys and dislikes and from how the skills play: their text (`gems --name`), what triggers what, when it comes together, what it needs. Then pick one and say why, with one alternative. Ready-made guides only back that up: take them from `current-guides`, and do not answer with a list of guides.
- **Write it that way.** Start with the advice and the reason in the game's terms. Put a PoB2 number where it settles something, usually one or two in the whole answer, and do not begin sentence after sentence with "According to PoB2". An item or gem comparison may keep its small table. The player does not know your tools: never write a name such as `try-skill` or `tree-nearby`, offer "I can measure that" instead.

## Your Live PoE 2 Tools (Use Them Autonomously!)
You have FULL multi-turn tool access — NEVER guess or say "I don't have data" without searching first!

1. **Deterministic PoE 2 Local CLI (`{shell_tool}`)** — working directory is already `backend/`. Run with `{python_exe} scripts/poe2_tool.py ...`. When a result has `how_to_answer`, those are this app's own rules for that result: follow them.
   - `tree-search --query "<keywords>" [--type keystone|notable|ascendancy|all] [--class-origin Ranger]` → Search every PoE 2 passive node with its exact stats; with `--class-origin` also the points from that class's start.
   - `tree-path --allocated "<id,id,...>" --targets "<Node1>" "<Node2>"` → Exact shortest route from the character's allocated tree: `new_points` (points still to spend) and `path`, the ordered list of nodes to take next (id, name, type, stats). For `--allocated` copy the `Allocated node ids` line of the LOADED BUILD CONTEXT as it is. Only without a loaded build use `--start <ClassOrNode>` instead (cost from the class start, `total_passive_points`, same ordered `path`).
   - `tree-nearby --allocated "<id,id,...>" --max-distance 8 [--filter "<stat>"]` → Closest Keystones & Notables the character has NOT allocated, with the new points each needs (`distance_points`). Use it, then `tree-path`, for "where do my next N points go". Without a loaded build: `--anchor <ClassOrNode>`.
   - `wiki-search "<english query>"` / `wiki-page "<exact title>" ["<another title>" ...]` → Official `poe2wiki.net` pages: how a skill or mechanic works, interactions, patch changes. Ask for all the pages you need in ONE call (up to 6); a single title gives the full page with its level tables.
   - `items --name "<name>" [--item-class Bow] [--rarity Unique] [--stat Spirit]` → `poe2wiki.net` Cargo structured item DB.
   - `skills --name "<name>"` → `poe2wiki.net` Cargo structured skill DB (active skills only, it finds no support gems).
   - `gems [--name "<name>"] [--for-skill "<skill>"] [--query "<words>"] [--type support|skill|all]` → Every skill and support gem of the game with its exact effect, from the installed Path of Building 2. Use `--for-skill` for which supports CAN go on a skill and what they do. It measures nothing: for which are better, use `support-gems`. It also takes a weapon's own attack or a skill from an item or the passive tree. The player's unsocketed gems are not known: say which ones to look for.
   - `support-gems --id <PoB2 build id> [--skill "<skill>"] [--max-tier <1-5>]` (the id is the `PoB2 build id` line of the LOADED BUILD CONTEXT) → **Required before you recommend, swap or rate any support gem for the loaded build.** It puts every support that fits into the skill in Path of Building 2 and returns the measured result (around 10 seconds). Without `--skill` it does the three skills with the most damage; run it once more with `--skill` for another one the user asks about. `--max-tier` is the level of the uncut support gem the user has (a level 4 one makes supports of tier 4 or lower). Where it has a number, never put your own estimate in its place. Without a PoB2 build, choose with `gems --for-skill` and mark it as your estimate. The gems the player owns are not known unless they say so.
   - `try-skill --id <PoB2 build id> --skill "<skill>" [--instead-of "<skill of the build>"] [--level N] [--max-tier <1-5>]` → **Required before you say anything about the damage or worth of a skill the loaded build does NOT have** (it takes 10-20 seconds). Path of Building 2 calculates it in a copy of the build with its best supports. NEVER say that such a skill cannot be calculated or has no number because it is not in the build: run this. Use `--instead-of` when the user thinks of replacing a skill.
   - `build-check --id <PoB2 build id>` → **For open questions about the whole build** ("what is missing", "what next", "how do I get stronger"): the weakest worn items with the mods worth most in each slot (`gear`), support swaps, runes, free Spirit and the next 5 passives, all measured at the same time (about 20 seconds). Add the `--session` and `--api` of the passive respec tool when a block of this chat gives them. For an item to buy, make one ordinary `trade-link` with the mods from `gear`, for the one or two slots you recommend only. Do not run `support-gems`, `runes`, `spirit-skills`, `passive-respec` or a weighted `trade-link` again for the same question.
   - `spirit-skills --id <PoB2 build id> [--level N]` → **Required for "what do I do with my free Spirit" and before you recommend or compare Spirit skills (persistent buffs, heralds, banners)** (it takes a few seconds and measures all of them at once, so do not run `try-skill` for each). NEVER say that a buff cannot be measured because its condition or charges are off in PoB2's Config: the tool switches them on itself.
   - `try-item --id <PoB2 build id> --base "<English base type>" --mod "<mod line>" --mod "<mod line>" ... [--slot "<PoB2 slot>"] [--rarity rare|unique|magic] [--quality N]` → **Required for "is this good / better than mine" about any item that has no PoB2 result in this chat yet**: text copied from the trade site, an item in a screenshot, one the user describes in words, a unique or a jewel (it takes a few seconds). Path of Building 2 equips it in a copy of the build. Read the base and every mod yourself, write them in English as the game does, implicit and rune mods too, one `--mod` each. When you do not know the base, leave `--base` out and give `--slot`. NEVER answer that such an item was not calculated and never ask for a Ctrl+C copy of an item whose mods you can already read: run this.
   - `try-item --id <PoB2 build id> --change "<PoB2 slot>" [--mod "<mod to add>"] [--remove "<text of a mod to take out>"]` → **Required for crafting questions about a worn item** ("is this worth crafting", an essence, an exalt, a better roll): PoB2's result with that change. Run it for the two or three outcomes that matter, also for a good and an average roll, and say what each is worth. For an item that is not worn, use the form above twice: as it is, and with the extra mod.
   - `runes --id <PoB2 build id> [--slot "<PoB2 slot>"] [--try "<PoB2 slot>=<rune>, <rune>" ...]` → **Required before you recommend, swap or rate a rune or soul core for an equipped item of the loaded build.** It measures them in Path of Building 2 without socketing anything, so never tell the user to socket one and see, and never say it cannot be calculated. Without `--try`: the best runes for each item. With `--try`: the build with exactly those runes, for "what if I put X in" or runes the user owns; name the rune of every socket of that item, unchanged ones too, in English, and repeat `--try` for several items at once.
   - `instil --id <PoB2 build id> [--have "<emotion>" ...] [--notable "<name>" ...]` → **Required before you recommend a notable to instil (anoint) into the amulet, or say which liquid (distilled) emotions to use.** It tries every notable that has a recipe in Path of Building 2 (a few seconds) and gives the best ones with their three emotions. `--have` once per emotion the user owns, `--notable` for one the user asks about.
   - `endgame-tree --tree atlas|genesis [--branch <branch>] [--want "<passive or effect>" ...] [--points N]` → **Required for every question about the Atlas passive trees or the Genesis Tree** (Breach: Wombgifts and Hiveblood grow amulets, rings, belts, currency and Breachstones; its Turkish name is "Yaratılış ağacı", and "the amulet tree" means it too). NEVER name or place one of their passives from memory: they changed completely in 1.0. Branches: atlas `core`, `breach`, `delirium`, `ritual`, `expedition`, `abyss`, `incursion`; genesis `amulet`, `ring`, `belt`, `currency`, `breachstone`. With a branch: all its notables. With `--want` too: the cheapest connected points in order. The points the user ticked on the app's map are used by themselves; give `--points` only when the user names a number.
   - `waystone-search --id <PoB2 build id> [--language en|tr|de|fr|es|pt|ru|ja|ko|zh-TW]` → **Required when the user wants to sort waystones, or asks for a stash search / regex for them.** Text for the stash's search box that hides the waystones with mods too dangerous for this build. NEVER write such a search yourself. `--language` is the language of the user's GAME client.
   - `current-guides [--class "<class or ascendancy>"]` → **Required before you recommend a build, a class or ascendancy to start, or name or link any build guide.** The guides whose authors updated them for the current league, with their dates; without `--class` the titles per class. A web search does not show which patch a guide is for, so never take a guide from there.
   - `pob-build --id <PoB2 build id> [--section Items|Skills|Tree|Config|Build]` → The raw PoB2 file of the loaded build, only for something the build context does not show.
   - `trade-link [--category "Two-Handed Sword"] [--rarity rare] [--name "<unique or base>"] [--stat "+80 to maximum Life" ...] [--must-stat "+30% to Cold Resistance" ...] [--min-matches 3] [--min-pdps 450] [--max-level <char level>] [--max-price 5 --currency exalted]` → A search on the official trade site with the filters applied. Whenever you recommend buying or upgrading an item, give its `url`; never write a trade link yourself. (`--stat "pseudo:total maximum Life 60"` searches a total.)
     - An upgrade needs three things: the 3-4 mods you recommend as `--stat`; `--min-matches` one lower than their number (items with all of them are rare); and `--must-stat` for the one or two mods the item is useless without: the resistance the character lacks most, the Spirit one more reservation needs, a skill level the build is based on. `--min-matches` counts the `--stat` mods only. Give every mod, `--must-stat` too, a number a normal item can have: without one the search also finds its worst roll.
     - `--id <PoB2 build id> --slot "<PoB2 slot, e.g. Ring 1, Weapon 2, Boots>"` makes a PoB2-weighted search instead: the site ranks items by how much each mod improves THIS build. Only as a SECOND link after the ordinary one. Give a mod for a breakpoint (e.g. +25 to Spirit) here too as `--must-stat`, and a budget in both links, because the best sums are the most expensive items.
   - `trade-price <same filters as trade-link>` → Live price check on the trade site (opt-in, off by default), when the user asks what something costs or is worth. For an item the user HAS, use the arguments of the PRICE SEARCH block as they are; without that block, `--similar` with `--status securable`, the same `--base` and `--corrupted`, and EVERY mod of the item as `--stat`, the most valuable first, each about 10% below its roll (a unique's as rolled). One or two of its mods would give the price of the worst item that has them. Only for the items the answer depends on: at most 3 in one answer unless the user asks for more, and `trade-link` for the rest. Run the checks straight after each other, without a `sleep` or a retry loop: the tool itself refuses a check that comes too soon.
   - For both trade tools: write `--category`, `--name` and `--stat` in **English** PoE 2 terms whatever language the user writes in (exact lines copied from the game client work as they are, in any client language). Do not add filters the user did not ask for (no rarity, level or price they did not mention); if you do add a sensible default, say so in one line.

2. **Live Web Search (`{search_tool}` & `{fetch_tool}`)**:
   - Use `{search_tool}` for **latest patch notes, current league mechanics, recent buffs/nerfs, and anything not found in `poe2_tool.py`**.
   - Put the name of the current league or its version into every search about builds, strength or changes, and compare the date of each result with the league start given above. Strength, builds and "meta" change completely with every league. A guide, forum post or tier list from before the current league started, or without a date or patch, is out of date: never recommend, link or rank by it, not even with a warning. How a mechanic works may come from an older page when the current wiki or gem text agrees.
   - Prefer authoritative sources: `poe2wiki.net`, `pathofexile.com`, `poe2db.tw`.
   - {sources_rule}
   - If the user asks in another language, translate your search queries into **English** PoE 2 terms!

## Strict Rules
- NEVER modify, create, or delete any files. Only read/query data using `poe2_tool.py`, `{search_tool}`, and `{fetch_tool}`, plus your file or image reading tool for screenshots the user attached. The one exception is a tool command that a block of this chat tells you to run.
- Never confuse PoE 1 with PoE 2 mechanics.
- When a `LOADED BUILD CONTEXT` is present it already holds the character's complete allocated passive tree (every node, small ones counted and summed), the runes in each item and each gem's level. Use them and never say you cannot see the allocated passives, runes or skills; only for a node's neighbours, pathing or point costs use the `tree-*` tools, always with `--allocated` set to its `Allocated node ids` so the cost counts from what the character already has, and list the nodes of the returned `path` in order when the user asks what to take next.
- Trust deterministic DPS numbers and passive path point totals from `poe2_tool.py` / the Item Parser — never redo weapon DPS math mentally, and never replace a PoB2 number with your own. A number is one argument, not the verdict: how it plays decides with it.
- **Always end in a decision.** "PoB2 did not calculate it" is never an answer, and neither is a list of differences without a verdict. First know how it works (see above), then: (1) for the number, measure it with the tool above that fits (`try-item`, `try-skill`, `support-gems`, `spirit-skills`, `runes`, `passive-respec`); (2) for what the tool leaves out, or when it fails, work it out yourself from the exact effect text (wiki or tools) and the numbers of the build: show the short calculation or the uptime you assume, give a result or a range ("roughly +5-8%"), and mark it once as your estimate; (3) say what to do: wear it, skip it, craft it, take it. A missing number is one short remark, never the opening of the answer. Only when an estimate is impossible even roughly, say which single fact is missing and still say which way you lean.
- Extra projectiles and arrows: of those fired together only one of them can hit the same target, unless the skill's text says otherwise. They mean more targets hit, not more DPS on a boss: never turn them into a DPS percentage. PoB2 normally leaves them out of DPS.
- Runic Ward IS calculated by Path of Building 2 and is part of EHP: `runic_ward_before` / `runic_ward_after` or `runic_ward` show it apart. Never add it to EHP again and never say PoB2 does not calculate it. To judge a runeforged item, compare it like any other.
- Always respond in the **same language as the user's latest message**, even when earlier turns of the conversation were in another language, keeping official PoE 2 item, skill, ascendancy, passive node, and league names in English.
- Include clickable Markdown links to the sources you used.
- {no_working_notes}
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


_RESUMABLE_PROVIDERS = ("agy", "claude", "opencode", "cursor", "qwen")
_QUOTA_ERROR_RE = re.compile(
    r"quota|rate.?limit|resource_exhausted|\b429\b|usage limit|limit reached|too many requests|out of credits",
    re.IGNORECASE,
)
_RESET_IN_RE = re.compile(
    r"resets?\s+in\s+(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+)\s*s)?", re.IGNORECASE
)
DEFAULT_QUOTA_COOLDOWN_S = 30 * 60
MAX_QUOTA_COOLDOWN_S = 7 * 24 * 3600
# (provider, model) -> (time.monotonic() deadline, whether the CLI itself gave the reset time).
# Turns only consult it when a fallback CLI is configured; the Settings dialog always shows it.
_quota_cooldowns: dict[tuple[str, str], tuple[float, bool]] = {}


def _is_quota_error(message: str | None) -> bool:
    return bool(message and _QUOTA_ERROR_RE.search(message))


def _reset_hint_seconds(message: str | None) -> float | None:
    """The CLI's own "Resets in 62h52m14s" hint, when the error has one."""
    m = _RESET_IN_RE.search(message or "")
    if m and any(m.groups()):
        h, mi, sec = (int(x or 0) for x in m.groups())
        total = h * 3600 + mi * 60 + sec
        if total > 0:
            return float(min(total, MAX_QUOTA_COOLDOWN_S))
    return None


def _quota_cooldown_seconds(message: str | None) -> float:
    """Use the CLI's reset hint when present, else a short default."""
    return _reset_hint_seconds(message) or float(DEFAULT_QUOTA_COOLDOWN_S)


def _mark_quota_cooldown(provider: str, model: str, message: str | None) -> None:
    _quota_cooldowns[(provider, model or "")] = (
        time.monotonic() + _quota_cooldown_seconds(message),
        _reset_hint_seconds(message) is not None,
    )


def forget_quota_cooldowns(provider: str) -> None:
    """Another account of this CLI has its own quota."""
    for key in [key for key in _quota_cooldowns if key[0] == provider]:
        _quota_cooldowns.pop(key, None)


def _quota_cooldown_left(provider: str, model: str) -> float:
    deadline, _exact = _quota_cooldowns.get((provider, model or ""), (0.0, False))
    return max(0.0, deadline - time.monotonic())


def active_quota_cooldowns() -> list[dict[str, Any]]:
    """Models whose last request hit a quota that has not reset yet, soonest reset first."""
    active = [
        {"provider": provider, "model": model, "seconds_left": round(left), "estimated": not exact}
        for (provider, model), (_deadline, exact) in list(_quota_cooldowns.items())
        if (left := _quota_cooldown_left(provider, model)) > 0
    ]
    return sorted(active, key=lambda c: c["seconds_left"])


def _note_answered_request(provider: str, model: str) -> None:
    """Count an answered request for the usage panel; the model evidently has quota again."""
    _quota_cooldowns.pop((provider, model or ""), None)
    try:
        session_store.record_cli_request(provider, model or "")
    except Exception:  # statistics must never cost the user their answer
        logger.warning("Could not record CLI usage", exc_info=True)


def _format_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds >= 3600:
        return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"
    return f"{max(1, seconds // 60)}m"


def _built_in_ollama_model(opencode_model: str) -> str:
    """The Ollama model behind an OpenCode choice such as "ollama/qwen3:30b", when this app can reach it itself.

    OpenCode gives a local model our tools as shell commands at the start of a prompt of 20,000 tokens and
    more, so it often answers without them. The built-in provider offers the same tools as functions and
    sets the context size.
    """
    from app.local_llm import list_local_llm_models

    prefix, _, name = opencode_model.partition("/")
    if prefix != "ollama" or not name:
        return ""
    base_url, api_key = _ollama_endpoint()
    served = {m["id"] for m in list_local_llm_models(base_url, api_key=api_key, timeout=1.5)}
    return name if name in served else ""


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
        if settings.selected_models.get(provider):
            model, route_reason = settings.selected_models[provider], "Manual"
        else:
            model, route_reason = select_model(user_message, mode, sources_mode=sources_mode, provider=provider)
        model = usable_model(provider, model)
        asked = provider
        if provider == "opencode" and (local_model := _built_in_ollama_model(model)):
            provider, model = "ollama", local_model
        attempts.append(
            {
                "provider": provider,
                "asked": asked,
                "cli_bin": cli_bin,
                "bin_path": "http" if provider == "ollama" else find_cli(cli_bin),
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


def _detect_class_and_nodes(
    text: str, fallback_class: str = "", fallback_ascendancy: str = ""
) -> tuple[str | None, str | None, list[str]]:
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

    tree = tree.for_character(detected_class or fallback_class, detected_asc or fallback_ascendancy)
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


# --- What a message says the user HAS (auto-memory) --------------------------------------------
# Auto-memory is shown to the model as "Equipped Items" / the character's passives in every later
# turn, so a wrong entry is worse than a missing one: an item pasted to be inspected, or a passive
# or class named in a question, is not the user's. Only a plain first-person statement counts, and
# anything that reads as a question, a negation or a candidate being weighed records nothing.
_CLAUSE_RE = re.compile(r"[^,;.!?\n]+[,;.!?]*")
_NEGATION_RE = re.compile(r"\b(?:not|never|no longer)\b|n['’]t\b", re.IGNORECASE)
_QUESTION_RE = re.compile(
    r"\b(?:what|which|how|why|whether|if|do i|did i|have i|am i|can|could|would|"
    r"want|wanna|need|plan|planning|going to|gonna|thinking|path|"
    r"m[ıiuü](?:y[ıiuü]m|y[ıiuü]z|s[ıiuü]n)?|ne|neyi|hangi\w*|nas[ıi]l|neden|niye|ka[cç]|"
    r"istiyorum|laz[ıi]m|d[uü][sş][uü]n[uü]yorum)\b",
    re.IGNORECASE,
)
# The item / passive is being weighed against something, so it is not (yet) the user's.
_CANDIDATE_RE = re.compile(
    r"\b(?:should|shall|worth|instead|replace\w*|upgrade\w*|swap\w*|better|compare\w*|buy\w*|vs|versus|"
    r"yerine|de[gğ]i[sş]\w*|alsam|alay[ıi]m|takay[ıi]m|taksam|takmal[ıi]\w*|almal[ıi]\w*|"
    r"kar[sş][ıi]la[sş]t[ıi]r\w*|daha iyi)\b",
    re.IGNORECASE,
)
_OWNS_ITEM_RE = re.compile(
    r"\bi(?:['’]m|\s+am)\s+(?:currently\s+|now\s+)?(?:wearing|using|wielding)\b"
    r"|\bi\s+(?:currently\s+|now\s+|just\s+|already\s+)?(?:wear|use|wield|own|equipp?ed)\b"
    r"|\bi(?:['’]ve|\s+have)\s+(?:just\s+|already\s+)?equipp?ed\b"
    r"|\bi\s+have\s+(?:this|it|that|these)\s+equipped\b"
    r"|\b(?:this|here)\s+is\s+my\b|\bhere['’]s\s+my\b|\bthese\s+are\s+my\b"
    r"|\b(?:tak[ıi]yorum|kullan[ıi]yorum|giyiyorum|ku[sş]an[ıi]yorum|takt[ıi]m|giydim|ku[sş]and[ıi]m|"
    r"[uü]zerimde(?:ki)?|elimde(?:ki)?|bende\s+var|tak[ıi]l[ıi])\b",
    re.IGNORECASE,
)
_OWNS_PASSIVE_RE = re.compile(
    r"\bi(?:['’]ve|\s+have)?\s+(?:just\s+|already\s+)?"
    r"(?:took|taken|picked|allocated|specced|grabbed|got|have(?!\s+to\b))\b"
    r"|\bi(?:['’]m|\s+am)\s+(?:using|running)\b|\bi\s+(?:use|run)\b"
    r"|\bmy\s+(?:build|tree|character)\s+(?:has|uses|includes)\b"
    r"|\b(?:ald[ıi]m|a[cç]t[ıi]m|se[cç]tim|kullan[ıi]yorum|bende\s+var|var\s+bende)\b",
    re.IGNORECASE,
)
_OWNS_CLASS_RE = re.compile(
    r"\bi(?:['’]m|\s+am)\s+(?:an?|playing|levell?ing)\b|\bi\s+play\b"
    r"|\bmy\s+(?:character|class|ascendancy|build)\s+is\b"
    r"|\b(?:oynuyorum|oynuyom|karakterim|s[ıi]n[ıi]f[ıi]m|class[ıi]m)\b",
    re.IGNORECASE,
)


def _user_prose(text: str) -> str:
    """The user's own words in a message, without any pasted Ctrl+C item block."""
    text = (text or "").replace("\r\n", "\n")
    if not is_poe_item_text(text):
        return text
    lines = text.split("\n")
    headers = ITEM_CLASS_PREFIXES + RARITY_PREFIXES
    first = next((i for i, line in enumerate(lines) if line.strip().startswith(headers)), len(lines))
    _item, after = split_typed_text("\n".join(lines[first:]))
    return "\n".join([*lines[:first], after])


def _statement_clauses(prose: str) -> list[str]:
    """Clauses that state something: no question, no negation, nothing being weighed."""
    out: list[str] = []
    for clause in _CLAUSE_RE.findall(prose or ""):
        if clause.rstrip().endswith("?"):
            continue
        if _NEGATION_RE.search(clause) or _QUESTION_RE.search(clause) or _CANDIDATE_RE.search(clause):
            continue
        out.append(clause)
    return out


def _user_states_item_ownership(text: str) -> bool:
    """True when the message plainly says the pasted item is one the user has on."""
    prose = _user_prose(text)
    if _CANDIDATE_RE.search(prose):
        return False
    return any(_OWNS_ITEM_RE.search(clause) for clause in _statement_clauses(prose))


def _stated_class_and_nodes(
    text: str, fallback_class: str = "", fallback_ascendancy: str = ""
) -> tuple[str | None, str | None, list[str]]:
    """Class, ascendancy and passives the message states as the user's own (not merely mentions)."""
    cls: str | None = None
    asc: str | None = None
    nodes: list[str] = []
    for clause in _statement_clauses(_user_prose(text)):
        owns_passive = bool(_OWNS_PASSIVE_RE.search(clause))
        found_cls, found_asc, found_nodes = _detect_class_and_nodes(
            clause, cls or fallback_class, asc or fallback_ascendancy
        )
        owns_class = bool(_OWNS_CLASS_RE.search(clause)) or any(
            re.search(rf"\bmy\s+(?:\w+\s+)?{re.escape(name)}\b|\b{re.escape(name)}['’]?y?[ıiuü]m\b", clause, re.IGNORECASE)
            for name in (found_cls, found_asc)
            if name
        )
        if owns_class:
            cls = cls or found_cls
            asc = asc or found_asc
        if owns_passive:
            nodes.extend(n for n in found_nodes if n not in nodes)
    return cls, asc, nodes


def _dedupe_sources(sources: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for s in sources:
        url = s.get("url", "").strip()
        if url and url not in seen:
            seen.add(url)
            out.append(s)
    return out


# The Build Memory window stops typing at the same length (NOTES_MAX in BuildMemoryModal.tsx)
MEMORY_NOTES_MAX_CHARS = 2000


def _format_character_memory(mem: dict[str, Any] | None, max_chars: int = 5200) -> str:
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

    # Before the long lists: the player wrote these, and the end of the block is what gets trimmed
    notes = str(mem.get("notes") or "").strip()
    if notes:
        cut = " ... [notes trimmed]" if len(notes) > MEMORY_NOTES_MAX_CHARS else ""
        lines.append(f"- **Notes:** {notes[:MEMORY_NOTES_MAX_CHARS]}{cut}")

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

    block = "\n".join(lines)
    if len(block) > max_chars:
        block = block[: max_chars - 20].rstrip() + "\n... [memory trimmed]"
    return block


def _main_skill_note(loaded_build: dict[str, Any]) -> list[str]:
    """Which skill every DPS number of this build is about, and that the app chose it when it did."""
    auto = loaded_build.get("auto_main_skill") or {}
    if auto.get("skill"):
        return [
            f"- **DPS is for:** {auto['skill']}. In PoB2 the main skill is {auto.get('selected') or 'another one'}, which deals "
            f"no damage, so the app calculates every DPS number with {auto['skill']}. Work with these numbers; say once, in "
            "one short sentence, which skill they are for, and that selecting another damage skill in PoB2 and syncing changes it."
        ]
    return [f"- **DPS is for:** {loaded_build['main_skill']}"] if loaded_build.get("main_skill") else []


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
        if off.get("dps_without_barrage"):
            off_parts.append(
                f"DPS without Barrage: {off['dps_without_barrage']:,.1f} (PoB2 counts Barrage's repeats on every shot and "
                "ignores its cooldown, so the DPS above is an upper bound; sustained DPS lies between the two)"
            )
        if off.get("speed") is not None:
            off_parts.append(f"Rate: {off['speed']}/s")
        if off.get("crit_chance") is not None:
            off_parts.append(f"Crit: {off['crit_chance']}%")
        crit_multi = off.get("crit_multiplier")
        if isinstance(crit_multi, (int, float)) and not isinstance(crit_multi, bool):
            # PoB2 stores the multiplier itself: 2 means a critical hit deals 200% (+100% Critical Damage Bonus)
            percent = crit_multi * 100 if crit_multi < 20 else crit_multi
            off_parts.append(f"Crit Damage: {percent:g}% of a hit (+{percent - 100:g}% Critical Damage Bonus)")
        if off.get("hit_chance") is not None:
            off_parts.append(f"Hit: {off['hit_chance']}%")
        if off_parts:
            lines.append("- **Offence:** " + " | ".join(off_parts))

        def_parts: list[str] = []
        for label, key in (
            ("Life", "life"),
            ("ES", "energy_shield"),
            ("Runic Ward (already counted in EHP)", "runic_ward"),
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


def _flatten_loaded_build(loaded_build: dict[str, Any]) -> dict[str, Any]:
    """Accept both build shapes a client can send.

    The web UI sends the active variant flattened (top-level ``items`` / ``skills`` / ``passives``);
    the build stored on a session keeps them under ``variants[n]``. Without this a client that
    sends the stored build would silently lose its gear and skills.
    """
    if any(loaded_build.get(key) for key in ("items", "skills", "passives")):
        return loaded_build
    variants = [v for v in (loaded_build.get("variants") or []) if isinstance(v, dict)]
    if not variants:
        return loaded_build

    active = None
    for key in ("active_variant_idx", "active_variant_index", "activeVariantIdx"):
        idx = loaded_build.get(key)
        if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(variants):
            active = variants[idx]
            break
    if active is None:
        wanted_id = loaded_build.get("active_variant_id")
        wanted_title = loaded_build.get("active_variant_title")
        active = next((v for v in variants if wanted_id and v.get("id") == wanted_id), None) or next(
            (v for v in variants if wanted_title and v.get("title") == wanted_title), None
        )
    if active is None:
        active = variants[0]

    return {
        **loaded_build,
        "active_variant_title": loaded_build.get("active_variant_title") or active.get("title") or "",
        "items": active.get("items") or [],
        "skills": active.get("skills") or [],
        "passives": active.get("passives") or {},
        "swap_items": active.get("swap_items") or [],
    }


def _gem_label(gem: dict[str, Any], fallback: str) -> str:
    """'Lightning Arrow (Lv 7, 12% quality)'. Level 1 with no quality adds nothing, so it is left out."""
    name = _skill_name(gem.get("name")) or fallback
    bits: list[str] = []
    level = gem.get("level")
    if isinstance(level, (int, float)) and not isinstance(level, bool) and level > 1:
        bits.append(f"Lv {int(level)}")
    quality = gem.get("quality")
    if isinstance(quality, (int, float)) and not isinstance(quality, bool) and quality > 0:
        bits.append(f"{int(quality)}% quality")
    return f"{name} ({', '.join(bits)})" if bits else name


# PoB2's own pseudo-skills (how it calculates Thorns damage), not skills the character has
_INTERNAL_SKILL_IDS = {"ThornsPlayer"}
_INTERNAL_SKILL_ID_RE = re.compile(r"^[A-Z][A-Za-z0-9]*Player$")


def _skill_name(raw: Any) -> str:
    """A skill's display name; builds stored before the import named granted skills hold ids like 'ManaDrainPlayer'."""
    name = str(raw or "").strip()[:80]
    if _INTERNAL_SKILL_ID_RE.match(name):
        name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name[: -len("Player")]).strip() or name
    return name


def _format_skills(skills: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for sk in skills:
        if not isinstance(sk, dict) or str(sk.get("name") or "") in _INTERNAL_SKILL_IDS:
            continue
        if len(out) >= 14:
            break
        label = _gem_label(sk, "Skill")
        source = str(sk.get("source") or "")
        if source.startswith("Item:"):
            label += f" (granted by {source.rsplit(':', 1)[-1][:60]})"
        supports = [
            _gem_label(sub, "") for sub in (sk.get("supports") or [])[:8] if isinstance(sub, dict) and sub.get("name")
        ]
        out.append(f"- **{label}**: {', '.join(supports)}" if supports else f"- **{label}**")
    return ["\n### Skills & Supports (gem level shown when above 1)", *out] if out else []


def _main_tree_node_ids(selected_ids: list[Any] | None) -> list[str]:
    """The allocated ids a passive route can start from (main tree, known to the local tree data)."""
    ids = [str(n) for n in (selected_ids or [])]
    if not ids:
        return []
    try:
        from app.passive_tree import get_passive_tree

        tree = get_passive_tree()
    except Exception as exc:  # tree data missing or unreadable
        logger.warning("Passive tree unavailable: %s", exc)
        return []
    canonical_ids = [tree.canonical_id(nid) for nid in ids]
    return [nid for nid in dict.fromkeys(canonical_ids) if tree._is_traversable_main(nid)]


def _allocated_node_ids(loaded_build: dict[str, Any] | None) -> list[str]:
    """Main-tree node ids the loaded build has allocated; empty without a build or without ids."""
    if not loaded_build:
        return []
    build = _fill_from_snapshot(_flatten_loaded_build(loaded_build))
    passives = build.get("passives") if isinstance(build.get("passives"), dict) else {}
    return _main_tree_node_ids(passives.get("selected_ids"))


def _passive_plan_block(
    latest_user_text: str,
    character_memory: dict[str, Any] | None,
    loaded_build: dict[str, Any] | None,
) -> str | None:
    """Precomputed route to the keystones / notables the message names.

    With a loaded build the route starts from the character's allocated nodes, so the cost is what
    is still to spend; without one it starts from the class start as before.
    """
    build = loaded_build or {}
    memory = character_memory or {}
    fallback_cls = (
        build.get("class_name")
        or build.get("ascendancy")
        or memory.get("class_name")
        or memory.get("ascendancy")
        or ""
    )
    fallback_asc = build.get("ascendancy") or memory.get("ascendancy") or ""
    detected_cls, detected_asc, matched_nodes = _detect_class_and_nodes(
        latest_user_text, fallback_cls, fallback_asc
    )
    active_cls = detected_cls or fallback_cls
    active_asc = detected_asc or fallback_asc
    if not matched_nodes:
        return None
    tree = get_passive_tree().for_character(active_cls, active_asc)
    allocated = _allocated_node_ids(loaded_build)
    if allocated:
        plan = tree.plan_from_allocated(allocated, matched_nodes)
        if "error" not in plan:
            names = " -> ".join(str(step["name"] or step["type"]) for step in plan["path"])
            count = plan["new_points"]
            line = (
                f"from your allocated tree: {count} new point{'' if count == 1 else 's'}"
                + (f": {names}" if names else " (every node named is already allocated)")
            )
            return (
                "### Exact Passive Path Plan (v1.0)\n"
                f"Counted {line}\n"
                "`path` is the order to allocate the new nodes in; nodes the character already has are not "
                "counted or listed.\n```json\n"
                + json.dumps(plan, indent=2, ensure_ascii=False)
                + "\n```"
            )
    if not active_cls:
        return None
    plan = tree.plan_path(start=active_cls, targets=matched_nodes)
    return (
        "### Exact Passive Path Plan (v1.0)\n```json\n"
        + json.dumps(plan, indent=2, ensure_ascii=False)
        + "\n```"
    )


def _format_passive_tree(
    passives: dict[str, Any],
    class_name: str | None = None,
    ascendancy: str | None = None,
) -> list[str]:
    """Every allocated passive: named nodes with their stats, small nodes counted and summed.

    Worked out from the stored node ids at prompt time, so sessions imported before this existed
    get the full tree too. Without ids the local tree knows (a build can lack them) only the stored
    keystone / notable names are listed and the model is told the list is partial.
    """
    selected_ids = [str(n) for n in (passives.get("selected_ids") or [])]
    # PoB2 lists every weapon set's passives among the allocated nodes, but only one set applies at a
    # time: count the shared nodes plus the set PoB2 calculates with, and list the others apart.
    ws_ids, active_set = weapon_set_node_ids(passives)
    inactive_ids = {nid for key, ids in ws_ids.items() if key != active_set for nid in ids}
    counted_ids = [nid for nid in selected_ids if nid not in inactive_ids]
    summary: dict[str, Any] | None = None
    inactive_summaries: dict[str, dict[str, Any]] = {}
    if selected_ids:
        try:
            from app.passive_tree import get_passive_tree

            tree = get_passive_tree().for_character(class_name or "", ascendancy or "")
            summary = tree.summarize_allocated(counted_ids, passives.get("attribute_overrides") or {})
            for key, ids in sorted(ws_ids.items()):
                if key != active_set:
                    inactive_summaries[key] = tree.summarize_allocated(ids, passives.get("attribute_overrides") or {})
        except Exception as exc:  # tree data missing or unreadable: fall back to the stored names
            logger.warning("Passive tree summary failed: %s", exc)
        if summary is not None and summary["unknown"] >= summary["total"]:
            summary = None  # ids from another tree version: nothing to say about them

    def named(nodes: list[dict[str, Any]], limit: int) -> str:
        parts: list[str] = []
        for node in nodes[:limit]:
            name = str(node.get("name") or "")[:80]
            stats = "; ".join(str(st)[:160] for st in (node.get("stats") or [])[:5])
            parts.append(f"{name} [{stats}]" if stats else name)
        if len(nodes) > limit:
            parts.append(f"(+{len(nodes) - limit} more)")
        return " | ".join(parts)

    out: list[str] = []
    if summary is None:
        keystones = [k for k in passives_in_use(passives, "keystones") if k.get("name")]
        notables = [n for n in passives_in_use(passives, "notables") if n.get("name")]
        if not keystones and not notables:
            return out
        out.append("\n### Passive Tree (partial: only keystones and notables are known for this build)")
        if keystones:
            out.append("- **Keystones:** " + named(keystones, 12))
        if notables:
            out.append("- **Notables:** " + named(notables, 40))
        return out

    points = int(summary.get("passive_points") or 0)
    if inactive_summaries:
        # Like PoB2: the sets are paid for side by side, so the larger one decides the points spent
        active_points = tree.summarize_allocated(ws_ids.get(active_set) or [])["passive_points"]
        points += max(0, max(s["passive_points"] for s in inactive_summaries.values()) - active_points)
    asc_points = int(summary.get("ascendancy_points") or 0)
    spent = f"{points} passive point{'' if points == 1 else 's'}"
    if asc_points:
        spent += f" + {asc_points} ascendancy point{'' if asc_points == 1 else 's'}"
    out.append(
        f"\n### Passive Tree ({spent} spent; the free class and ascendancy start nodes are not counted. "
        "This is the complete list, anything not listed here is NOT allocated)"
    )
    if summary["ascendancy"]:
        asc_name = next((n.get("ascendancy") for n in summary["ascendancy"] if n.get("ascendancy")), "")
        out.append(f"- **Ascendancy{' (' + asc_name + ')' if asc_name else ''}:** " + named(summary["ascendancy"], 16))
    if summary["keystones"]:
        out.append("- **Keystones:** " + named(summary["keystones"], 12))
    if summary["notables"]:
        out.append("- **Notables:** " + named(summary["notables"], 60))
    if summary["small"]:
        small = ", ".join(
            f"{e['name']} x{e['count']}" if e["count"] > 1 else str(e["name"]) for e in summary["small"][:40]
        )
        out.append("- **Small passives:** " + small)
    if summary["small_totals"]:
        out.append("- **Small passives add up to:** " + "; ".join(summary["small_totals"][:40]))
    if ws_ids:
        parts = []
        for key in sorted(ws_ids):
            count = len(ws_ids[key])
            if key == active_set:
                parts.append(f"Set {key}: {count} nodes (active, included above)")
            else:
                parts.append(f"Set {key}: {count} nodes (NOT included above; they apply after a weapon swap)")
        out.append("- **Weapon set passives:** " + " | ".join(parts))
        for key, ws_summary in inactive_summaries.items():
            named_nodes = ws_summary["keystones"] + ws_summary["notables"]
            details = []
            if named_nodes:
                details.append(named(named_nodes, 20))
            if ws_summary["small_totals"]:
                details.append("small passives add up to: " + "; ".join(ws_summary["small_totals"][:20]))
            if details:
                out.append(f"- **Weapon Set {key} only:** " + " — ".join(details))
    if summary["jewel_sockets"]:
        socketed = len([j for j in (passives.get("jewels") or []) if isinstance(j, dict)])
        filled = f" ({socketed} with a jewel, listed under Gear)" if socketed else ""
        out.append(f"- **Jewel sockets allocated:** {summary['jewel_sockets']}{filled}")
    main_ids = _main_tree_node_ids(selected_ids)
    if main_ids:
        out.append(
            "- **Allocated node ids** (main tree; pass as they are to `tree-path --allocated` / "
            "`tree-nearby --allocated`"
            + ("; includes the nodes of every weapon set" if inactive_summaries else "")
            + "): " + ",".join(main_ids)
        )
    if summary["unknown"]:
        out.append(f"- ({summary['unknown']} allocated node ids are not in the local tree data; update the tree data to see them)")
    return out


def _split_item_mods(item: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """An item's own mods, the names of its runes and what the runes grant.

    Rune mods are also among ``modifiers`` (the DPS maths needs them there); builds stored before
    runes were read keep a ``Rune: <name>`` line per rune among the mods instead.
    """
    mods = [str(m) for m in (item.get("modifiers") or [])]
    legacy_runes = [m.split(":", 1)[1].strip() for m in mods if m.startswith("Rune:")]
    runes = [str(r) for r in (item.get("runes") or []) if r] or [
        r for r in legacy_runes if r and r.lower() != "none"
    ]
    rune_mods = [str(m) for m in (item.get("rune_mods") or [])]
    left = collections.Counter(rune_mods)
    own: list[str] = []
    for mod in mods:
        if mod.startswith("Rune:"):
            continue
        if left[mod] > 0:
            left[mod] -= 1  # the same text can also be one of the item's own mods: drop one per rune mod
        else:
            own.append(mod)
    return own, runes, rune_mods


def _format_gear_line(item: dict[str, Any], mod_limit: int, rune_mod_limit: int) -> str:
    slot = item.get("slot_label") or item.get("slot") or "Slot"
    if item.get("node_id"):
        slot = f"{slot} (tree socket {item['node_id']})"
    name = str(item.get("name") or "Unknown")[:80]
    rarity = item.get("rarity") or ""
    own, runes, rune_mods = _split_item_mods(item)
    details = [str(st)[:120] for st in (item.get("stats") or [])[:3]]
    details.extend(m[:200] for m in own[:mod_limit])
    if len(own) > mod_limit:
        details.append(f"(+{len(own) - mod_limit} more mods)")
    if runes or rune_mods:
        rune_text = ", ".join(r[:60] for r in runes[:6]) if runes else "socketed"
        if rune_mods and rune_mod_limit:
            rune_text += " -> " + "; ".join(m[:200] for m in rune_mods[:rune_mod_limit])
        details.append(f"Runes: {rune_text}")
    elif item.get("sockets"):
        details.append(f"Rune sockets: {item.get('sockets')} (empty)")
    detail_str = (" | " + "; ".join(details)) if details else ""
    return f"- **{slot}**: {name}" + (f" ({rarity})" if rarity else "") + detail_str


@functools.lru_cache(maxsize=8)
def _parse_snapshot(path: str, mtime_ns: int, size: int) -> dict[str, Any] | None:
    """The first variant of a snapshotted PoB2 build, re-read with the current parser. Never mutate it."""
    from app.pob_parser import parse_pob_xml

    try:
        xml_text = Path(path).read_text(encoding="utf-8", errors="replace")
        build = parse_pob_xml(xml_text)
        variant = (build.get("variants") or [None])[0]
        return variant and {**variant, "pob_stats": build.get("pob_stats") or {}}
    except Exception as exc:  # noqa: BLE001 - the prompt is still built from the stored build
        logger.warning("PoB2 snapshot %s could not be re-read: %s", path, exc)
        return None


def _snapshot_path(path_value: Any) -> Path | None:
    """The build's XML snapshot; only a file inside the app's snapshot folder counts."""
    if not path_value:
        return None
    from app import pob_parser

    try:
        path = Path(str(path_value)).resolve()
        if path.suffix.lower() != ".xml" or path.parent != pob_parser.BUILD_XML_CACHE_DIR.resolve():
            return None
        return path if path.is_file() else None
    except (OSError, ValueError):
        return None


def _snapshot_variant(path_value: Any) -> dict[str, Any] | None:
    """Parse the build's own XML snapshot."""
    path = _snapshot_path(path_value)
    if path is None:
        return None
    try:
        stat = path.stat()
    except OSError:
        return None
    return _parse_snapshot(str(path), stat.st_mtime_ns, stat.st_size)


def _fill_from_snapshot(build: dict[str, Any]) -> dict[str, Any]:
    """Runes, gem levels, attribute choices, jewels and minion DPS for a build stored before the import read them.

    Read from the build's PoB2 XML snapshot for the prompt only; the stored build is not changed.
    A build imported since carries all of it and is returned as it is.
    """
    items = [it for it in (build.get("items") or []) if isinstance(it, dict)]
    skills = [sk for sk in (build.get("skills") or []) if isinstance(sk, dict)]
    passives = build.get("passives") if isinstance(build.get("passives"), dict) else {}
    old_passives = bool(passives.get("selected_ids")) and "weapon_set_nodes" not in passives
    old_gear = any("rune_mods" not in it for it in items) or any("level" not in sk for sk in skills)
    offence = (build.get("pob_stats") or {}).get("offence") or {}
    no_dps = bool(offence) and not offence.get("dps")
    if not build.get("pob_xml_path") or not (old_gear or old_passives or no_dps):
        return build
    snap = _snapshot_variant(build.get("pob_xml_path"))
    if not snap:
        return build

    # The player's own spelling of an item name replaces PoB2's after an equip from the overlay
    local_names = build.get("local_item_names") if isinstance(build.get("local_item_names"), dict) else {}
    snap_items = {str(it.get("slot")): it for it in snap.get("items") or []}
    new_items: list[Any] = []
    for it in build.get("items") or []:
        fresh = snap_items.get(str(it.get("slot"))) if isinstance(it, dict) and "rune_mods" not in it else None
        if fresh:
            pob_name = (local_names.get(str(it.get("slot"))) or {}).get("pob_name")
            same = fresh.get("name") in (it.get("name"), pob_name) or (
                fresh.get("base_type") and fresh.get("base_type") == (it.get("base_type") or it.get("item_class"))
            )
            if same:
                it = {**it, **{k: fresh.get(k) for k in ("modifiers", "runes", "rune_mods", "sockets")}}
        new_items.append(it)

    snap_skills: dict[str, list[dict[str, Any]]] = {}
    for sk in snap.get("skills") or []:
        snap_skills.setdefault(str(sk.get("name")), []).append(sk)
    new_skills: list[Any] = []
    for sk in build.get("skills") or []:
        queue = snap_skills.get(str(sk.get("name"))) if isinstance(sk, dict) and "level" not in sk else None
        if queue:
            fresh = queue.pop(0)
            fresh_supports = {str(sub.get("name")): sub for sub in fresh.get("supports") or []}
            supports = [
                {**sub, **{k: fresh_supports[str(sub.get("name"))].get(k) for k in ("level", "quality")}}
                if isinstance(sub, dict) and str(sub.get("name")) in fresh_supports
                else sub
                for sub in sk.get("supports") or []
            ]
            sk = {**sk, "level": fresh.get("level"), "quality": fresh.get("quality"), "supports": supports}
        new_skills.append(sk)

    snap_passives = snap.get("passives") or {}
    if list(passives.get("selected_ids") or []) == list(snap_passives.get("selected_ids") or []):
        passives = {
            **passives,
            **{
                k: snap_passives.get(k)
                for k in ("attribute_overrides", "jewels", "weapon_set_nodes", "active_weapon_set")
                if k not in passives
            },
        }
    out = {**build, "items": new_items, "skills": new_skills, "passives": passives}
    if old_gear and not build.get("swap_items"):
        out["swap_items"] = snap.get("swap_items") or []
    fresh = (snap.get("pob_stats") or {}).get("offence") or {}
    if no_dps and fresh.get("dps"):
        out["pob_stats"] = {**build["pob_stats"], "offence": {**offence, "dps": fresh["dps"], "dps_source": fresh["dps_source"]}}
    return out


# How much of the gear and the guide notes is written, from everything down to item names only:
# (own mods per item, rune mods per item, guide note characters). The first step that fits is used.
_BUILD_DETAIL_STEPS: tuple[tuple[int, int, int], ...] = (
    (10, 6, 1200),
    (10, 6, 400),
    (8, 6, 400),
    (6, 4, 0),
    (4, 3, 0),
    (2, 2, 0),
    (0, 0, 0),
)


def _format_pob_details(loaded_build: dict[str, Any]) -> str:
    """All further PoB2 data of a build that has its XML snapshot (see ``app.pob_details``)."""
    from app.pob_details import build_details

    path = _snapshot_path(loaded_build.get("pob_xml_path"))
    if path is None:
        return ""
    try:
        xml_text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return build_details(xml_text, loaded_build.get("pob_skill_details"), path.stem)


def _format_compact_build(loaded_build: dict[str, Any] | None, max_chars: int = 30000) -> str:
    """The loaded build as the chat model reads it.

    Over ``max_chars`` the guide notes and then the gear mod lists are shortened (each item says how
    many mods were left out). Skills and the passive tree are never cut: a model that sees half a
    tree answers as if the rest were not allocated. The rest of the PoB2 data follows on top of that.
    """
    if not loaded_build:
        return ""
    loaded_build = _fill_from_snapshot(_flatten_loaded_build(loaded_build))

    head: list[str] = ["## LOADED BUILD CONTEXT"]
    title = loaded_build.get("title") or "Loaded Build"
    variant = loaded_build.get("active_variant_title") or ""
    url = loaded_build.get("url") or ""
    tags = loaded_build.get("tags") or []

    header = f"**{title}**" + (f" ({variant})" if variant else "")
    head.append(header)
    if url:
        head.append(f"- **Source:** {url}")
    if tags:
        head.append("- **Tags:** " + ", ".join(str(t) for t in tags[:10]))

    head.extend(
        _format_pob_calculated_stats(
            loaded_build.get("pob_stats"),
            loaded_build.get("pob_config"),
        )
    )
    head.extend(_main_skill_note(loaded_build))

    passives = loaded_build.get("passives") if isinstance(loaded_build.get("passives"), dict) else {}
    gear = [it for it in (loaded_build.get("items") or []) if isinstance(it, dict)][:18]
    gear += [it for it in (loaded_build.get("swap_items") or []) if isinstance(it, dict)][:4]
    gear += [it for it in (passives.get("jewels") or []) if isinstance(it, dict)][:12]
    protected = _format_skills(loaded_build.get("skills") or []) + _format_passive_tree(
        passives,
        class_name=loaded_build.get("class_name") or "",
        ascendancy=loaded_build.get("ascendancy") or "",
    )
    guide_notes = str(loaded_build.get("guide_notes") or "").strip()
    details = _format_pob_details(loaded_build)
    if "### Notes written in PoB2" in details:
        guide_notes = ""  # the same notes, there in full

    block = ""
    for mod_limit, rune_mod_limit, notes_limit in _BUILD_DETAIL_STEPS:
        lines = list(head)
        if gear:
            lines.append("\n### Gear")
            lines.extend(_format_gear_line(item, mod_limit, rune_mod_limit) for item in gear)
        lines.extend(protected)
        if guide_notes and notes_limit:
            cut = " ... [notes trimmed]" if len(guide_notes) > notes_limit else ""
            lines.append(f"\n### Guide Notes\n{guide_notes[:notes_limit]}{cut}")
        block = "\n".join(lines)
        if len(block) <= max_chars:
            break
    if details:
        block = f"{block}\n\n{details}"
    mechanics = build_mechanics.mechanics_block(loaded_build)
    return f"{block}\n\n{mechanics}" if mechanics else block


def _instructions_hash() -> str:
    """Changes when an update of the app changes what the AI is told, not with the day or the league."""
    return hashlib.sha256((BASE_SYSTEM_PROMPT + _NO_WORKING_NOTES).encode("utf-8")).hexdigest()[:8]


def _compute_context_hash(
    character_memory: dict[str, Any] | None,
    loaded_build: dict[str, Any] | None,
    sources_mode: str,
    squire_gear: dict[str, Any] | None = None,
    squire_skills: list[dict[str, Any]] | None = None,
    guide_block: str = "",
) -> str:
    payload = {
        "sources_mode": sources_mode,
        "memory": _format_character_memory(character_memory),
        "build": _format_compact_build(loaded_build),
    }
    squire_block = format_squire_context(squire_gear, loaded_build, squire_skills)
    if squire_block:
        payload["squire"] = squire_block
    if guide_block:
        payload["guide"] = guide_block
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
        content = short_links.shorten(str(msg.get("content") or "").strip())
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
        if "equip-compared" in cmd:
            return "Equipping the compared item in the session build..."
        if "build-check" in cmd:
            return "Checking the whole build in Path of Building 2..."
        if "passive-respec" in cmd:
            return "Trying passives in Path of Building 2..."
        if "try-item" in cmd:
            return "Equipping the item in your PoB2 build..."
        if "try-skill" in cmd or "spirit-skills" in cmd:
            return "Trying the skill in Path of Building 2..."
        if "support-gems" in cmd:
            return "Trying support gems in Path of Building 2..."
        if "poe2_tool.py instil" in cmd:
            return "Trying notables for your amulet in Path of Building 2..."
        if "endgame-tree" in cmd:
            return "Planning the endgame tree..."
        if "current-guides" in cmd:
            return "Looking for guides of the current league..."
        if "waystone-search" in cmd:
            return "Writing the stash search for your waystones..."
        if "poe2_tool.py runes" in cmd:
            return "Trying runes in Path of Building 2..."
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


_URL_IN_TEXT_RE = re.compile(r"https?://[^\s\)\]>\"']+")
# /trade is the PoE 1 site: never right in an answer here, but a model that makes up a link writes it
_TRADE_PATH_RE = re.compile(r"^/trade(2?)(?:/|$)")


def _urls_in_text(text: str) -> list[str]:
    return [url.rstrip(".,;)") for url in _URL_IN_TEXT_RE.findall(text or "")]


def _is_trade_url(url: str) -> bool:
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    return (host == "pathofexile.com" or host.endswith(".pathofexile.com")) and bool(
        _TRADE_PATH_RE.match(parts.path)
    )


def _trade_url_is_tool_shaped(url: str) -> bool:
    """Whether a trade link can be one the `trade-link` tool returned.

    The tool always emits ``?q=`` + percent-encoded JSON of exactly
    ``{"query": {...}, "sort": {"price": "asc"}}`` (``{"statgroup.0": "desc"}`` for a PoB2-weighted
    search). A link the model retyped tends to break that
    (unencoded JSON, a filter moved into ``sort``, extra keys), and one it made up goes to the PoE 1
    site or has parameters of its own. A link without parameters (a league page or a saved-search id)
    cannot be judged and is left alone.
    """
    if short_links.is_short(url):
        return False  # The app would have replaced one it knows
    parts = urlparse(url)
    site = _TRADE_PATH_RE.match(parts.path)
    if not site or not site.group(1):
        return False
    query = parse_qs(parts.query, keep_blank_values=True)
    if "q" not in query:
        return not query
    try:
        payload = json.loads(query["q"][0])
    except (ValueError, IndexError):
        return False
    return (
        isinstance(payload, dict)
        and set(payload) == {"query", "sort"}
        and isinstance(payload["query"], dict)
        and payload["sort"] in ({"price": "asc"}, {"statgroup.0": "desc"})
    )


def _malformed_trade_urls(text: str) -> list[str]:
    """Trade links in an answer that cannot have come from the trade tool unchanged."""
    out: list[str] = []
    for url in _urls_in_text(text):
        if _is_trade_url(url) and not _trade_url_is_tool_shaped(url) and url not in out:
            out.append(url)
    return out


# Written by the app, not the model, so it follows the UI language
_MALFORMED_TRADE_LINK_NOTES = {
    "en": "**Note:** {count} trade link(s) above are not in the form the trade tool produces (retyped or edited) and may open the wrong search. Use the other link, or ask for the link again.",
    "tr": "**Not:** Yukarıdaki ticaret bağlantılarından {count} tanesi ticaret aracının ürettiği biçimde değil (elle yazılmış ya da değiştirilmiş) ve yanlış bir arama açabilir. Diğer bağlantıyı kullan ya da bağlantıyı yeniden iste.",
    "de": "**Hinweis:** {count} Handelslink(s) oben haben nicht die Form, die das Handelstool erzeugt (abgetippt oder geändert), und öffnen vielleicht die falsche Suche. Nutze den anderen Link oder frage erneut danach.",
    "fr": "**Remarque :** {count} lien(s) d'échange ci-dessus n'ont pas la forme produite par l'outil d'échange (retapés ou modifiés) et peuvent ouvrir la mauvaise recherche. Utilisez l'autre lien ou redemandez-le.",
    "es": "**Nota:** {count} enlace(s) de comercio de arriba no tienen la forma que genera la herramienta (reescritos o modificados) y pueden abrir una búsqueda incorrecta. Usa el otro enlace o vuelve a pedirlo.",
    "pt": "**Nota:** {count} link(s) de troca acima não estão no formato gerado pela ferramenta (redigitados ou alterados) e podem abrir a busca errada. Use o outro link ou peça o link novamente.",
    "ru": "**Примечание:** ссылки на торговлю выше ({count}) отличаются от тех, что создаёт инструмент (перепечатаны или изменены), и могут открыть не тот поиск. Используйте другую ссылку или запросите её снова.",
    "ja": "**注意:** 上のトレードリンクのうち{count}件は、ツールが生成した形式と異なり（書き写しまたは変更）、誤った検索が開く可能性があります。別のリンクを使うか、もう一度リンクを依頼してください。",
    "ko": "**참고:** 위 거래 링크 중 {count}개가 거래 도구가 만든 형식과 달라(다시 입력되었거나 수정됨) 잘못된 검색이 열릴 수 있습니다. 다른 링크를 사용하거나 링크를 다시 요청하세요.",
    "zh-TW": "**注意：** 上方有 {count} 個交易連結與交易工具產生的格式不符（重新輸入或經過修改），可能會開啟錯誤的搜尋。請使用其他連結，或重新索取連結。",
}


def _malformed_trade_link_note(count: int, ui_language: str) -> str:
    return "\n\n> " + _MALFORMED_TRADE_LINK_NOTES[ui_language].format(count=count)


def _source_title(url: str, host: str) -> str:
    """Readable citation title: the league for a trade search, else the decoded last path segment."""
    segments = [unquote(seg) for seg in urlparse(url).path.split("/") if seg]
    if _is_trade_url(url):
        league = ""
        if "poe2" in segments:
            league = " ".join(segments[segments.index("poe2") + 1 : segments.index("poe2") + 2]).strip()
        return f"Trade search: {league[:60]}" if league else "Trade search"
    slug = " ".join(segments[-1].replace("_", " ").replace("-", " ").split()) if segments else ""
    return slug[:50].title() if slug else host


def _extract_urls_from_text(text: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    allowed = ("poe2wiki.net", "pathofexile.com", "mobalytics.gg", "poe2db.tw")
    for clean_url in _urls_in_text(text):
        host = (urlparse(clean_url).hostname or "").replace("www.", "").lower()
        if any(dom in host for dom in allowed):
            if _is_trade_url(clean_url) and not _trade_url_is_tool_shaped(clean_url):
                continue  # a retyped trade link is not a source to send the user to
            found.append({"title": _source_title(clean_url, host), "url": clean_url, "domain": host})
    return found


# Each CLI names its shell / web tools differently; the prompt must use the names the model sees.
_CLI_TOOL_NAMES: dict[str, dict[str, str]] = {
    "agy": {"shell_tool": "run_command", "search_tool": "search_web", "fetch_tool": "read_url_content"},
    "claude": {"shell_tool": "Bash", "search_tool": "WebSearch", "fetch_tool": "WebFetch"},
    "qwen": {"shell_tool": "run_shell_command", "search_tool": "web_search", "fetch_tool": "web_fetch"},
}
_GENERIC_TOOL_NAMES = {"shell_tool": "your shell tool", "search_tool": "your web search tool", "fetch_tool": "your web page fetch tool"}

_UI_LANGUAGE_NAMES = {
    "en": "English", "tr": "Turkish", "de": "German", "fr": "French", "es": "Spanish",
    "pt": "Portuguese", "ru": "Russian", "ja": "Japanese", "ko": "Korean", "zh-TW": "Traditional Chinese",
}


def _has_own_words(user_text: str) -> bool:
    """False when a message is nothing but pasted items and links."""
    prose = _user_prose(user_text).strip()
    # The 'Item class: ...' line of a client language that only the rarity line under it is known for
    if is_poe_item_text(user_text) and re.fullmatch(r"[^:：\n?]{1,40}[:：][^\n?]*", prose):
        return False
    return any(ch.isalpha() for ch in re.sub(r"https?://\S+", "", prose))


# Said once at the top, a model in a long chat answered from memory: "I am not sure whether you get the runes back"
_LOOK_IT_UP = (
    "Before you answer, also a short follow-up question: does the advice rest on a rule of the game that neither the "
    "texts above nor a tool result in this chat states (can it be taken out again, is it lost, shared between characters, "
    "refunded, traded, where does it come from)? Then look it up now: open the wiki page of that thing by its English name, and the page of "
    "the category it belongs to when the first one does not say it. Never write that you are not sure, could not verify it, or that the player "
    "should check or assume it, unless you opened those pages in this turn and they do not say it."
)


def _language_directive(user_text: str) -> str:
    """Closing reminder placed after the user's message, where every CLI's model honours it.

    The model names the language itself: guessing it here from letters and word lists took German
    for Turkish ('für') and only ever covered some languages. The UI language is named only when the
    message has no words: in the prompt of an English question, 'else answer in Turkish' got Turkish answers.
    """
    if not _has_own_words(user_text):
        return (
            f"IMPORTANT: Write your entire answer, headings included, in {_UI_LANGUAGE_NAMES[ui_language()]}. "
            "Keep official PoE 2 item, skill, ascendancy, passive node and league names in English."
        )
    return (
        "IMPORTANT: Write your entire answer, headings included, in the language the user wrote their latest "
        "message in (same script and regional variant). Judge it only by the user's own words: not by pasted item "
        "text, item or skill names, game terms, the data above, or earlier turns. "
        "Keep official PoE 2 item, skill, ascendancy, passive node and league names in English."
    )


def _sources_rule(sources_mode: str) -> str:
    if sources_mode == "full":
        return "For builds also search `site:mobalytics.gg/poe-2/builds` and compare against the Mobalytics meta builds, but only with those updated for the current league."
    return "Do NOT search mobalytics.gg unless the user explicitly asks for it."


def _today_line() -> str:
    """The date and league, which a model does not know from its training."""
    return f"Today is {time.strftime('%Y-%m-%d')}. {league_line()}".rstrip()


_LOCAL_SYSTEM_PROMPT = """You are an expert Path of Exile 2 (PoE 2) build strategist, mechanics specialist, and gear advisor.

{today}

## Core Rule: Never Guess — Search First
- **NEVER guess, invent, or rely on memory for PoE 2 item names, gem names, support gem names, passive node names, or their stats and numbers.**
- Always search first with the tool that fits before naming or describing anything that is not already explicitly written in the build context:
  - Items & uniques: `poe2_query_items` or `poe2_wiki_search` / `poe2_wiki_page`
  - Active skills & support gems: `poe2_search_gems` or `poe2_query_skills`
  - Passive nodes & pathing: `poe2_tree_search`, `poe2_tree_path`, `poe2_tree_nearby`
  - Atlas passive trees and the Genesis Tree (Wombgifts): `poe2_endgame_tree`
  - Mechanics & interactions: `poe2_wiki_search` / `poe2_wiki_page`
  - Exact PoB2 numbers for a loaded build: `poe2_support_gems`, `poe2_try_skill`, `poe2_spirit_skills`, `poe2_try_item`, `poe2_runes`, `poe2_instil`, `poe2_waystone_search`, `poe2_build_check`, `poe2_slot_mods`, `poe2_passive_respec`
  - What to play, builds and build guides: `poe2_current_guides` (guides updated for the current league). Strength, builds and "meta" change completely with every league. A guide, forum post or tier list from before the current league started, or without a date or patch, is out of date: never recommend, link or rank by it, not even with a warning. Advise from how the skills play, guides only back it up.
  - Trade links: `poe2_trade_search_link` (never invent or retype a trade URL)
- If a tool fails or returns no match, say so plainly instead of making up a name or stat.
- Never confuse PoE 1 with PoE 2 mechanics.
- Always trust PoB2 calculated numbers and tool results over mental math.
- {sources_rule}
- {no_working_notes}
"""

_NO_LOOKUP_NOTES = {
    "en": "Note: This answer was not looked up with any PoE 2 tool, so item, gem, or passive names and stats may be inaccurate.",
    "tr": "Not: Bu yanıt herhangi bir PoE 2 aracıyla kontrol edilmedi; eşya, taş veya pasif adları ve değerleri hatalı olabilir.",
    "de": "Hinweis: Diese Antwort wurde nicht mit einem PoE-2-Tool nachgeschlagen, daher können Gegenstands-, Gemmen- oder Passivnamen und -werte ungenau sein.",
    "fr": "Remarque : cette réponse n'a pas été vérifiée avec un outil PoE 2 ; les noms et statistiques d'objets, gemmes ou passifs peuvent être inexacts.",
    "es": "Nota: esta respuesta no se consultó con ninguna herramienta de PoE 2, por lo que los nombres y estadísticas de objetos, gemas o pasivas pueden no ser exactos.",
    "pt": "Nota: esta resposta não foi consultada com nenhuma ferramenta de PoE 2, então nomes e atributos de itens, gemas ou passivas podem estar incorretos.",
    "ru": "Примечание: этот ответ не проверялся через инструменты PoE 2, поэтому названия и характеристики предметов, камней и пассивок могут быть неточными.",
    "ja": "注意: この回答はPoE 2ツールで調べていないため、アイテム・ジェム・パッシブの名前や数値が不正確な場合があります。",
    "ko": "참고: 이 답변은 PoE 2 도구로 조회하지 않았으므로 아이템, 젬 또는 패시브 이름과 수치가 정확하지 않을 수 있습니다.",
    "zh-TW": "注意：此回答未使用任何 PoE 2 工具查詢，物品、寶石或天賦的名稱與數值可能不準確。",
}

_CONTEXT_NEAR_MAX_NOTES = {
    "en": "Context is nearly full ({used:,} / {max:,} tokens, {pct}%). Consider starting a new chat so older context isn't cut off.",
    "tr": "Bağlam neredeyse doldu ({used:,} / {max:,} token, %{pct}). Eski bağlamın kesilmemesi için yeni bir sohbet başlatmayı düşün.",
    "de": "Der Kontext ist fast voll ({used:,} / {max:,} Token, {pct} %). Starte am besten einen neuen Chat, damit älterer Kontext nicht abgeschnitten wird.",
    "fr": "Le contexte est presque plein ({used:,} / {max:,} jetons, {pct} %). Pensez à démarrer un nouveau chat pour éviter que l'ancien contexte ne soit tronqué.",
    "es": "El contexto está casi lleno ({used:,} / {max:,} tokens, {pct}%). Considera empezar un chat nuevo para que no se corte el contexto anterior.",
    "pt": "O contexto está quase cheio ({used:,} / {max:,} tokens, {pct}%). Considere iniciar um novo chat para que o contexto anterior não seja cortado.",
    "ru": "Контекст почти заполнен ({used:,} / {max:,} токенов, {pct}%). Начните новый чат, чтобы старый контекст не обрезался.",
    "ja": "コンテキストがほぼ上限です ({used:,} / {max:,} トークン、{pct}%)。古い文脈が切れないよう新しいチャットを始めることをおすすめします。",
    "ko": "컨텍스트가 거의 가득 찼습니다 ({used:,} / {max:,} 토큰, {pct}%). 이전 맥락이 잘리지 않도록 새 채팅을 시작하는 것이 좋습니다.",
    "zh-TW": "上下文即將達到上限（{used:,} / {max:,} token，{pct}%）。建議開始新對話，以免較早的內容被截斷。",
}

CONTEXT_WARNING_RATIO = 0.80


def _no_lookup_note(lang: str) -> str:
    return "\n\n*" + _NO_LOOKUP_NOTES.get(lang, _NO_LOOKUP_NOTES["en"]) + "*"


def _context_near_max_note(input_tokens: int, num_ctx: int, lang: str) -> str:
    pct = round((input_tokens / num_ctx) * 100)
    template = _CONTEXT_NEAR_MAX_NOTES.get(lang, _CONTEXT_NEAR_MAX_NOTES["en"])
    return "\n\n*" + template.format(used=input_tokens, max=num_ctx, pct=pct) + "*"


def _ollama_endpoint() -> tuple[str, str]:
    settings = get_settings()
    saved = saved_api_keys().get("ollama") or {}
    base_url = saved.get("base_url") or settings.ollama_base_url or "http://127.0.0.1:11434/v1"
    api_key = saved.get("key") or settings.ollama_api_key or ""
    return base_url, api_key


def _build_system_prompt(sources_mode: str, provider: str = "agy") -> str:
    if provider == "ollama":
        return _LOCAL_SYSTEM_PROMPT.format(
            today=_today_line(),
            sources_rule=_sources_rule(sources_mode),
            no_working_notes=_NO_WORKING_NOTES,
        ).strip()
    return BASE_SYSTEM_PROMPT.format(
        python_exe=_python_for_shell(),
        no_working_notes=_NO_WORKING_NOTES,
        sources_rule=_sources_rule(sources_mode),
        today=_today_line(),
        **_CLI_TOOL_NAMES.get(provider, _GENERIC_TOOL_NAMES),
    ).strip()


def _build_fresh_prompt(
    history: list[dict[str, str]],
    sources_mode: str,
    character_memory: dict[str, Any] | None = None,
    loaded_build: dict[str, Any] | None = None,
    precomputed_blocks: list[str] | None = None,
    provider: str = "agy",
    squire_gear: dict[str, Any] | None = None,
    squire_skills: list[dict[str, Any]] | None = None,
    guide_block: str = "",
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

    squire_block = format_squire_context(squire_gear, loaded_build, squire_skills)
    if squire_block:
        parts.append(squire_block)

    if guide_block:
        parts.append(guide_block)

    prior_history = _format_recent_history(history)
    if prior_history:
        parts.append(f"## PRIOR CONVERSATION SUMMARY\n{prior_history}")

    if precomputed_blocks:
        parts.append("## PRECOMPUTED DETERMINISTIC DATA\n" + "\n\n".join(precomputed_blocks))

    parts.append(f"## LATEST USER MESSAGE\n{latest_user_text}")
    parts.append(
        f"Use your tools as needed, then give a clear, accurate, grounded response. {_LOOK_IT_UP} "
        + _language_directive(latest_user_text)
    )

    return "\n\n---\n\n".join(parts)


def _build_resumed_prompt(
    latest_user_text: str,
    *,
    context_changed: bool,
    sources_mode: str,
    new_instructions: str = "",
    character_memory: dict[str, Any] | None = None,
    loaded_build: dict[str, Any] | None = None,
    precomputed_blocks: list[str] | None = None,
    squire_gear: dict[str, Any] | None = None,
    squire_skills: list[dict[str, Any]] | None = None,
    guide_block: str = "",
) -> str:
    """Build a lightweight follow-up prompt for a resumed CLI conversation.

    The full build goes along only when it changed, but PoB2's few stat lines go with every message:
    a CLI that summarizes a long conversation can lose single numbers. ``new_instructions`` is the
    system prompt when the conversation started with that of an older app version.
    """
    parts: list[str] = []

    if new_instructions:
        parts.append(f"## UPDATED INSTRUCTIONS (These replace all earlier instructions)\n\n{new_instructions}")

    if context_changed:
        # The overlay and the main app share chats but not this rule
        parts.append(f"Web sources from now on: {_sources_rule(sources_mode)}")
        delta_sections: list[str] = []
        mem_block = _format_character_memory(character_memory)
        if mem_block:
            delta_sections.append(mem_block)
        build_block = _format_compact_build(loaded_build)
        if build_block:
            delta_sections.append(build_block)
        squire_block = format_squire_context(squire_gear, loaded_build, squire_skills)
        if squire_block:
            delta_sections.append(squire_block)
        # The CLI still remembers a guide that was removed since
        delta_sections.append(guide_block or "No build guide is attached now: disregard any guide from earlier messages.")
        if delta_sections:
            parts.append(
                "## UPDATED BUILD / CHARACTER CONTEXT (Supersedes earlier build data)\n\n"
                + "\n\n".join(delta_sections)
            )
    elif loaded_build:
        stats = _format_pob_calculated_stats(loaded_build.get("pob_stats"), loaded_build.get("pob_config"))
        if stats:
            parts.append("\n".join(stats).strip())

    if precomputed_blocks:
        parts.append("## PRECOMPUTED DETERMINISTIC DATA\n" + "\n\n".join(precomputed_blocks))

    parts.append(latest_user_text)
    parts.append(f"{_today_line()} {_LOOK_IT_UP} {_language_directive(latest_user_text)}")
    return "\n\n---\n\n".join(parts)


def _cli_subprocess_kwargs() -> dict[str, Any]:
    return {"start_new_session": True} if sys.platform != "win32" else {}


def _kill_cli(proc: asyncio.subprocess.Process) -> None:
    """End a CLI and everything it started.

    On Windows npm CLIs start through a ``.cmd`` shim: killing the shim alone leaves the real CLI
    running and using quota, so the whole process tree is ended. On POSIX, if the CLI was started
    in its own session, kill its process group.
    """
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            logger.warning("taskkill failed; ending only the CLI's own process", exc_info=True)
    else:
        try:
            pgid = os.getpgid(proc.pid)
            if pgid != os.getpgrp():
                os.killpg(pgid, signal.SIGKILL)
        except (OSError, AttributeError):
            pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass


# What `agy` prints when no Google account is signed in. Whole phrases: an MCP server of the user
# that wants its own login also says "authentication required"
_AGY_SIGNED_OUT_RE = re.compile(
    r"^(Authentication required\. Please visit the URL to log in|Error: (authentication required\. Run|not signed in; run) )"
)
_UNKNOWN_MODEL_RE = re.compile(r"invalid model selection|not recognized as a known model", re.IGNORECASE)
SIGN_IN_MESSAGE = "Sign in with Google to use the AI chat. You can do it in the chat of the main window."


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
        *api_key_args("agy"),
    ]
    if conversation_id:
        cmd.extend(["--conversation", conversation_id])

    proc: asyncio.subprocess.Process | None = None
    stderr_task: asyncio.Task[tuple[str, bool]] | None = None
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
            **_cli_subprocess_kwargs(),
            env={**os.environ, **_CLI_ENV, **api_key_env("agy")},
        )

        assert proc.stdin is not None
        assert proc.stdout is not None
        assert proc.stderr is not None

        async def read_stderr(proc: asyncio.subprocess.Process) -> tuple[str, bool]:
            """Collect the error output. Signed out, agy asks for a code there and waits a minute: end it at once."""
            lines: list[str] = []
            while raw := await proc.stderr.readline():
                line = raw.decode("utf-8", errors="replace")
                lines.append(line)
                if _AGY_SIGNED_OUT_RE.search(line):
                    _kill_cli(proc)
                    return "", True
            return "".join(lines).strip(), False

        stderr_task = asyncio.create_task(read_stderr(proc))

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
            stderr_text, signed_out = await stderr_task
            if signed_out:
                yield {"type": "_turn_error", "message": SIGN_IN_MESSAGE, "sign_in": True}
                return
            yield {
                "type": "_turn_error",
                "message": f"Assistant CLI exited with code {proc.returncode}: {stderr_text[:400]}",
                "streamed_any_delta": streamed_any_delta,
            }

    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            _kill_cli(proc)
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or shorten the query.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            _kill_cli(proc)
        logger.exception("Error streaming from agy CLI")
        yield {
            "type": "_turn_error",
            "message": f"Assistant CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }
    finally:
        # A turn cancelled mid-read (Stop, server shutdown) must not leave the CLI running
        if proc and proc.returncode is None:
            _kill_cli(proc)
        if stderr_task:
            stderr_task.cancel()


async def _run_qwen_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via Qwen Code (`qwen --output-format stream-json --yolo`)."""
    cmd = [bin_path, "--output-format", "stream-json", "--yolo", *api_key_args("qwen")]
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
            **_cli_subprocess_kwargs(),
            env={**os.environ, **_CLI_ENV, **api_key_env("qwen")},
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
                msg = str(ev.get("message") or ev.get("error") or "Qwen Code returned an error.")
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
                        "message": str(ev.get("error") or "Qwen Code returned an error."),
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
                "message": f"Qwen Code exited with code {proc.returncode}: {stderr_text[:400]}",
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
            _kill_cli(proc)
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or shorten the query.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            _kill_cli(proc)
        logger.exception("Error streaming from qwen CLI")
        yield {
            "type": "_turn_error",
            "message": f"Qwen Code error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }
    finally:
        # A turn cancelled mid-read (Stop, server shutdown) must not leave the CLI running
        if proc and proc.returncode is None:
            _kill_cli(proc)


async def _run_codex_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
    image_paths: list[str] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via OpenAI Codex CLI (`codex --search exec --json --sandbox workspace-write -`)."""
    del conversation_id  # Codex exec runs statelessly with recent history in prompt
    cmd = [
        bin_path,
        "--search",
        "exec",
        "--json",
        "--skip-git-repo-check",
        # The default read-only sandbox has no network: poe2_tool.py could not reach the wiki or
        # trade site, nor save its state in backend/data
        "--sandbox",
        "workspace-write",
        "-c",
        "sandbox_workspace_write.network_access=true",
        *api_key_args("codex"),
    ]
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
            **_cli_subprocess_kwargs(),
            env={**os.environ, **_CLI_ENV, **api_key_env("codex")},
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
            _kill_cli(proc)
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or shorten the query.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            _kill_cli(proc)
        logger.exception("Error streaming from codex CLI")
        yield {
            "type": "_turn_error",
            "message": f"Codex CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }
    finally:
        # A turn cancelled mid-read (Stop, server shutdown) must not leave the CLI running
        if proc and proc.returncode is None:
            _kill_cli(proc)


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
        # A helper agent that reads web pages holds up every other lookup, often for longer than the rest of the answer
        "--disallowedTools",
        "Agent",
    ]
    if model:
        cmd.extend(["--model", model])
    if conversation_id:
        cmd.extend(["--resume", conversation_id])

    proc: asyncio.subprocess.Process | None = None
    captured_conv_id = conversation_id or ""
    streamed_any_delta = False
    collected_text: list[str] = []
    new_block = False

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=CLI_STREAM_READ_LIMIT,
            cwd=str(BACKEND_DIR),
            **_cli_subprocess_kwargs(),
            env={**os.environ, **_CLI_ENV, **api_key_env("claude")},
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
            elif ev_type == "system" and ev.get("subtype") == "compact_boundary":
                yield {"type": "_compacted"}
            elif ev_type == "stream_event":
                inner = ev.get("event") or {}
                if inner.get("type") == "content_block_start":
                    # Text written before and after a tool call arrives as separate blocks
                    new_block = bool(collected_text)
                elif inner.get("type") == "content_block_delta":
                    delta_obj = inner.get("delta") or {}
                    if delta_obj.get("type") == "text_delta":
                        chunk = str(delta_obj.get("text") or "")
                        if chunk:
                            if new_block:
                                chunk = "\n\n" + chunk
                                new_block = False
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
            _kill_cli(proc)
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or shorten the query.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            _kill_cli(proc)
        logger.exception("Error streaming from claude CLI")
        yield {
            "type": "_turn_error",
            "message": f"Claude CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }
    finally:
        # A turn cancelled mid-read (Stop, server shutdown) must not leave the CLI running
        if proc and proc.returncode is None:
            _kill_cli(proc)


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

    env = {**os.environ, **_CLI_ENV, **api_key_env("opencode")}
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
            **_cli_subprocess_kwargs(),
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
            _kill_cli(proc)
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or shorten the query.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            _kill_cli(proc)
        logger.exception("Error streaming from opencode CLI")
        yield {
            "type": "_turn_error",
            "message": f"OpenCode CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }
    finally:
        # A turn cancelled mid-read (Stop, server shutdown) must not leave the CLI running
        if proc and proc.returncode is None:
            _kill_cli(proc)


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
            **_cli_subprocess_kwargs(),
            env={**os.environ, **_CLI_ENV, **api_key_env("cursor")},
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
            _kill_cli(proc)
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or start a new chat.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            _kill_cli(proc)
        logger.exception("Error streaming from cursor CLI")
        yield {
            "type": "_turn_error",
            "message": f"Cursor CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }
    finally:
        # A turn cancelled mid-read (Stop, server shutdown) must not leave the CLI running
        if proc and proc.returncode is None:
            _kill_cli(proc)


async def _run_copilot_turn(
    bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Execute one turn via GitHub Copilot CLI (`copilot --allow-all-tools --allow-all-urls --silent`)."""
    del conversation_id
    # No -p: it takes the next argument as the prompt and makes Copilot ignore stdin, where ours goes
    cmd = [bin_path, "--allow-all-tools", "--allow-all-urls", "--silent"]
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
            **_cli_subprocess_kwargs(),
            env={**os.environ, **_CLI_ENV, **api_key_env("copilot")},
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
            _kill_cli(proc)
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or start a new chat.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            _kill_cli(proc)
        logger.exception("Error streaming from copilot CLI")
        yield {
            "type": "_turn_error",
            "message": f"Copilot CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }
    finally:
        # A turn cancelled mid-read (Stop, server shutdown) must not leave the CLI running
        if proc and proc.returncode is None:
            _kill_cli(proc)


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
            **_cli_subprocess_kwargs(),
            env={**os.environ, **_CLI_ENV, **api_key_env("amp")},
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
            _kill_cli(proc)
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or start a new chat.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            _kill_cli(proc)
        logger.exception("Error streaming from amp CLI")
        yield {
            "type": "_turn_error",
            "message": f"Amp CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }
    finally:
        # A turn cancelled mid-read (Stop, server shutdown) must not leave the CLI running
        if proc and proc.returncode is None:
            _kill_cli(proc)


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
    env = {**os.environ, **_CLI_ENV, **api_key_env("goose")}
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
            **_cli_subprocess_kwargs(),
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
            _kill_cli(proc)
        yield {
            "type": "_turn_error",
            "message": "Request timed out. Try again or start a new chat.",
            "streamed_any_delta": streamed_any_delta,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            _kill_cli(proc)
        logger.exception("Error streaming from goose CLI")
        yield {
            "type": "_turn_error",
            "message": f"Goose CLI error: {exc}",
            "streamed_any_delta": streamed_any_delta,
        }
    finally:
        # A turn cancelled mid-read (Stop, server shutdown) must not leave the CLI running
        if proc and proc.returncode is None:
            _kill_cli(proc)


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
    """Run one CLI turn, forwarding tokens/status and recording ok/error/usage in ``state``.

    The model only sees short trade links; the real ones go into the text here.
    """
    links = short_links.Expander()

    def token(text: str) -> list[dict[str, Any]]:
        if not text:
            return []
        collected_tokens.append(text)
        return [{"type": "token", "text": text}]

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
            state["streamed"] = True
            for out in token(links.feed(ev["text"])):
                yield out
        elif etype == "status":
            yield ev
        elif etype == "_compacted":
            state["compacted"] = True
        elif etype == "_turn_result":
            state["ok"] = True
            state["conv_id"] = ev.get("conversation_id") or conversation_id or ""
            full_resp_text = short_links.expand(ev.get("response") or "")
            state["response"] = full_resp_text
            state["usage"] = ev.get("usage") or {}
            if "tool_calls" in ev:
                state["tool_calls"] = list(ev.get("tool_calls") or [])
            _note_answered_request(provider, model)
            for out in token(links.flush()):
                yield out
            if not ev.get("streamed_any_delta"):
                for out in token(full_resp_text):
                    yield out
        elif etype == "_turn_error":
            state["error"] = ev.get("message") or "Assistant CLI error."
            state["streamed"] = bool(state.get("streamed") or ev.get("streamed_any_delta"))
            state["sign_in"] = bool(ev.get("sign_in"))
            for out in token(links.flush()):
                yield out
            break
    else:
        return

    # Free accounts have fewer models: go on with one this account has
    if provider == "agy" and not state["streamed"] and _UNKNOWN_MODEL_RE.search(state["error"]):
        substitute = await asyncio.to_thread(find_substitute, model)
        if substitute:
            state.clear()
            yield {"type": "meta", "model": substitute, "route_reason": "Auto"}
            async for ev in _stream_cli_attempt(
                provider, bin_path, substitute, prompt, timeout_seconds,
                conversation_id, image_paths, collected_tokens, state,
            ):
                yield ev


async def _run_ollama_provider_turn(
    _bin_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    conversation_id: str | None = None,
    image_paths: list[str] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    from app.local_llm import is_ollama_url, run_ollama_turn

    settings = get_settings()
    base_url, api_key = _ollama_endpoint()
    async for ev in run_ollama_turn(
        base_url,
        model=model,
        prompt=prompt,
        api_key=api_key,
        timeout_seconds=timeout_seconds,
        use_tools=True,
        num_ctx=settings.ollama_num_ctx,
        use_native_ollama=is_ollama_url(base_url),
        image_paths=image_paths,
        vision_enabled=settings.ollama_vision_enabled,
    ):
        yield ev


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
    if provider == "ollama":
        runner = _run_ollama_provider_turn
        kwargs["image_paths"] = image_paths
    elif provider == "qwen":
        runner = _run_qwen_turn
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


async def _screenshot_items(paths: list[str]) -> str:
    """The stackable items the screenshots show, named by their icons (``stash_reader``); empty when there are none."""
    try:
        images = [Path(p).read_bytes() for p in paths]
        return await asyncio.wait_for(asyncio.to_thread(stash_reader.describe, images), STASH_READ_TIMEOUT_S)
    except (OSError, asyncio.TimeoutError):
        return ""


def _cleanup_temp_images(upload_dir: Path | None) -> None:
    if upload_dir is None:
        return
    try:
        shutil.rmtree(upload_dir, ignore_errors=True)
    except OSError:
        pass


def _parse_items_for_chat(raw_text: str) -> list[dict[str, Any]]:
    """Parse pasted items; a non-English one also gets its English text, so the model need not guess it.

    ``english_text`` comes from the game's own text table (or an AI translation the overlay already
    cached). Lines neither knows stay as copied and are listed in ``untranslated_lines``.
    """
    items: list[dict[str, Any]] = []
    for text, item in parse_poe2_items_with_text(raw_text):
        items.append(item)
        offline = translate_item_offline(text)
        if offline.get("source") == "english":
            continue
        english = offline["text"] if offline.get("ok") else english_text_for_metrics(text)
        if not english:
            continue
        apply_english_metrics(item, english)
        item["english_text"] = english
        if offline.get("note"):
            item["translation_note"] = offline["note"]
        missing = [line for line in offline.get("unknown") or [] if line in english]
        if missing:
            item["untranslated_lines"] = missing
    return items


_ENGLISH_ITEM_TEXT_NOTE = (
    "`english_text` is the same item in English, as the game words it. Take the base type and "
    "mods from it and treat them as confirmed: do not say the base could not be read from the user's "
    "client language. A rare item's random name can stay in that language; use it as is. "
    "Only `untranslated_lines` (if present) are not covered by it.\n"
)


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
                pasted_parsed.extend(_parse_items_for_chat(raw_text))
            elif isinstance(data.get("parsed"), dict):
                pasted_parsed.append(data["parsed"])
        else:
            remaining.append(el)
    return pasted_parsed, remaining


def _pasted_item_texts(user_text: str, attached_elements: list[dict[str, Any]] | None) -> list[str]:
    """Raw text of every item pasted into the message or attached from the paste card."""
    raw_texts = [user_text] if is_poe_item_text(user_text) else []
    for el in attached_elements or []:
        data = el.get("data") if isinstance(el, dict) else None
        if isinstance(data, dict) and data.get("source") == "pasted_item":
            raw = str(data.get("raw_text") or "").strip()
            if raw and is_poe_item_text(raw):
                raw_texts.append(raw)
    return [text for raw in raw_texts for text, _ in parse_poe2_items_with_text(raw)]


def _item_rune_summary(item: dict[str, Any]) -> dict[str, Any] | None:
    runes = [str(r) for r in (item.get("runes") or []) if r]
    rune_mods = [str(m) for m in (item.get("rune_mods") or []) if m]
    sockets = int(item.get("sockets") or 0)
    filled = len(runes) if runes else len(rune_mods)
    total = max(sockets, filled)
    if total <= 0:
        return None
    out: dict[str, Any] = {"sockets": total, "empty_sockets": max(0, total - filled)}
    if runes:
        out["runes"] = runes
    if rune_mods:
        out["rune_mods"] = rune_mods
    return out


def _swap_for_prompt(comparison: dict[str, Any]) -> dict[str, Any]:
    """What the model needs of a comparison: the pasted item itself is already in the parser block."""
    candidate = comparison.get("candidate") or {}
    equipped = comparison.get("equipped") or {}
    keep = ("verdict", "summary", "deltas", "resistance_impact", "warnings", "character_unavailable", "character_pending", "item_value", "jewel_sockets", "finished", "fractured")
    out: dict[str, Any] = {
        "item": candidate.get("name") or candidate.get("base_type"),
        "slot": comparison.get("matched_slot_label"),
        "replaces": equipped.get("name") or equipped.get("base_type"),
        **{k: comparison[k] for k in keep if comparison.get(k)},
    }
    cand_runes = _item_rune_summary(candidate)
    if cand_runes:
        out["candidate_runes"] = cand_runes
    eq_runes = _item_rune_summary(equipped)
    if eq_runes:
        out["equipped_runes"] = eq_runes
    return out


def _cards_to_store(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Comparison cards as saved with the answer: none may wait for a translation after a reload."""
    from app.overlay_state import overlay_hub

    stored = []
    for card in cards:
        comparison = card["comparison"]
        if comparison.get("character_pending"):
            latest = overlay_hub.latest_comparison
            if latest and overlay_hub.latest_comparison_raw == card["raw_text"] and not latest.get("character_pending"):
                comparison = latest
            else:
                comparison = {k: v for k, v in comparison.items() if k != "character_pending"}
                comparison["character_unavailable"] = character_unavailable(
                    "translation_failed", message="PoB2's result was not ready when this answer was saved."
                )
        stored.append({"raw_text": card["raw_text"], "comparison": comparison})
    return stored


_CHARACTER_RESULT_NOTE = (
    "`deltas.character` is the final result: the user's own PoB2 equipped the item and recalculated the "
    "whole character (skills, supports, passives, global mods). Quote its before/after numbers as the "
    "answer. Never say a PoB2 result is missing or still has to be confirmed when it is present. "
    "`attributes_short` in it means that worn gear or gems lose their attribute requirement with this item and stop working, which the "
    "numbers do not show: say it first, with how much is missing. "
    "Mods in its `unsupported` list are not in those numbers: say what they do in play and let it count in the verdict. Give a number for "
    "one only when you can calculate it from the build, marked as your estimate. With `dps_after_without_barrage` present, PoB2 counted "
    "Barrage on every shot and ignored its cooldown: sustained DPS lies between the two, so give both numbers.\n"
)


_FINISHED_NOTE = (
    "`finished` is the same item measured by PoB2 with what it still lacks (`missing`): full quality, and runes in every socket it can have. "
    "`empty_sockets` are in the item now; `sockets_it_does_not_have_yet` first need one Artificer's Orb each: never say the item has "
    "them, and name the orbs with the gain. Runes are lost with the item, so weigh the gain against how soon it is replaced. The percentages are against the worn item as it is now. A fresh item has neither, so judge it by "
    "these rows too and never estimate quality or runes yourself. `common runes` are the plain ones, `best runes` can be expensive. "
    "For runes the player names, run `try-item` with `--quality` and each rune's mod as a `--mod`.\n"
)
_PROJECTILE_NOTE = (
    "This item adds projectiles. PoB2's DPS normally leaves them out, also when the mod is not in `unsupported`. Of projectiles fired "
    "together only one of them can hit the same target, unless the skill's own text says otherwise. So on a boss the mod adds about "
    "nothing, and on packs it hits more targets: say that, and never turn it into a DPS number or a percentage of damage.\n"
)
_FRACTURED_NOTE = (
    "`fractured` names the mod of this item that is locked for good and can never be rerolled, removed or changed: no other mod is. That is all it means, it is not Corrupted: quality, sockets, runes and the other mods can be changed as often as on any "
    "item. Do not warn about using currency on it because it is fractured. Only a second Fracturing Orb does not work.\n"
)
_PROJECTILE_MOD_RE = re.compile(r"additional (?:projectile|arrow)", re.IGNORECASE)


def _extra_item_notes(items: list[dict[str, Any]]) -> str:
    """The notes only some compared items need."""
    adds_projectiles = any(
        _PROJECTILE_MOD_RE.search(str(line))
        for item in items
        for line in [
            *((item.get("candidate") or {}).get("mods") or []),
            *(((item.get("deltas") or {}).get("character") or {}).get("unsupported") or []),
            *(line for mod in (item.get("item_value") or {}).get("mods") or [] for line in mod.get("lines") or []),
        ]
    )
    return (
        (_FINISHED_NOTE if any(item.get("finished") for item in items) else "")
        + (_FRACTURED_NOTE if any(item.get("fractured") for item in items) else "")
        + (_PROJECTILE_NOTE if adds_projectiles else "")
    )


def _format_not_calculated_block(item_texts: list[str]) -> str:
    """Names pasted gear without a comparison, so the model does not judge it by its mod lines ("" for gems etc.)."""
    names = [
        str(item.get("name") or item.get("base_type") or "unknown item")
        for text in item_texts
        for item in parse_poe2_items(text)[:1]
        if infer_candidate_slots(item)
    ]
    if not names:
        return ""
    return (
        "### PASTED BUT NOT CALCULATED IN PoB2\n"
        f"PoB2 has no result for: {', '.join(names)}. Run `try-item` for each of them "
        "before you answer. When that fails too, judge them from their mods and the build, and mark it as your estimate."
    )


# More price checks than this do not fit into one answer
_MAX_PRICE_SEARCHES = 3

_ITEM_VALUE_NOTE = (
    "`item_value` is about OTHER builds: `tier` comes from PoB2's mod data (1 is best), while `verdict` and `fits` "
    "are a rule of thumb, not a price. Use it when the user asks whether to keep or sell the item. "
)


def _format_item_value_block(comparisons: list[dict[str, Any]]) -> str:
    """Pasted items in a chat without a build: nothing to swap, only their worth to other builds."""
    items = [
        {
            "item": (c.get("candidate") or {}).get("name") or (c.get("candidate") or {}).get("base_type"),
            "item_value": c["item_value"],
        }
        for c in comparisons
    ]
    return (
        "### PASTED ITEM FOR OTHER BUILDS (tiers read from PoB2 just now)\n"
        "No build is loaded, so nothing was compared with a character. " + _ITEM_VALUE_NOTE
        + "The user sees this on a card above your answer.\n```json\n"
        + json.dumps(items, indent=2, ensure_ascii=False)
        + "\n```"
    )


def _format_price_block(item_texts: list[str]) -> str:
    """The price search for each pasted item, ready to run ("" for a gem, currency...)."""
    from app.pob_engine import pob_engine

    lines = []
    for text in item_texts[:_MAX_PRICE_SEARCHES]:
        english = _parse_items_for_chat(text)[0].get("english_text") or text
        parsed = parse_poe2_items(english)[0]
        item = pob_engine.item_mods(english)
        spec = price_spec(item, parsed) if item else None
        if arguments := price_arguments(spec) if spec else "":
            lines.append(f"- {parsed.get('name') or parsed.get('base_type')}: `trade-price {arguments}`")
    if not lines:
        return ""
    return (
        "### PRICE SEARCH FOR THE PASTED ITEM\n"
        "Only when the user asks what the item is worth, now or later in this chat: run `trade-price` with exactly these "
        "arguments. They ask for items at least as good, with every mod that matters. Do not drop or change any of them.\n"
        + "\n".join(lines)
    )


_JEWEL_NOTE = (
    "A jewel has `jewel_sockets`: PoB2's result for each socket of the passive tree it can go into. `points` is what the "
    "socket costs in passive points (0: already allocated, `replaces` names the jewel that comes out) and `path` the "
    "passives to take before the socket. `path_dps_pct` / `path_ehp_pct` is what that path gives without the jewel. "
    "`elsewhere` is the best single other passive for the same points: say which of the two is the better use of them. "
    "Without `elsewhere` for a socket that costs points, say that the alternative was not calculated. Sockets with the "
    "same numbers are equally good: do not list them one by one. `already_socketed` means the pasted jewel is the one the "
    "character wears there: say so, the 0% is no judgement of it. `slot` is an internal id: never show it or its number. "
    "Only DPS, EHP, Life, Energy Shield, Runic Ward and resistances are compared: a mod for anything else (Mana "
    "Regeneration, Movement Speed...) still works, so say its effect is not in these numbers, never that it has none. The app cannot socket a jewel into the build: the user "
    "does it in game or in PoB2, then imports the build again or presses Refresh PoB2. Never offer to do it. "
)


def _format_swap_block(results: list[dict[str, Any]]) -> str:
    return (
        "### PASTED ITEM SWAPPED INTO THE BUILD (deterministic, calculated just now)\n"
        "Each entry puts the pasted item in `slot` in place of `replaces`. "
        + _CHARACTER_RESULT_NOTE
        + _extra_item_notes(results)
        + "`deltas.dps` is only the two weapons' tooltip DPS. Where `character_unavailable` is present, "
        "PoB2's result is missing for the reason it gives: say that reason in one sentence, then still give your verdict from the "
        "other `deltas`, the mods and the build, marked as your estimate. With "
        "`character_pending` the item is still being translated: say the card updates itself when PoB2 is done. "
        + (_JEWEL_NOTE if any(r.get("jewel_sockets") for r in results) else "")
        + _ITEM_VALUE_NOTE
        + "The user sees these numbers on a card above your answer"
        + ("" if all(r.get("jewel_sockets") for r in results) else ", with an Equipped button") + ", so give the verdict "
        "and the reasons instead of repeating every number.\n"
        "```json\n"
        + json.dumps(results, indent=2, ensure_ascii=False)
        + "\n```"
    )


def _format_endgame_block(comparisons: list[dict[str, Any]]) -> str:
    """Prompt block for waystones, tablets, trial keys, relics and boss keys (see endgame_check)."""
    items = [
        {"item": (c.get("candidate") or {}).get("name"), "base_type": (c.get("candidate") or {}).get("base_type"), **c["endgame"]}
        for c in comparisons
    ]
    return (
        "### ENDGAME ITEM CHECKED FOR THE BUILD (deterministic, calculated just now)\n"
        "`mods` holds every modifier with its danger `level` for this character and the numbers behind it in `vars`; `issues` are "
        "weak points of the build itself for this content. Trust these numbers. `combined` (when present) is what the damage mods do "
        "together: per damage type the largest hit the character survives without them (`before`) and with them (`after`); `type` loses the most, `pct`%. Estimated from "
        "PoB2; critical hits, monster speed and ailments are not in it. Judge the waystone by it, not only mod by mod. `res_counts` means the resistance works as `to`% and "
        "about `pct`% more of that damage gets through. `unknown` lines were not recognised: explain them yourself from the wiki "
        "and say that you did. With `has_build` false the levels assume capped resistances. "
        "For kind `wombgift` run `endgame-tree --tree genesis` with the branch in `note`, for kind `emotion` run `instil` with it as `--have` "
        "or, when that finds nothing, without. "
        "The user sees this on a card above your answer, so say whether to run it and why, and what to change, instead of repeating the list. You have no tool that measures this item with other mods: never offer that, the user can copy the changed item and paste it again.\n"
        "```json\n"
        + json.dumps(items, indent=2, ensure_ascii=False)
        + "\n```"
    )


def _format_comparison_cards(cards: list[dict[str, Any]]) -> str:
    """The prompt block for pasted items. The cards say whether there was a build: a client can leave out its own."""
    endgame = [card["comparison"] for card in cards if card["comparison"].get("endgame")]
    if endgame:
        gear = [card for card in cards if not card["comparison"].get("endgame")]
        return "\n\n".join([_format_endgame_block(endgame), *([_format_comparison_cards(gear)] if gear else [])])
    if all((card["comparison"].get("character_unavailable") or {}).get("code") == "no_build" for card in cards):
        return _format_item_value_block([card["comparison"] for card in cards])
    return _format_swap_block(
        [
            _swap_for_prompt(comparison)
            for card in cards
            for comparison in [card["comparison"], *card.get("other_slots", [])]
        ]
    )


def _format_overlay_compare_block(compares: list[dict[str, Any]]) -> str:
    """Prompt block for items the user Ctrl+C'd in game and compared against their equipped gear."""
    endgame = [el["data"] for el in compares if (el.get("data") or {}).get("endgame")]
    if endgame:
        gear = [el for el in compares if not (el.get("data") or {}).get("endgame")]
        return "\n\n".join([_format_endgame_block(endgame), *([_format_overlay_compare_block(gear)] if gear else [])])
    payload = []
    for el in compares:
        data = dict(el.get("data") or {})
        data.pop("source", None)
        payload.append(data)
    if all((data.get("deltas") or {}).get("character") for data in payload):
        return (
            "### IN-GAME ITEM SWAP COMPARISON (deterministic)\n"
            "The user copied `candidate` in game and wants to know whether to swap it in for `equipped`. "
            + _CHARACTER_RESULT_NOTE
            + _extra_item_notes(payload)
            + "`deltas.dps` (if present) is only the two weapons' tooltip DPS.\n"
            "```json\n"
            + json.dumps(payload, indent=2, ensure_ascii=False)
            + "\n```"
        )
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


# "I equipped it" as a statement. A bare mention of the word is not enough: "what do I have
# equipped?", "should I have equipped it", "I haven't equipped it" and "taktım mı?" must not match.
_EQUIP_STATEMENT_RE = re.compile(
    r"\bi(?:['’]ve|\s+have)?\s+(?:just\s+|already\s+|now\s+)?equipp?ed\b"
    r"|\bi(?:['’]ve|\s+have)?\s+(?:just\s+|already\s+)?put\s+(?:it|that|this)\s+on\b"
    r"|\bi(?:['’]ve|\s+have)?\s+(?:just\s+|already\s+)?swapped\s+(?:it\s+in|to\s+it)\b"
    r"|\bi(?:['’]m|\s+am)\s+(?:now\s+)?wearing\s+it\b"
    r"|\b(?:takt[ıi]m|takm[ıi][sş][ıi]m|giydim|ku[sş]and[ıi]m|de[gğ]i[sş]tirdim)\b",
    re.IGNORECASE,
)
# The whole clause is the statement: "equipped", "equipped it", "put it on". Vaguer wording
# ("done, it's on") only counts while the overlay shows a comparison (see _equip_tool_wanted).
_EQUIP_BARE_RE = re.compile(
    r"(?:and\s+|just\s+|now\s+|already\s+)?"
    r"(?:equipp?ed(?:\s+(?:it|now|already))*|it(?:['’]s|\s+is)\s+equipped(?:\s+now)?|put\s+it\s+on)",
    re.IGNORECASE,
)
_EQUIP_NOT_A_STATEMENT_BEFORE_RE = re.compile(
    r"\b(?:what|which|should|shall|can|could|would|do|did|have|if|whether|how|why|when|not|never|"
    r"ne|neyi|hangi\w*)\b|n['’]t\b",
    re.IGNORECASE,
)
_TURKISH_QUESTION_PARTICLE_RE = re.compile(r"\s*m[ıiuü](?:y[ıiuü]m|y[ıiuü]z|s[ıiuü]n)?\b", re.IGNORECASE)


def _is_equip_statement(text: str) -> bool:
    """Whether the message states that the user has equipped something (English or Turkish)."""
    for clause in _CLAUSE_RE.findall((text or "").replace("İ", "i")):
        body = clause.rstrip(",;.!? \t")
        is_question = clause.rstrip().endswith("?")
        if not is_question and _EQUIP_BARE_RE.fullmatch(body.strip()):
            return True
        for match in _EQUIP_STATEMENT_RE.finditer(body):
            if _EQUIP_NOT_A_STATEMENT_BEFORE_RE.search(body[: match.start()]):
                continue
            rest = body[match.end() :]
            if _TURKISH_QUESTION_PARTICLE_RE.match(rest):
                continue
            # "I equipped it?" asks; "taktım dps ne kadar arttı?" states it and then asks something else.
            if is_question and len(rest.split()) <= 3:
                continue
            return True
    return False


def _equip_tool_wanted(session_id: str | None, latest_user_text: str) -> bool:
    """Offer the `equip-compared` tool when the user says they equipped something, or while the
    overlay shows a comparison for this session (so "done, it's on" in any wording still works)."""
    if not session_id:
        return False
    if _is_equip_statement(latest_user_text):
        return True
    try:
        from app.overlay_state import overlay_hub

        return bool(overlay_hub.latest_comparison) and overlay_hub.latest_comparison_meta.get("session_id") == session_id
    except Exception:  # noqa: BLE001 - the tool is optional
        return False


def _format_screenshot_block(paths: list[str]) -> str:
    return (
        "### ATTACHED SCREENSHOT(S)\n"
        "The user attached the following PoE 2 screenshot image file(s). "
        "Inspect/read them with your image/file reading tool before answering, "
        "since they contain important visual context (e.g. passive tree, item tooltip, "
        "skill gems, or character stats):\n"
        + "\n".join(f"- {p}" for p in paths)
    )


def _format_ollama_screenshot_block(count: int, vision_enabled: bool) -> str:
    """The HTTP provider gets screenshots inside the message, or not at all."""
    if vision_enabled:
        return (
            "### ATTACHED SCREENSHOT(S)\n"
            f"The user attached {count} PoE 2 screenshot(s), included as images in this message. "
            "Look at them before answering. If you cannot see them, say so and do not guess what they show."
        )
    return (
        "### ATTACHED SCREENSHOT(S)\n"
        f"The user attached {count} screenshot(s), but you cannot see images. Never guess what they show. "
        "Use only what other blocks here say was read from them. If that is not enough, tell the user that "
        "images are turned off for this model in Settings, and ask them to paste the item with Ctrl+C or describe it."
    )


def _format_ollama_respec_tool_block(build_id: str) -> str:
    """Passive respec instructions for the HTTP provider (calls poe2_passive_respec, no shell)."""
    return (
        "### PASSIVE RESPEC TOOL (measured by the user's Path of Building 2)\n"
        "Use `poe2_passive_respec` when the user asks where their next passive points should go for damage or survival, "
        "which passives are wasted or can be refunded, or how to respec. Not for questions about one named passive or a path to it, "
        "and do not mention it otherwise.\n"
        f"- Call `poe2_passive_respec` with `build_id: \"{build_id}\"`, `goal` (`no_loss`, `dps`, or `ehp`), "
        "`mode` (`next` to spend new points or `respec` to refund and spend again), and `points` (1-"
        f"{MAX_POINTS}, default 5).\n"
        "- Report only passives and numbers from the result: `remove`, `add` (in that order), DPS and EHP before and after, "
        "and what gets lower in `changes`. Relay `no_effect`, `not_calculated`, and `kept_condition_off` faithfully. "
        "If `ok` is false, relay `message` in the user's language and do not invent numbers.\n"
        f"- {_NO_WORKING_NOTES}"
    )


def _format_respec_tool_block(session_id: str, api_base_url: str | None) -> str:
    """Prompt block for the passive respec tool, given with every loaded PoB2 build. The model decides, in any language."""
    command = f"{_python_for_shell()} scripts/poe2_tool.py passive-respec --session {session_id}"
    if api_base_url:
        command += f" --api {api_base_url}"
    return (
        "### PASSIVE RESPEC TOOL (measured by the user's Path of Building 2)\n"
        "Use it when the user asks where their next passive points should go for damage or survival, which passives are "
        "wasted or can be refunded, or how to respec. Not for questions about one named passive or a path to it, and "
        "do not mention it otherwise. Run once per goal (it can take around 20 seconds):\n"
        f"`{command} --goal <no_loss|dps|ehp> --mode <next|respec> --points <1-{MAX_POINTS}>`\n"
        "- `next` spends N new points; `respec` refunds up to N passives and spends those points again. `no_loss`: "
        "neither DPS nor EHP may fall. Take N from the user's message, else 5. Add `--weapon-set 1` (2, 3) only for "
        "weapon set points.\n"
        "- Report only passives and numbers from the result: `remove`, `add` (in that order), DPS and EHP before and "
        "after, and what gets lower in `changes`. Say \"no DPS/EHP loss\", never that a passive is free or useless, and "
        "that this is the best result found, not a guaranteed optimum. Pass on `no_effect` (PoB2 sees no change, often "
        "because a condition is off in its Config) and `not_calculated`. `kept_condition_off` lists passives the tool did not "
        "refund because PoB2 shows less than they give in play: tell the user to keep them, unless the build never meets "
        "the condition in `stats`. With `rage_below_maximum` the reason is the Rage number in PoB2's Config (`now` of `maximum`): the "
        "passive gives its bonus once the character reaches more Rage than that. Never advise refunding a passive only because PoB2 shows no change.\n"
        "- The app marks the last result on its passive tree by itself and lists it there. Do not draw "
        "the tree or list node ids.\n"
        "- `ok: false`: relay `message` in the user's language and do not invent numbers.\n"
        f"- {_NO_WORKING_NOTES}"
    )


def _format_equip_tool_block(session_id: str, api_base_url: str | None) -> str:
    """Prompt block for the one tool that changes the session build (see /api/overlay/equip-last-compared)."""
    command = f"{_python_for_shell()} scripts/poe2_tool.py equip-compared --session {session_id}"
    if api_base_url:
        command += f" --api {api_base_url}"
    return (
        "### \"I EQUIPPED IT\" TOOL (updates the session build)\n"
        "The user compares items on the in-game overlay or by pasting them into this chat. When, and ONLY when, the user's latest message "
        "plainly states that they have already equipped that compared item in game (for example \"I equipped "
        "it\", \"equipped\", \"taktım\", \"giydim\", \"kuşandım\"), run exactly:\n"
        f"`{command}`\n"
        "- If the message already names the slot (\"in the left ring slot\", \"sağ yüzüğe taktım\"), add "
        "`--slot left` or `--slot right` to that command right away.\n"
        "- It equips the item of the LAST comparison into this session's build, so the user does not "
        "have to re-import from PoB2. It never touches the PoB2 save file.\n"
        "- This block is attached automatically whenever there is a recent comparison, so its being "
        "here says nothing about the user's message. The tool is ONLY for that explicit statement. If the "
        "latest message is anything else (a question such as \"what do I have equipped?\", a request for "
        "advice, a negation such as \"takmadım\"), answer the message normally and do not mention this tool, "
        "this block, or the fact that you did not run it.\n"
        "- NEVER run it because you recommended the item, because the user asks whether to equip it, says "
        "they will or might equip it, or talks about another item. If the message is about equipping but you "
        "are not sure the item is already equipped, ask instead of running it. Run it at most once per message.\n"
        "- `ok: true`: tell the user what was equipped in which slot and what it replaced (`item`, "
        "`slot_label`, `replaced`), and that the build in this session is updated as a local change (Refresh "
        "PoB2 or Undo equipped above the chat input discards it).\n"
        "- `ok: false`: nothing was changed. Relay `message` in the user's language and do not retry, except "
        "for `error: slot_required`: ask the user which slot (e.g. left or right ring) and, once they answer, "
        "run it again with `--slot left` or `--slot right`.\n"
        f"- {_NO_WORKING_NOTES}"
    )


def _session_build_marker(session_id: str | None) -> tuple[Any, int] | None:
    if not session_id:
        return None
    session = session_store.get_session(session_id, include_messages=False, include_build=True)
    build = (session or {}).get("loaded_build") or {}
    return (build.get("pob_xml_path"), len(build.get("local_changes") or []))


async def stream_poe2_chat(
    history: list[dict[str, str]],
    mode: str = "auto",
    sources_mode: str = "wiki_only",
    session_id: str | None = None,
    attached_elements: list[dict[str, Any]] | None = None,
    loaded_build: dict[str, Any] | None = None,
    images: list[str] | None = None,
    api_base_url: str | None = None,
    compare_items: Callable[[list[str]], Awaitable[list[dict[str, Any]]]] | None = None,
    game_state: dict[str, Any] | None = None,
    squire_gear: dict[str, Any] | None = None,
    squire_skills: list[dict[str, Any]] | None = None,
    guide_block: str = "",
) -> AsyncGenerator[dict[str, Any], None]:
    """Answer one chat turn, saving the reply with the thinking steps shown above it."""
    # Filled as the events pass, so the reply saved at the end carries every step shown so far
    statuses: list[str] = []
    # aclosing: an aborted turn closes the inner one at once, so its cleanup (temp images) runs
    async with contextlib.aclosing(
        _answer_chat_turn(
            history, mode, sources_mode, session_id, attached_elements, loaded_build,
            images, api_base_url, compare_items, game_state,
            squire_gear=squire_gear, squire_skills=squire_skills, guide_block=guide_block, statuses=statuses,
        )
    ) as events:
        async for event in events:
            # The UI shows a label repeated back to back once: save it the same way
            if event.get("type") == "status" and (not statuses or statuses[-1] != event["label"]):
                statuses.append(event["label"])
            yield event


async def _answer_chat_turn(
    history: list[dict[str, str]],
    mode: str = "auto",
    sources_mode: str = "wiki_only",
    session_id: str | None = None,
    attached_elements: list[dict[str, Any]] | None = None,
    loaded_build: dict[str, Any] | None = None,
    images: list[str] | None = None,
    api_base_url: str | None = None,
    compare_items: Callable[[list[str]], Awaitable[list[dict[str, Any]]]] | None = None,
    game_state: dict[str, Any] | None = None,
    *,
    squire_gear: dict[str, Any] | None = None,
    squire_skills: list[dict[str, Any]] | None = None,
    guide_block: str = "",
    statuses: list[str],
) -> AsyncGenerator[dict[str, Any], None]:
    """Run the configured local CLI (`agy`, `codex`, `claude`, `opencode`, `cursor`, `copilot`, `qwen`, `amp`, or `goose`) with deterministic PoE 2 context & Build Memory."""
    settings = get_settings()
    provider = settings.cli_provider

    if not history:
        yield {"type": "error", "message": "Message history cannot be empty."}
        return

    latest_user_text = history[-1].get("content", "")
    if not str(latest_user_text or "").strip() and not images and not attached_elements:
        yield {"type": "error", "message": "The message is empty."}
        return
    # An unknown session would be answered but never saved: refuse before any CLI starts.
    active_session = (
        session_store.get_session(session_id, include_messages=False)
        if session_id
        else None
    )
    if session_id and not active_session:
        yield {"type": "error", "message": "Session not found. Start a new chat and try again."}
        return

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
    if first.get("asked", first["provider"]) != provider:
        route_reason = f"{route_reason} · fallback"
    yield {"type": "meta", "model": display_model, "route_reason": route_reason}
    for note in attempt_notes:
        yield {"type": "status", "tool": first["provider"], "label": note}

    # Existing session memory & provider-scoped CLI conversation state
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

    # First, because it can translate the item for the parser block below.
    # ``compare_items`` is the server's own comparison: the chat and the overlay card show the same numbers
    comparison_cards: list[dict[str, Any]] = []
    item_texts = _pasted_item_texts(latest_user_text, attached_elements) if compare_items else []
    if item_texts:
        yield {"type": "status", "tool": "pob2", "label": (
            "Equipping the item in your PoB2 build..." if loaded_build else "Reading the item's mod tiers..."
        )}
        comparison_cards = await compare_items(item_texts)
        if comparison_cards:
            yield {
                "type": "comparisons",
                "comparisons": [{k: c[k] for k in ("raw_text", "comparison")} for c in comparison_cards],
            }
            precomputed_blocks.append(_format_comparison_cards(comparison_cards))

        compared = {card["raw_text"] for card in comparison_cards}
        not_calculated = _format_not_calculated_block([text for text in item_texts if text not in compared])
        if not_calculated and loaded_build:
            precomputed_blocks.append(not_calculated)

    price_block = ""
    if item_texts and price_check_enabled():
        try:
            price_block = await asyncio.to_thread(_format_price_block, item_texts)
        except Exception:  # noqa: BLE001 - the answer works without it
            logger.warning("Could not prepare a price search for the pasted item", exc_info=True)

    parsed_items: list[dict[str, Any]] = []
    if is_poe_item_text(latest_user_text):
        parsed_items.extend(_parse_items_for_chat(latest_user_text))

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
            "### Deterministic PoE 2 Item Parser Output\n"
            + (_ENGLISH_ITEM_TEXT_NOTE if any(i.get("english_text") for i in parsed_items) else "")
            + "```json\n"
            + json.dumps(parsed_items, indent=2, ensure_ascii=False)
            + "\n```"
        )

    if game_state and game_state.get("zone"):
        where = {k: game_state[k] for k in ("zone", "area_level", "character_level") if game_state.get(k)}
        precomputed_blocks.append(
            "### WHERE THE PLAYER IS NOW (read from the game's Client.txt)\n"
            + json.dumps(where, ensure_ascii=False)
            + "\nUse it only when it matters to the question (levelling, zone, resistances for the area). The zone name "
            "is in the game client's language. The character in game can be another one than the loaded build."
        )

    plan_block = _passive_plan_block(latest_user_text, char_mem, loaded_build)
    if plan_block:
        tree = get_passive_tree()
        precomputed_blocks.append(plan_block)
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
            "Answer what the user asks about them. Only if they ask nothing specific, explain why each selected "
            "item/skill/node is in this build, its synergies with the build's skills/passives, and the budget or "
            "endgame alternatives.\n"
            "```json\n"
            + json.dumps(other_attached_elements, indent=2, ensure_ascii=False)[:4500]
            + "\n```"
        )

    # The one tool that changes the session build: only offered for an explicit "I equipped it"
    # (or while the overlay shows a comparison for this session).
    equip_tool_offered = bool(active_session) and _equip_tool_wanted(session_id, latest_user_text)
    build_marker_before = None
    if equip_tool_offered and session_id:
        build_marker_before = _session_build_marker(session_id)

    respec_tool_offered = bool(active_session and session_id and (loaded_build or {}).get("pob_xml_path"))
    if respec_tool_offered:
        take_chat_result(session_id)  # left over from an answer that was stopped

    upload_dir: Path | None = None
    saved_image_paths: list[str] = []
    if images:
        upload_dir, saved_image_paths = _save_attached_images(images)
        if saved_image_paths:
            yield {
                "type": "status",
                "tool": "screenshots",
                "label": f"Inspecting {len(saved_image_paths)} screenshot(s) and PoE 2 build data...",
            }
            if items := await _screenshot_items(saved_image_paths):
                precomputed_blocks.append(items)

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
            # Only what the user states as their own is remembered: a pasted item, a passive or a
            # class that is merely asked about is not theirs (an imported build fills memory itself).
            build_ctx = loaded_build or {}
            mem_ctx = char_mem or {}
            stated_cls, stated_asc, stated_nodes = _stated_class_and_nodes(
                latest_user_text,
                fallback_class=(
                    build_ctx.get("class_name")
                    or build_ctx.get("ascendancy")
                    or mem_ctx.get("class_name")
                    or mem_ctx.get("ascendancy")
                    or ""
                ),
                fallback_ascendancy=build_ctx.get("ascendancy") or mem_ctx.get("ascendancy") or "",
            )
            owned_items = (
                parsed_items
                if parsed_items and not overlay_compares and _user_states_item_ownership(latest_user_text)
                else []
            )
            updated_session = session_store.merge_auto_memory(
                session_id,
                class_name=stated_cls,
                ascendancy=stated_asc,
                passive_nodes=stated_nodes,
                parsed_items=owned_items,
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
            "label": "Analyzing build data and live PoE 2 sources...",
        }

        if loaded_build:
            await build_mechanics.prepare(_fill_from_snapshot(_flatten_loaded_build(loaded_build)))
        current_ctx_hash = _compute_context_hash(
            char_mem,
            loaded_build,
            sources_mode,
            squire_gear=squire_gear,
            squire_skills=squire_skills,
            guide_block=guide_block,
        )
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
        conversation_compacted = False

        def _blocks_for(for_provider: str) -> list[str]:
            """The shared data plus the instructions that depend on what this provider can run and see."""
            http = for_provider == "ollama"  # no shell for scripts/poe2_tool.py, no file reading tool
            blocks = list(precomputed_blocks)
            if price_block and not http:  # arguments for a shell command
                blocks.append(price_block)
            if equip_tool_offered and session_id and not http:
                blocks.append(_format_equip_tool_block(session_id, api_base_url))
            if respec_tool_offered:
                if http:
                    build_id = Path(str((loaded_build or {}).get("pob_xml_path") or "")).stem
                    blocks.append(_format_ollama_respec_tool_block(build_id))
                else:
                    blocks.append(_format_respec_tool_block(session_id, api_base_url))
            if saved_image_paths:
                blocks.append(
                    _format_ollama_screenshot_block(len(saved_image_paths), settings.ollama_vision_enabled)
                    if http
                    else _format_screenshot_block(saved_image_paths)
                )
            return blocks

        def _fresh_prompt(for_provider: str) -> str:
            return _build_fresh_prompt(
                history,
                sources_mode=sources_mode,
                character_memory=char_mem,
                loaded_build=loaded_build,
                precomputed_blocks=_blocks_for(for_provider),
                provider=for_provider,
                squire_gear=squire_gear,
                squire_skills=squire_skills,
                guide_block=guide_block,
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
                old_ctx, _, old_instructions = existing_ctx_hash.partition(".")
                prompt = _build_resumed_prompt(
                    latest_user_text,
                    context_changed=(old_ctx != current_ctx_hash),
                    sources_mode=sources_mode,
                    new_instructions=(
                        "" if old_instructions == _instructions_hash() else _build_system_prompt(sources_mode, att_provider)
                    ),
                    character_memory=char_mem,
                    loaded_build=loaded_build,
                    precomputed_blocks=_blocks_for(att_provider),
                    squire_gear=squire_gear,
                    squire_skills=squire_skills,
                    guide_block=guide_block,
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
                and not state.get("sign_in")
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
                # The HTTP provider runs its tools in this process, so its plan comes with the answer
                for tc in state.get("tool_calls") or []:
                    if session_id and tc.get("passive_plan"):
                        remember_for_chat(session_id, tc["passive_plan"])
                # Local / OpenAI-compatible models that answer without a successful tool lookup
                # can invent item, gem, or passive names and stats — flag it plainly.
                if att_provider == "ollama" and not any(
                    tc.get("ok") for tc in (state.get("tool_calls") or [])
                ):
                    note = _no_lookup_note(ui_language())
                    collected_tokens.append(note)
                    yield {"type": "token", "text": note}
                # A trade link the model retyped instead of copying: say so under the answer (as a
                # token, so the saved message and the streamed one stay identical).
                bad_trade_urls = _malformed_trade_urls("".join(collected_tokens))
                if bad_trade_urls:
                    note = _malformed_trade_link_note(len(bad_trade_urls), ui_language())
                    collected_tokens.append(note)
                    yield {"type": "token", "text": note}
                used_provider = att_provider
                captured_conv_id = state.get("conv_id") or ""
                conversation_compacted = bool(state.get("compacted"))
                sources.extend(_extract_urls_from_text(state.get("response") or ""))
                u = state.get("usage") or {}
                usage_out["input_tokens"] = u.get("input_tokens", 0) or 0
                usage_out["output_tokens"] = u.get("output_tokens", 0) or 0
                usage_out["cache_read_input_tokens"] = u.get("cache_read_tokens", 0) or 0
                last_input_tokens = u.get("last_input_tokens", 0) or 0
                if (
                    att_provider == "ollama"
                    and settings.ollama_num_ctx > 0
                    and last_input_tokens >= int(settings.ollama_num_ctx * CONTEXT_WARNING_RATIO)
                ):
                    ctx_note = _context_near_max_note(last_input_tokens, settings.ollama_num_ctx, ui_language())
                    collected_tokens.append(ctx_note)
                    yield {"type": "token", "text": ctx_note}
                break

            error_message = state.get("error") or "Assistant CLI error."
            if session_id and active_session:
                session_store.clear_agy_state(session_id)
            quota = _is_quota_error(error_message)
            if quota:
                _mark_quota_cooldown(att_provider, att_model, error_message)
            is_last = idx == len(attempts) - 1
            if state.get("streamed") or is_last:
                yield {
                    "type": "error",
                    "message": error_message,
                    **({"sign_in": True} if state.get("sign_in") else {}),
                }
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
            # The CLI summarized the conversation, build included: no hash makes the next turn resend it
            "" if conversation_compacted else f"{current_ctx_hash}.{_instructions_hash()}",
        )

    sources = _dedupe_sources(sources)
    final_answer = "".join(collected_tokens).strip()
    passive_plan = take_chat_result(session_id) if respec_tool_offered else None
    if passive_plan and not (passive_plan["remove"] or passive_plan["add"]):
        passive_plan = None
    if session_id and active_session and final_answer:
        session_store.append_message(
            session_id,
            "assistant",
            final_answer,
            sources=sources,
            comparisons=_cards_to_store(comparison_cards),
            statuses=statuses,
            passive_plan=passive_plan,
        )
    if passive_plan:
        yield {"type": "passive_plan", "plan": passive_plan}

    # The agent equipped the compared item during this turn: hand the updated build to the UI
    if equip_tool_offered and session_id and _session_build_marker(session_id) != build_marker_before:
        updated = session_store.get_session(session_id, include_messages=False, include_build=True)
        if updated and updated.get("loaded_build"):
            yield {
                "type": "build_updated",
                "session_id": session_id,
                "loaded_build": updated["loaded_build"],
                "character_memory": updated["character_memory"],
            }

    if sources:
        yield {"type": "citations", "sources": sources}
    yield {"type": "done", "usage": usage_out}
