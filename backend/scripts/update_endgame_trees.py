"""Refresh data/endgame_trees.json and data/waystone_mods.json, which PoB2 does not have.

The Atlas trees, the Genesis Tree and the waystone mods come from the game files as exported by
repoe-fork (MIT). Of the trees only names, stat texts, places and connections are kept, of the mods
their lines with the highest roll.

Usage, from backend/:
    python -m scripts.update_endgame_trees
"""

from __future__ import annotations

import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_PATH = DATA_DIR / "endgame_trees.json"
WAYSTONE_PATH = DATA_DIR / "waystone_mods.json"
SOURCE = "https://repoe-fork.github.io/poe2"
# Tree in the export -> {root node id: branch name}
ROOTS = {
    "atlas": ("Atlas", {
        "AtlasGenericStart": "core", "AtlasBreachStart": "breach", "AtlasDeliriumStart": "delirium", "AtlasRitualStart": "ritual",
        "AtlasExpeditionStart": "expedition", "AtlasAbyssStart": "abyss", "AtlasIncursionStart": "incursion",
    }),
    "genesis": ("BrequelTree", {
        "BrequelTreeAmuletsStartNode": "amulet", "BrequelTreeRingsStartNode": "ring", "BrequelTreeBeltsStartNode": "belt",
        "BrequelTreeCurrencyStartNode": "currency", "BrequelTreeBreachstonesStartNode": "breachstone",
    }),
}
# The short "variant" texts come last: they are only for options that have no sentence of their own
STAT_FILES = ("stat_descriptions", "atlas_stat_descriptions", "passive_skill_variant_stat_descriptions", "atlas_variant_stat_descriptions")
_HANDLERS = {
    "negate": lambda v: -v, "divide_by_ten_0dp": lambda v: round(v / 10), "divide_by_one_hundred": lambda v: v / 100,
    "per_minute_to_per_second": lambda v: round(v / 60, 1), "milliseconds_to_seconds": lambda v: v / 1000,
}


def plain(text: str) -> str:
    """'[Breach|Breaches]' -> 'Breaches', '[Honour]' -> 'Honour'."""
    return re.sub(r"\[(?:[^\]|]*\|)?([^\]]*)\]", r"\1", text)


def _fits(condition: dict[str, Any], value: float) -> bool:
    fits = value >= condition.get("min", value) and value <= condition.get("max", value)
    return fits != bool(condition.get("negated"))


def render_stats(stats: dict[str, int], table: list[dict[str, Any]]) -> list[str]:
    """The game's text for ``stats``. A stat without a text is an error, so that a gap never goes unnoticed."""
    lines, left = [], dict(stats)
    for entry in table:
        if not any(stat in left for stat in entry["ids"]):
            continue
        values = [stats.get(stat, 0) for stat in entry["ids"]]
        for variant in entry["English"]:
            if all(_fits(c, v) for c, v in zip(variant["condition"], values)):
                shown = []
                for value, form, handlers in zip(values, variant["format"], variant["index_handlers"]):
                    for handler in handlers:
                        if handler in _HANDLERS:
                            value = _HANDLERS[handler](value)
                    shown.append(f"{value:+g}" if form.startswith("+") else f"{value:g}")
                lines.append(plain(re.sub(r"\{(\d)(?::[^}]*)?\}", lambda m: shown[int(m.group(1))], variant["string"])))
                break
        for stat in entry["ids"]:
            left.pop(stat, None)
    if left:
        raise ValueError(f"no text for {sorted(left)}")
    return [line for line in lines if line.strip()]


def branch_nodes(groups: list[dict[str, Any]], root: int) -> dict[int, set[int]]:
    """{node: its neighbours} of everything connected to ``root``."""
    links: dict[int, set[int]] = defaultdict(set)
    for group in groups:
        for node in group["passives"]:
            for other in node["connections"]:
                links[node["hash"]].add(other)
                links[other].add(node["hash"])
    seen, todo = {root}, [root]
    while todo:
        for other in links[todo.pop()] - seen:
            seen.add(other)
            todo.append(other)
    return {node: links[node] for node in seen}


