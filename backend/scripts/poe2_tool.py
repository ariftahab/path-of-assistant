"""Deterministic PoE 2 CLI tools exposed to Gemini 4 Neon via agy CLI.

Usage (from backend/):
  python scripts/poe2_tool.py wiki-search "<query>"
  python scripts/poe2_tool.py wiki-page "<exact title>"
  python scripts/poe2_tool.py items [--name ...] [--item-class ...] [--rarity ...] [--stat ...]
  python scripts/poe2_tool.py skills [--name ...] [--weapon ...] [--stat ...]
  python scripts/poe2_tool.py tree-search [--query ...] [--type all|keystone|notable|ascendancy|small] [--class ...] [--ascendancy ...]
  python scripts/poe2_tool.py tree-path (--allocated "id,id,..." | --start <ClassOrNode>) --targets <Node1> [Node2 ...]
      --allocated takes the character's allocated node ids: the cost is then the NEW points from that tree
      (`new_points`) and `path` lists the new nodes in the order to take them. --start plans from a class start.
  python scripts/poe2_tool.py tree-nearby (--allocated "id,id,..." | --anchor <ClassOrNode>) [--max-distance 8] [--filter ...]
      With --allocated: Keystones / Notables not yet allocated, by new points needed from the allocated tree.
  python scripts/poe2_tool.py trade-link [--category ...] [--rarity ...] [--name ...] [--stat "+80 to maximum Life" ...]
                                         [--min-pdps N] [--max-pdps N] [--max-level N] [--max-price N --currency exalted] [--league ...]
      --stat takes exact mod text; a type prefix picks the mod source: "pseudo:+60 total maximum Life",
      "implicit:+30 to maximum Life", "rune:+12% to Fire Resistance" (also fractured, crafted, enchant, desecrated, sanctum, skill).
      Text that could mean several trade stats is left out of the link and listed in `stat_candidates`: run it again
      with the exact text of the candidate that is meant.
  python scripts/poe2_tool.py trade-price <same filters as trade-link>   (live price check; refuses near the API rate limit)
  python scripts/poe2_tool.py equip-compared --session <session id> [--slot left|right] [--api http://127.0.0.1:8765]

trade-price is opt-in and off by default: it uses the trade site's undocumented API (api/trade2), which
Grinding Gear Games has not approved. Set TRADE_PRICE_CHECK_ENABLED=true in backend/.env (or the
environment) to turn it on; until then it sends nothing and prints `error: price_check_disabled`.

equip-compared is the only command that changes anything: it asks the running Path of Assistant server
to put the item of the last overlay comparison into that session's build (the user said they equipped
it). It needs the server running and refuses (`ok: false` + `message`) when there is no recent
comparison for that session. It never writes to PoB2's own files.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.passive_tree import get_passive_tree
from app.tools.equip_compared import equip_last_compared
from app.tools.trade import EQUIPMENT_FILTERS, STAT_TYPE_ALIASES, STAT_TYPES, build_trade_search_link
from app.tools.trade_price import price_check
from app.tools.wiki import (
    get_poe2_wiki_page,
    query_poe2_items,
    query_poe2_skills,
    search_poe2_wiki,
)


def split_stat_type(raw: str) -> dict[str, str] | str:
    """'pseudo:+60 total maximum Life' -> {"text": ..., "type": "pseudo"}; plain mod text is returned as is.

    Only a known stat type counts as a prefix, so 'Grants Skill: Level 10 Spark' stays one mod line.
    """
    prefix, sep, rest = raw.partition(":")
    key = prefix.strip().lower()
    if sep and rest.strip() and (key in STAT_TYPES or key in STAT_TYPE_ALIASES):
        return {"text": rest.strip(), "type": key}
    return raw


def split_node_ids(raw: str | None) -> list[str]:
    """'1, 2;3' -> ['1', '2', '3']: node ids as the build context lists them."""
    return [part for part in re.split(r"[,;\s]+", raw or "") if part]


def main() -> None:
    parser = argparse.ArgumentParser(description="PoE 2 deterministic data & graph tools")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ws = sub.add_parser("wiki-search")
    p_ws.add_argument("query")
    p_ws.add_argument("--limit", type=int, default=5)

    p_wp = sub.add_parser("wiki-page")
    p_wp.add_argument("title")

    p_it = sub.add_parser("items")
    p_it.add_argument("--name", default=None)
    p_it.add_argument("--item-class", default=None)
    p_it.add_argument("--rarity", default=None)
    p_it.add_argument("--stat", default=None)
    p_it.add_argument("--limit", type=int, default=8)

    p_sk = sub.add_parser("skills")
    p_sk.add_argument("--name", default=None)
    p_sk.add_argument("--weapon", default=None)
    p_sk.add_argument("--stat", default=None)
    p_sk.add_argument("--limit", type=int, default=8)

    p_ts = sub.add_parser("tree-search")
    p_ts.add_argument("--query", default=None)
    p_ts.add_argument("--type", default="all", choices=["all", "keystone", "notable", "ascendancy", "small"])
    p_ts.add_argument("--class-origin", dest="class_origin", default=None)
    p_ts.add_argument("--ascendancy", default=None)
    p_ts.add_argument("--limit", type=int, default=12)

    p_tp = sub.add_parser("tree-path")
    p_tp.add_argument("--start", default=None, help="Class, ascendancy or node to plan from (a fresh character)")
    p_tp.add_argument(
        "--allocated",
        default=None,
        help="The character's allocated node ids, comma separated: plan from that tree instead of --start",
    )
    p_tp.add_argument("--targets", nargs="+", required=True)

    p_tn = sub.add_parser("tree-nearby")
    p_tn.add_argument("--anchor", default=None)
    p_tn.add_argument(
        "--allocated",
        default=None,
        help="The character's allocated node ids, comma separated: list what is NOT allocated, nearest first",
    )
    p_tn.add_argument("--max-distance", type=int, default=8)
    p_tn.add_argument("--filter", dest="stat_filter", default=None)
    p_tn.add_argument("--limit", type=int, default=12)

    p_tr = sub.add_parser("trade-link", help="Build a pathofexile.com/trade2 search URL with filters applied")
    p_tp = sub.add_parser("trade-price", help="Live price check (opt-in: TRADE_PRICE_CHECK_ENABLED=true; uses the trade site's undocumented API, "
        "not approved by GGG): cheapest listing + median asking price for the same filters",
    )
    for p_trade in (p_tr, p_tp):
        p_trade.add_argument("--league", default=None, help="Trade league (default: current softcore league)")
        p_trade.add_argument("--category", default=None, help="e.g. 'Two-Handed Sword', 'ring', 'boots', 'weapon.onesword'")
        p_trade.add_argument("--rarity", default=None, choices=["normal", "magic", "rare", "unique", "nonunique"])
        p_trade.add_argument("--name", dest="item_name", default=None, help="Unique name or base type, e.g. 'Greentusk'")
        p_trade.add_argument("--base", dest="base_type", default=None, help="Base type, e.g. 'Runeforged Arced Blade'")
        p_trade.add_argument(
            "--stat",
            dest="stats",
            action="append",
            default=[],
            help="Exact mod text; its number becomes the minimum (e.g. '+80 to maximum Life'). Repeatable. "
            "Prefix with a stat type to pick the mod source: 'pseudo:+60 total maximum Life', "
            "'implicit:+30 to maximum Life', 'rune:+12%% to Fire Resistance' (also fractured, crafted, enchant, "
            "desecrated, sanctum, skill). Text that could mean several stats is left out and listed in "
            "`stat_candidates`; repeat it with the exact text of one candidate.",
        )
        for key in EQUIPMENT_FILTERS:
            p_trade.add_argument(f"--min-{key.replace('_', '-')}", dest=f"min_{key}", type=float, default=None)
            p_trade.add_argument(f"--max-{key.replace('_', '-')}", dest=f"max_{key}", type=float, default=None)
        p_trade.add_argument("--max-level", type=int, default=None, help="Max required character level")
        p_trade.add_argument("--min-item-level", type=int, default=None)
        p_trade.add_argument("--corrupted", choices=["yes", "no"], default=None)
        p_trade.add_argument("--max-price", type=float, default=None)
        p_trade.add_argument("--currency", dest="price_currency", default=None, help="exalted (default), divine, chaos...")
        p_trade.add_argument(
            "--status", default=None, choices=["available", "securable", "onlineleague", "online", "any"],
            help="securable = instant buyout only; available (default) = buyout + in person",
        )

    p_eq = sub.add_parser(
        "equip-compared",
        help="The user equipped the item of the last overlay comparison: update that session's build",
    )
    p_eq.add_argument("--session", required=True, help="Session id of the chat")
    p_eq.add_argument("--slot", default=None, help="Only when the item fits two slots: left / right (ring)")
    p_eq.add_argument("--api", default=None, help="Path of Assistant server address (default http://127.0.0.1:8765)")

    args = parser.parse_args()

    if args.cmd == "wiki-search":
        out = asyncio.run(search_poe2_wiki(args.query, limit=args.limit))
    elif args.cmd == "wiki-page":
        out = asyncio.run(get_poe2_wiki_page(args.title))
    elif args.cmd == "items":
        out = asyncio.run(
            query_poe2_items(
                name=args.name,
                item_class=args.item_class,
                rarity=args.rarity,
                stat_contains=args.stat,
                limit=args.limit,
            )
        )
    elif args.cmd == "skills":
        out = asyncio.run(
            query_poe2_skills(
                name=args.name,
                item_class_restriction=args.weapon,
                stat_contains=args.stat,
                limit=args.limit,
            )
        )
    elif args.cmd == "tree-search":
        tree = get_passive_tree()
        if args.class_origin and args.class_origin.strip() and not tree.resolve_start_id(args.class_origin)[0]:
            # It used to be ignored silently, and the results then carried no distances.
            classes = ", ".join(sorted(name.title() for name in tree.class_start_ids))
            out = {
                "error": (
                    f"Unknown class origin '{args.class_origin}'. Use a class ({classes}), an ascendancy "
                    "or an exact main-tree node name."
                )
            }
        else:
            out = tree.search_nodes(
                query=args.query,
                node_type=args.type,
                class_origin=args.class_origin,
                ascendancy=args.ascendancy,
                limit=args.limit,
            )
    elif args.cmd == "tree-path":
        allocated = split_node_ids(args.allocated)
        if allocated:
            out = get_passive_tree().plan_from_allocated(allocated, args.targets)
        elif args.start:
            out = get_passive_tree().plan_path(start=args.start, targets=args.targets)
        else:
            out = {"error": "Give --allocated \"id,id,...\" (the character's allocated node ids) or --start <Class>."}
    elif args.cmd == "tree-nearby":
        allocated = split_node_ids(args.allocated)
        if allocated:
            out = get_passive_tree().find_nearby_unallocated(
                allocated, max_distance=args.max_distance, stat_filter=args.stat_filter, limit=args.limit
            )
        elif args.anchor:
            out = get_passive_tree().find_nearby_notables(
                anchor=args.anchor,
                max_distance=args.max_distance,
                stat_filter=args.stat_filter,
                limit=args.limit,
            )
        else:
            out = {"error": "Give --allocated \"id,id,...\" (the character's allocated node ids) or --anchor <Class>."}
    elif args.cmd in ("trade-link", "trade-price"):
        spec = {
            k: (int(v) if isinstance(v, float) and v.is_integer() else v)
            for k, v in vars(args).items()
            if k != "cmd" and v is not None and v != []
        }
        if args.corrupted:
            spec["corrupted"] = args.corrupted == "yes"
        stats = [split_stat_type(raw) for raw in args.stats]
        if stats:
            spec["stats"] = stats
        out = asyncio.run((price_check if args.cmd == "trade-price" else build_trade_search_link)(spec))
    elif args.cmd == "equip-compared":
        out = equip_last_compared(args.session, slot=args.slot, api_base=args.api)
    else:
        out = {"error": "Unknown command"}

    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
