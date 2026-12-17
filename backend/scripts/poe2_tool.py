"""Deterministic PoE 2 CLI tools exposed to Gemini 4 Neon via agy CLI.

Usage (from backend/):
  python scripts/poe2_tool.py wiki-search "<query>"
  python scripts/poe2_tool.py wiki-page "<exact title>"
  python scripts/poe2_tool.py items [--name ...] [--item-class ...] [--rarity ...] [--stat ...]
  python scripts/poe2_tool.py skills [--name ...] [--weapon ...] [--stat ...]
  python scripts/poe2_tool.py tree-search [--query ...] [--type all|keystone|notable|ascendancy|small] [--class ...] [--ascendancy ...]
  python scripts/poe2_tool.py tree-path --start <ClassOrNode> --targets <Node1> [Node2 ...]
  python scripts/poe2_tool.py tree-nearby --anchor <ClassOrNode> [--max-distance 8] [--filter ...]
  python scripts/poe2_tool.py trade-link [--category ...] [--rarity ...] [--name ...] [--stat "+80 to maximum Life" ...]
                                         [--min-pdps N] [--max-level N] [--max-price N --currency exalted] [--league ...]
  python scripts/poe2_tool.py trade-price <same filters as trade-link>   (live price check; refuses near the API rate limit)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.passive_tree import get_passive_tree
from app.tools.trade import EQUIPMENT_FILTERS, build_trade_search_link
from app.tools.trade_price import price_check
from app.tools.wiki import (
    get_poe2_wiki_page,
    query_poe2_items,
    query_poe2_skills,
    search_poe2_wiki,
)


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
    p_tp.add_argument("--start", required=True)
    p_tp.add_argument("--targets", nargs="+", required=True)

    p_tn = sub.add_parser("tree-nearby")
    p_tn.add_argument("--anchor", required=True)
    p_tn.add_argument("--max-distance", type=int, default=8)
    p_tn.add_argument("--filter", dest="stat_filter", default=None)
    p_tn.add_argument("--limit", type=int, default=12)

    p_tr = sub.add_parser("trade-link", help="Build a pathofexile.com/trade2 search URL with filters applied")
    p_tp = sub.add_parser("trade-price", help="Live price check: cheapest + typical asking price for the same filters")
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
            help="Mod text; numbers become the minimum (e.g. '+80 to maximum Life'). Repeatable. "
            "Prefix with 'pseudo:' for pseudo stats (e.g. 'pseudo:total maximum Life 60').",
        )
        for key in EQUIPMENT_FILTERS:
            p_trade.add_argument(f"--min-{key.replace('_', '-')}", dest=f"min_{key}", type=float, default=None)
        p_trade.add_argument("--max-level", type=int, default=None, help="Max required character level")
        p_trade.add_argument("--min-item-level", type=int, default=None)
        p_trade.add_argument("--corrupted", choices=["yes", "no"], default=None)
        p_trade.add_argument("--max-price", type=float, default=None)
        p_trade.add_argument("--currency", dest="price_currency", default=None, help="exalted (default), divine, chaos...")
        p_trade.add_argument(
            "--status", default=None, choices=["available", "securable", "onlineleague", "online", "any"],
            help="securable = instant buyout only; available (default) = buyout + in person",
        )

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
        out = get_passive_tree().search_nodes(
            query=args.query,
            node_type=args.type,
            class_origin=args.class_origin,
            ascendancy=args.ascendancy,
            limit=args.limit,
        )
    elif args.cmd == "tree-path":
        out = get_passive_tree().plan_path(start=args.start, targets=args.targets)
    elif args.cmd == "tree-nearby":
        out = get_passive_tree().find_nearby_notables(
            anchor=args.anchor,
            max_distance=args.max_distance,
            stat_filter=args.stat_filter,
            limit=args.limit,
        )
    elif args.cmd in ("trade-link", "trade-price"):
        spec = {
            k: (int(v) if isinstance(v, float) and v.is_integer() else v)
            for k, v in vars(args).items()
            if k != "cmd" and v is not None and v != []
        }
        if args.corrupted:
            spec["corrupted"] = args.corrupted == "yes"
        stats = []
        for raw in args.stats:
            if raw.lower().startswith("pseudo:"):
                stats.append({"text": raw.split(":", 1)[1].strip(), "type": "pseudo"})
            else:
                stats.append(raw)
        if stats:
            spec["stats"] = stats
        out = asyncio.run((price_check if args.cmd == "trade-price" else build_trade_search_link)(spec))
    else:
        out = {"error": "Unknown command"}

    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
