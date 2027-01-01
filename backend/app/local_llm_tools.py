"""The PoE 2 tools an HTTP LLM provider (Ollama / OpenAI-compatible) can call.

Direct HTTP models have no shell, so they cannot run ``scripts/poe2_tool.py`` like the CLI
providers do. Every tool here wraps an existing function on ``main`` and runs in-process.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, get_args

from app.build_check import build_check
from app.item_trial import try_item
from app.passive_respec import GOALS, MAX_POINTS, MODES, passive_respec
from app.passive_tree import get_passive_tree
from app.pob_details import build_section, stored_build_xml
from app.pob_engine import pob_engine
from app.pob_gems import search_gems
from app.pob_parser import find_local_pob2_builds, parse_pob_xml
from app.app_settings import UiLanguage, ui_language
from app.current_guides import current_guides
from app.endgame_trees import BRANCHES, plan_for_player
from app.instil_advice import instil_advice
from app.rune_advice import rune_advice, try_runes
from app.skill_trial import spirit_skills, try_skill
from app.support_advice import MAX_TIER, support_advice
from app.tools import trade_price
from app.tool_guides import how_to_answer
from app.tools.trade import build_trade_search_link
from app.tools.wiki import (
    get_poe2_wiki_page,
    get_poe2_wiki_pages,
    query_poe2_items,
    query_poe2_skills,
    search_poe2_wiki,
)
from app.weighted_trade import build_trade_link, slot_mods
from app.waystone_search import waystone_search_for

logger = logging.getLogger(__name__)

MAX_TOOL_RESULT_CHARS = 8000
_PRICE_TOOL = "poe2_trade_price"

Args = dict[str, Any]
Handler = Callable[[Args], Awaitable[Any]]
_definitions: dict[str, dict[str, Any]] = {}
_handlers: dict[str, Handler] = {}

_TEXT: dict[str, Any] = {"type": "string"}
_NUMBER: dict[str, Any] = {"type": "number"}
_TEXT_LIST: dict[str, Any] = {"type": "array", "items": {"type": "string"}}
_BUILD_ID = {**_TEXT, "description": "PoB2 build id from the loaded build context."}
_CLASS = {**_TEXT, "description": "The build's class, for class-specific passives."}
_ASCENDANCY = {**_TEXT, "description": "The build's ascendancy."}


def _whole(maximum: int) -> dict[str, Any]:
    return {"type": "integer", "minimum": 1, "maximum": maximum}


def _tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: tuple[str, ...] = (),
) -> Callable[[Handler], Handler]:
    """Register the function below as an OpenAI function-calling tool."""

    def register(handler: Handler) -> Handler:
        parameters: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            parameters["required"] = list(required)
        _definitions[name] = {
            "type": "function",
            "function": {"name": name, "description": description, "parameters": parameters},
        }
        _handlers[name] = handler
        return handler

    return register


def _limit(args: Args, default: int, maximum: int, key: str = "limit") -> int:
    try:
        value = int(args.get(key) or default)
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, maximum))


def _texts(args: Args, key: str) -> list[str]:
    raw = args.get(key) or []
    if isinstance(raw, str):
        raw = [part.strip() for part in raw.split(",") if part.strip()]
    return [str(value) for value in raw if str(value).strip()]


def is_successful_tool_result(result: Any) -> bool:
    """True when a tool call ran and did not report an error or ok=False."""
    if not isinstance(result, dict):
        return bool(result)
    if result.get("ok") is False:
        return False
    if result.get("error"):
        return False
    return True


@_tool(
    "poe2_tree_search",
    "Search the PoE 2 passive skill tree by node name or stat text.",
    {
        "query": _TEXT,
        "node_type": {**_TEXT, "enum": ["all", "keystone", "notable", "ascendancy", "small"]},
        "class_origin": _TEXT,
        "ascendancy": _ASCENDANCY,
        "limit": _whole(20),
    },
)
async def _tree_search(args: Args) -> Any:
    return get_passive_tree().search_nodes(
        query=args.get("query"),
        node_type=args.get("node_type") or "all",
        class_origin=args.get("class_origin"),
        ascendancy=args.get("ascendancy") or None,
        limit=_limit(args, 10, 20),
    )


@_tool(
    "poe2_tree_path",
    "Exact BFS shortest passive route from allocated node IDs or a class start.",
    {
        "targets": _TEXT_LIST,
        "allocated": _TEXT_LIST,
        "start": _TEXT,
        "class_name": _CLASS,
        "ascendancy": _ASCENDANCY,
    },
    required=("targets",),
)
async def _tree_path(args: Args) -> Any:
    tree = get_passive_tree()
    targets, allocated = _texts(args, "targets"), _texts(args, "allocated")
    if allocated:
        return tree.plan_from_allocated(
            allocated,
            targets,
            class_name=args.get("class_name") or None,
            ascendancy=args.get("ascendancy") or None,
        )
    if args.get("start"):
        return tree.plan_path(start=str(args["start"]), targets=targets)
    return {"error": "Provide allocated node IDs or start class."}


@_tool(
    "poe2_tree_nearby",
    "Find unallocated keystones/notables within N passive points.",
    {
        "allocated": _TEXT_LIST,
        "max_distance": _whole(20),
        "stat_filter": _TEXT,
        "limit": _whole(20),
        "class_name": _CLASS,
        "ascendancy": _ASCENDANCY,
    },
    required=("allocated",),
)
async def _tree_nearby(args: Args) -> Any:
    return get_passive_tree().find_nearby_unallocated(
        _texts(args, "allocated"),
        max_distance=_limit(args, 8, 20, "max_distance"),
        stat_filter=args.get("stat_filter"),
        limit=_limit(args, 12, 20),
        class_name=args.get("class_name") or None,
        ascendancy=args.get("ascendancy") or None,
    )


@_tool(
    "poe2_wiki_search",
    "Search poe2wiki.net MediaWiki API for PoE 2 items, skills, mechanics, or patch info.",
    {"query": _TEXT, "limit": _whole(8)},
    required=("query",),
)
async def _wiki_search(args: Args) -> Any:
    return await search_poe2_wiki(str(args.get("query") or ""), limit=_limit(args, 5, 8))


@_tool(
    "poe2_wiki_page",
    "Read one or more poe2wiki.net pages by exact English title.",
    {
        "title": _TEXT,
        "titles": {**_TEXT_LIST, "description": "Optional list of up to 6 exact page titles."},
    },
)
async def _wiki_page(args: Args) -> Any:
    titles = _texts(args, "titles")
    if titles:
        return await get_poe2_wiki_pages(titles[:6])
    title = str(args.get("title") or "").strip()
    if not title:
        return {"error": "Provide title or titles."}
    return await get_poe2_wiki_page(title)


@_tool(
    "poe2_query_items",
    "Query poe2wiki.net Cargo structured item DB.",
    {
        "name": _TEXT,
        "item_class": _TEXT,
        "rarity": _TEXT,
        "stat": _TEXT,
        "limit": _whole(12),
    },
)
async def _query_items(args: Args) -> Any:
    return await query_poe2_items(
        name=args.get("name"),
        item_class=args.get("item_class"),
        rarity=args.get("rarity"),
        stat_contains=args.get("stat"),
        limit=_limit(args, 8, 12),
    )


@_tool(
    "poe2_query_skills",
    "Query poe2wiki.net Cargo active skills DB (active skills only, not support gems).",
    {"name": _TEXT, "weapon": _TEXT, "stat": _TEXT, "limit": _whole(12)},
)
async def _query_skills(args: Args) -> Any:
    return await query_poe2_skills(
        name=args.get("name"),
        item_class_restriction=args.get("weapon"),
        stat_contains=args.get("stat"),
        limit=_limit(args, 8, 12),
    )


@_tool(
    "poe2_search_gems",
    "Query PoB2 gems and supports (with exact effect text) that fit a skill.",
    {
        "name": _TEXT,
        "for_skill": _TEXT,
        "query": _TEXT,
        "kind": {**_TEXT, "enum": ["all", "skill", "support"]},
        "limit": _whole(40),
    },
)
async def _search_gems(args: Args) -> Any:
    return await asyncio.to_thread(
        search_gems,
        args.get("name"),
        args.get("for_skill"),
        args.get("query"),
        args.get("kind") or "all",
        _limit(args, 20, 40),
    )


@_tool(
    "poe2_support_gems",
    "Measure support gem swaps for a loaded PoB2 build using Path of Building 2.",
    {
        "build_id": _BUILD_ID,
        "skill": {**_TEXT, "description": "Optional skill name; omit for the top 3 damage skills."},
        "max_tier": _whole(MAX_TIER),
    },
    required=("build_id",),
)
async def _support_gems(args: Args) -> Any:
    build_id = str(args.get("build_id") or "").strip()
    build_xml, error = stored_build_xml(build_id)
    if error:
        return error
    max_tier = _limit(args, MAX_TIER, MAX_TIER, "max_tier") if args.get("max_tier") else None
    return await asyncio.to_thread(
        support_advice,
        build_xml,
        pob_engine,
        skill=args.get("skill") or None,
        max_tier=max_tier,
    )


@_tool(
    "poe2_try_skill",
    "Measure a skill the loaded build does NOT have in a temporary copy of the PoB2 build.",
    {
        "build_id": _BUILD_ID,
        "skill": _TEXT,
        "instead_of": {**_TEXT, "description": "Optional existing skill to replace."},
        "level": _whole(40),
        "max_tier": _whole(MAX_TIER),
    },
    required=("build_id", "skill"),
)
async def _try_skill(args: Args) -> Any:
    build_id = str(args.get("build_id") or "").strip()
    build_xml, error = stored_build_xml(build_id)
    if error:
        return error
    level = _limit(args, 1, 40, "level") if args.get("level") else None
    max_tier = _limit(args, MAX_TIER, MAX_TIER, "max_tier") if args.get("max_tier") else None
    return await asyncio.to_thread(
        try_skill,
        build_xml,
        pob_engine,
        str(args.get("skill") or ""),
        instead_of=args.get("instead_of") or None,
        level=level,
        max_tier=max_tier,
    )


@_tool(
    "poe2_spirit_skills",
    "Measure every Spirit skill (buffs, heralds, banners) the loaded build's free Spirit can afford.",
    {
        "build_id": _BUILD_ID,
        "level": _whole(40),
    },
    required=("build_id",),
)
async def _spirit_skills(args: Args) -> Any:
    build_id = str(args.get("build_id") or "").strip()
    build_xml, error = stored_build_xml(build_id)
    if error:
        return error
    level = _limit(args, 1, 40, "level") if args.get("level") else None
    return await asyncio.to_thread(spirit_skills, build_xml, pob_engine, level=level)


@_tool(
    "poe2_try_item",
    "Compare a candidate item (from text/base+mods) or a crafted worn item against the loaded PoB2 build.",
    {
        "build_id": _BUILD_ID,
        "base": {**_TEXT, "description": "Exact English base type."},
        "mods": {**_TEXT_LIST, "description": "English mod lines, one per entry."},
        "slot": {**_TEXT, "description": "Optional PoB2 slot (e.g. Ring 1, Weapon 1)."},
        "change": {**_TEXT, "description": "Worn slot to modify for crafting what-ifs."},
        "remove": {**_TEXT_LIST, "description": "Mod lines to remove when using change."},
        "name": _TEXT,
        "rarity": {**_TEXT, "enum": ["normal", "magic", "rare", "unique"]},
        "quality": _whole(30),
    },
    required=("build_id",),
)
async def _try_item(args: Args) -> Any:
    build_id = str(args.get("build_id") or "").strip()
    build_xml, error = stored_build_xml(build_id)
    if error:
        return error
    quality = _limit(args, 0, 30, "quality") if args.get("quality") is not None else None
    return await asyncio.to_thread(
        try_item,
        build_xml,
        pob_engine,
        base=args.get("base") or None,
        mods=_texts(args, "mods") or None,
        slot=args.get("slot") or None,
        change=args.get("change") or None,
        remove=_texts(args, "remove") or None,
        name=args.get("name") or None,
        rarity=str(args.get("rarity") or "rare"),
        quality=quality,
    )


@_tool(
    "poe2_runes",
    "Measure the best runes/soul cores per equipped item, or try specific runes without socketing them.",
    {
        "build_id": _BUILD_ID,
        "slot": _TEXT,
        "changes": {
            **_TEXT_LIST,
            "description": "Optional list of 'Slot=Rune 1, Rune 2' what-if specs.",
        },
    },
    required=("build_id",),
)
async def _runes(args: Args) -> Any:
    build_id = str(args.get("build_id") or "").strip()
    build_xml, error = stored_build_xml(build_id)
    if error:
        return error
    changes = _texts(args, "changes")
    if changes:
        return await asyncio.to_thread(try_runes, build_xml, pob_engine, changes)
    return await asyncio.to_thread(rune_advice, build_xml, pob_engine, slot=args.get("slot") or None)


@_tool(
    "poe2_instil",
    "Measure which notable passive to instil (anoint) into the amulet, with the liquid emotions each needs.",
    {
        "build_id": _BUILD_ID,
        "have": {**_TEXT_LIST, "description": "Optional: only the emotions the player owns, one entry per piece."},
        "notables": {**_TEXT_LIST, "description": "Optional notables to show even when they gain nothing."},
    },
    required=("build_id",),
)
async def _instil(args: Args) -> Any:
    build_xml, error = stored_build_xml(str(args.get("build_id") or "").strip())
    if error:
        return error
    return await asyncio.to_thread(instil_advice, build_xml, pob_engine, _texts(args, "have"), _texts(args, "notables"))


@_tool(
    "poe2_endgame_tree",
    "Atlas passive trees and the Genesis Tree (Wombgifts): the notables of a branch, or the cheapest connected points for wishes.",
    {
        "tree": {"type": "string", "enum": list(BRANCHES)},
        "branch": {"type": "string", "enum": [b for branches in BRANCHES.values() for b in branches]},
        "wants": {**_TEXT_LIST, "description": "Names of passives or words of their effects."},
        "points": {"type": "integer", "description": "Points the player has for this branch."},
    },
    required=("tree",),
)
async def _endgame_tree(args: Args) -> Any:
    points = _limit(args, 0, 100, "points") if args.get("points") is not None else None
    return plan_for_player(str(args.get("tree") or ""), args.get("branch") or None, _texts(args, "wants"), points)


@_tool(
    "poe2_current_guides",
    "Build guides updated for the current league, with dates. Use it before recommending a build, a class or a guide.",
    {"class_name": {**_TEXT, "description": "Class or ascendancy, e.g. Monk; without it the titles per class."}},
)
async def _current_guides(args: Args) -> Any:
    return await current_guides(args.get("class_name") or None)


@_tool(
    "poe2_waystone_search",
    "Text for the stash's search box that hides the waystones with mods too dangerous for the build.",
    {
        "build_id": _BUILD_ID,
        "language": {"type": "string", "enum": list(get_args(UiLanguage)), "description": "Language of the game client."},
    },
    required=("build_id",),
)
async def _waystone_search(args: Args) -> Any:
    build_xml, error = stored_build_xml(str(args.get("build_id") or "").strip())
    if error:
        return error
    lang = args.get("language")
    return await asyncio.to_thread(waystone_search_for, build_xml, lang if lang in get_args(UiLanguage) else ui_language())


@_tool(
    "poe2_build_check",
    "Measure supports, gear, runes, free Spirit, and next 5 passives of a loaded build together.",
    {"build_id": _BUILD_ID, "points": _whole(MAX_POINTS)},
    required=("build_id",),
)
async def _build_check(args: Args) -> Any:
    build_id = str(args.get("build_id") or "").strip()
    points = _limit(args, 5, MAX_POINTS, "points")
    return await asyncio.to_thread(build_check, build_id, points=points)


@_tool(
    "poe2_slot_mods",
    "Find the weakest worn items and the mods worth most in each slot for a loaded PoB2 build.",
    {"build_id": _BUILD_ID},
    required=("build_id",),
)
async def _slot_mods(args: Args) -> Any:
    build_id = str(args.get("build_id") or "").strip()
    build_xml, error = stored_build_xml(build_id)
    if error:
        return error
    return await asyncio.to_thread(slot_mods, build_xml)


@_tool(
    "poe2_pob_build_section",
    "Fetch a raw section (Items, Skills, Tree, Config, Build, Notes) from a stored PoB2 build id.",
    {"build_id": _BUILD_ID, "section": _TEXT},
    required=("build_id",),
)
async def _pob_build_section(args: Args) -> Any:
    return build_section(str(args.get("build_id") or ""), args.get("section"))


@_tool(
    "poe2_list_local_pob_builds",
    "List saved local Path of Building 2 XML builds on this PC (newest first).",
    {},
)
async def _list_local_builds(_args: Args) -> Any:
    builds = find_local_pob2_builds()
    return {"count": len(builds), "builds": builds[:20]}


@_tool(
    "poe2_read_local_pob_build",
    "Read a compact summary (level, stats, resistances, skills, gear names) of a saved local PoB2 XML build.",
    {"name": {**_TEXT, "description": "Optional build name (omit for the most recently saved build)."}},
)
async def _read_local_build(args: Args) -> Any:
    builds = find_local_pob2_builds()
    if not builds:
        return {"error": "No saved local PoB2 builds found."}
    wanted = str(args.get("name") or "").strip().lower()
    chosen = next((b for b in builds if wanted in b["name"].lower()), None)
    if not chosen:
        return {"error": f"No local build matching '{wanted}'.", "available": [b["name"] for b in builds[:15]]}
    xml_text = Path(chosen["path"]).read_text(encoding="utf-8", errors="replace")
    parsed = parse_pob_xml(xml_text, source_url=f"pob2-local://{chosen['name']}")
    variant = (parsed.get("variants") or [{}])[0]
    return {
        "name": chosen["name"],
        "level": parsed.get("level"),
        "title": parsed.get("title"),
        "pob_stats": parsed.get("pob_stats"),
        "items": [
            {"slot": it.get("slot_label") or it.get("slot"), "name": it.get("name"), "rarity": it.get("rarity")}
            for it in (variant.get("items") or [])[:18]
        ],
        "skills": [
            {"name": s.get("name"), "supports": [sp.get("name") for sp in s.get("supports") or []]}
            for s in (variant.get("skills") or [])[:12]
        ],
        "keystones": [k.get("name") for k in (variant.get("passives") or {}).get("keystones") or []],
    }


@_tool(
    "poe2_passive_respec",
    "Which passives to take next, or to refund and spend again, measured in PoB2.",
    {
        "build_id": _BUILD_ID,
        "mode": {**_TEXT, "enum": list(MODES), "description": "next: spend new points; respec: swap existing points."},
        "goal": {**_TEXT, "enum": list(GOALS)},
        "points": _whole(MAX_POINTS),
    },
    required=("build_id",),
)
async def _passive_respec(args: Args) -> Any:
    build_id = str(args.get("build_id") or "").strip().lower()
    build_xml, error = stored_build_xml(build_id)
    if error:
        return error
    result = await asyncio.to_thread(
        passive_respec,
        build_xml,
        pob_engine,
        goal=args.get("goal") if args.get("goal") in GOALS else "no_loss",
        mode=args.get("mode") if args.get("mode") in MODES else "respec",
        points=_limit(args, 5, MAX_POINTS, "points"),
    )
    if result.get("ok"):
        result["build_id"] = build_id
    return result


# Tool argument -> its name in a trade search (``tools/trade.py``)
_TRADE_KEYS = {
    "category": "category",
    "rarity": "rarity",
    "name": "item_name",
    "stats": "stats",
    "must_stats": "required_stats",
    "min_matches": "min_matches",
    "min_pdps": "min_pdps",
    "max_level": "max_level",
    "max_price": "max_price",
    "price_currency": "price_currency",
    "league": "league",
}
_TRADE_PROPERTIES: dict[str, Any] = {
    **dict.fromkeys(_TRADE_KEYS, _TEXT),
    "category": {**_TEXT, "description": 'Item class in English, e.g. "Two-Handed Sword", "Bow", "Gloves", "Ring".'},
    "rarity": {**_TEXT, "description": '"rare", "unique" or "magic".'},
    "name": {**_TEXT, "description": 'Exact name of a unique, or of the base type when the player wants only that base: '
        '"Greatsword", "Gothic Sword". Never the own name of a rare item.'},
    "stats": {
        **_TEXT_LIST,
        "description": "The 3-4 mods to look for, each worded exactly as on the item or in the guide, with a number a "
        'normal item can have: "+80 to maximum Life", "Strikes deal Splash Damage". Never reword a mod.',
    },
    "must_stats": {
        **_TEXT_LIST,
        "description": "The one or two mods the item is useless without, worded the same way. Do not repeat them in `stats`.",
    },
    "min_matches": {"type": "integer", "description": "How many of `stats` an item needs: one fewer than their number."},
    "min_pdps": {**_NUMBER, "description": "Lowest physical DPS of a weapon."},
    "max_level": {"type": "integer", "description": "The character's level."},
    "max_price": _NUMBER,
    "price_currency": {**_TEXT, "description": 'Currency of `max_price`, e.g. "exalted".'},
    "league": {**_TEXT, "description": "Leave it out for the current league."},
}


def _trade_spec(args: Args) -> dict[str, Any]:
    return {key: args[name] for name, key in _TRADE_KEYS.items() if args.get(name) not in (None, "", [])}


@_tool(
    "poe2_trade_search_link",
    "Make a link to a search on the official PoE 2 trade site. The only way to get a trade link: call it whenever the "
    "player asks for one or you recommend buying an item. If the result has `unresolved`, correct those words and call it "
    "once more.",
    {
        **_TRADE_PROPERTIES,
        "build_id": {
            **_TEXT,
            "description": "Leave it out when the mods or the item class are known. Only with `slot`, for \"the best item for "
            "my build\": Path of Building 2 then weighs the mods and takes the item class from the worn item.",
        },
        "slot": {**_TEXT, "description": "PoB2 slot of the worn item. Only together with `build_id`."},
    },
)
async def _trade_search_link(args: Args) -> Any:
    spec = _trade_spec(args)
    build_id = str(args.get("build_id") or "").strip()
    slot = str(args.get("slot") or "").strip()
    if build_id and slot:
        result = await build_trade_link(build_id, slot, spec, build_trade_search_link)
    else:
        result = await build_trade_search_link(spec)
    # The rules a CLI gets with this result, with this tool's names for the arguments
    rules = [r.replace("--stat", "stats").replace("--category", "category") for r in how_to_answer("trade-link", result)]
    return {"url": result.get("url"), "how_to_answer": rules, **{k: v for k, v in result.items() if k != "query"}}


@_tool(
    _PRICE_TOOL,
    "Opt-in rate-limited live trade2 price check (off by default).",
    _TRADE_PROPERTIES,
)
async def _trade_price(args: Args) -> Any:
    if not trade_price.price_check_enabled():
        return {
            "error": "price_check_disabled",
            "message": "Live trade price check is turned off by default. Use poe2_trade_search_link instead.",
        }
    return await trade_price.price_check(_trade_spec(args))


def get_local_llm_tools(*, include_price_check: bool | None = None) -> list[dict[str, Any]]:
    """The tools to offer; the price check only while the player has it switched on."""
    if include_price_check is None:
        include_price_check = trade_price.price_check_enabled()
    return [tool for name, tool in _definitions.items() if include_price_check or name != _PRICE_TOOL]


async def dispatch_local_tool(name: str, arguments: Any) -> Any:
    """Run one tool. A failure is an answer the model can read, never the end of the chat turn."""
    handler = _handlers.get(name)
    if not handler:
        return {"error": f"Unknown tool: {name}"}
    try:
        return await handler(arguments if isinstance(arguments, dict) else {})
    except Exception as exc:  # noqa: BLE001 - keep local loop resilient
        logger.warning("Local LLM tool %s failed: %s", name, exc, exc_info=True)
        return {"error": "tool_failed", "message": str(exc)}


def compact_json(payload: Any) -> str:
    """A tool result for the model: no indentation, no empty top-level fields, valid JSON when shortened."""
    if isinstance(payload, dict):
        payload = {key: value for key, value in payload.items() if value not in (None, "", [], {})}
    full = text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    room = MAX_TOOL_RESULT_CHARS
    while len(text) > MAX_TOOL_RESULT_CHARS:
        room -= 200
        text = json.dumps({"shortened": full[:room]}, ensure_ascii=False)
    return text