def places(export: dict[str, Any]) -> dict[int, tuple[int, int]]:
    """{node: (x, y)}: the nodes of a group stand on circles around its middle."""
    out = {}
    for group in export["groups"]:
        for node in group["passives"]:
            angle = 2 * math.pi * node["position_clockwise"] / export["skills_per_orbit"][node["radius"]]
            radius = export["orbit_radii"][node["radius"]]
            out[node["hash"]] = (round(group["x"] + radius * math.sin(angle)), round(group["y"] - radius * math.cos(angle)))
    return out


def waystone_mods(mods: dict[str, Any]) -> list[list[str]]:
    """The lines of every mod a waystone can have, each with its highest roll."""
    def top(m: re.Match[str]) -> str:
        return max(m.group(1), m.group(2), key=float)

    best: dict[str, list[str]] = {}
    for mod in mods.values():
        if mod["domain"] != "area" or mod["generation_type"] not in ("prefix", "suffix") or not mod.get("text"):
            continue
        if not any(spawn["weight"] for spawn in mod["spawn_weights"]):
            continue
        # The tiers of a mod are listed from the lowest to the highest
        lines = re.sub(r"\((\d+)-(\d+)\)", top, plain(mod["text"])).split("\n")
        best[re.sub(r"\d+", "#", lines[0])] = lines
    return list(best.values())


def build(export: dict[str, Any], roots: dict[str, str], table: list[dict[str, Any]], problems: list[str]) -> dict[str, Any]:
    by_hash = {node["hash"]: node for node in export["passives"].values()}

    def texts(node: dict[str, Any]) -> list[str]:
        if node.get("stat_text"):
            return [plain(text) for text in node["stat_text"] if text.strip()]
        try:
            return render_stats(node["stats"], table)
        except ValueError as exc:
            problems.append(f"{node['id']} {node['name']}: {exc}")
            return []

    out, place = {}, places(export)
    for root in export["roots"]:
        nodes = {}
        for number, links in branch_nodes(export["groups"], root).items():
            node = by_hash[number]
            kind = "keystone" if node["is_keystone"] else "notable" if node["is_notable"] else "small"
            nodes[str(number)] = row = {"name": plain(node["name"]), "kind": kind, "stats": texts(node), "links": sorted(links)}
            row["x"], row["y"] = place[number]
            if node["is_free"]:
                row["free"] = True
            if options := [by_hash[v] for v in node.get("variants") or []]:
                row["choose_one"] = [{"name": plain(o["name"]), "stats": texts(o)} for o in options]
        out[roots[by_hash[root]["id"].rstrip("_")]] = {"start": root, "nodes": dict(sorted(nodes.items(), key=lambda kv: int(kv[0])))}
    return dict(sorted(out.items()))


def main() -> int:
    with httpx.Client(timeout=120.0, follow_redirects=True) as client:
        def get(path: str) -> Any:
            response = client.get(f"{SOURCE}/{path}.min.json")
            response.raise_for_status()
            return response.json()

        table = [entry for name in STAT_FILES for entry in get(f"stat_translations/{name}")]
        problems: list[str] = []
        data = {tree: build(get(f"passive_skill_trees/{file}"), roots, table, problems) for tree, (file, roots) in ROOTS.items()}
        waystones = waystone_mods(get("mods"))
    for tree, (_file, roots) in ROOTS.items():
        if set(data[tree]) != set(roots.values()):
            print(f"Branches of the {tree} tree changed: {sorted(data[tree])}", file=sys.stderr)
            return 1
    if len(waystones) < 20:
        print(f"Only {len(waystones)} waystone mods found: the export changed", file=sys.stderr)
        return 1
    for problem in problems:
        print(problem, file=sys.stderr)
    WAYSTONE_PATH.write_text(json.dumps(waystones, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{WAYSTONE_PATH.name}: {len(waystones)}")
    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    print(f"{DATA_PATH.name}: " + ", ".join(f"{t}/{b} {len(v['nodes'])}" for t, bs in data.items() for b, v in bs.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
