"""Plans for the Atlas trees and the Genesis Tree (data/endgame_trees.json).

PoB2 has neither of them, and they do not change the character's numbers. What a player needs is which
passives do what they want and the cheapest connected way there. The points the player ticked on the map
are kept in the settings file, because the chat's tool runs as a process of its own.
"""

from __future__ import annotations

import json
import re
from collections import deque
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.item_text_table import PassiveLocalizationTable, load_passive_table
from app.tools import trade_price

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "endgame_trees.json"
TEXT_PATH = DATA_PATH.with_name("endgame_text.json")
PROGRESS_KEY = "endgame_trees"
BRANCHES = {
    "atlas": {
        "core": "every map: biomes, map content, bosses, tablets and waystones",
        "breach": "Breach: Wombgifts, Hiveblood, Hives", "delirium": "Delirium: mirrors, fog, emotions",
        "ritual": "Ritual: Tribute and Favours", "expedition": "Expedition: explosives, Remnants, Logbooks",
        "abyss": "Abyss: pits, Depths, desecration", "incursion": "Vaal Temple: rooms, beacons, crystals",
    },
    "genesis": {
        "amulet": "Ornate Wombgift", "ring": "Signet Wombgift", "belt": "Banded Wombgift", "currency": "Lavish Wombgift",
        "breachstone": "Revelatory Wombgift",
    },
}
_NOTES = {
    "atlas": "Each branch has points of its own: a point of one cannot be spent in another.",
    "genesis": (
        "A Wombgift grows into the item type of its branch and uses up Hiveblood. The passives of that branch decide what is born, "
        "so set them before growing one. The Womb the gift goes into is the first passive and is counted in the points. 'Cannot' passives remove results and leave more room for the wanted ones."
    ),
}
_BREACH_NOTE = " Wombgifts grow on the Genesis Tree into: " + ", ".join(
    f"{gift.split()[0]}: {item}" for item, gift in BRANCHES["genesis"].items()
) + ". Breeding Program has no option for Revelatory."
_SOURCE = "Path of Exile 2 game files"
# English names of what the game's windows have no text for in every language; None is drawn as "all maps"
_TITLES = {
    "atlas": "Atlas Passive Tree", "genesis": "The Genesis Tree", "core": None, "breach": "Breach", "delirium": "Delirium",
    "ritual": "Ritual", "expedition": "Expedition", "abyss": "Abyss", "incursion": "Vaal Temple", "amulet": "Amulet",
    "ring": "Ring", "belt": "Belt", "currency": "Currency", "breachstone": "Breachstone",
}


@lru_cache(maxsize=1)
def _data() -> dict[str, Any]:
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _official_text(lang: str) -> tuple[dict[str, str], PassiveLocalizationTable] | None:
    """The game's own names of the branches, and its texts for the passives. None for English."""
    passives = load_passive_table(lang)
    if passives is None:
        return None
    raw = json.loads(TEXT_PATH.read_text(encoding="utf-8")).get(lang) or {}
    return raw.get("labels") or {}, PassiveLocalizationTable(names={}, stats=raw.get("stats") or [], fallback=passives)


def _local_name(name: str, lang: str | None) -> str | None:
    table = load_passive_table(lang or "")
    local = table.localize_name(name) if table and name else None
    return local if local != name else None


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[^\W_]+", text.lower())}


def _text(node: dict[str, Any]) -> str:
    options = [line for option in node.get("choose_one", []) for line in (option["name"], *option["stats"])]
    return " ".join([node["name"], *node["stats"], *options])


def _ways(nodes: dict[str, Any], sources: set[str]) -> dict[str, list[str]]:
    """Shortest way to every node from any of ``sources``, without the source itself."""
    ways: dict[str, list[str]] = {source: [] for source in sources}
    todo = deque(sorted(sources))
    while todo:
        at = todo.popleft()
        for other in map(str, nodes[at]["links"]):
            if other in nodes and other not in ways:
                ways[other] = [*ways[at], other]
                todo.append(other)
    return ways


def _overview(tree: str) -> list[dict[str, Any]]:
    return [
        {"branch": name, "about": BRANCHES[tree][name], "points_in_branch": _size(branch["nodes"])}
        for name, branch in _data()[tree].items()
    ]


def _size(nodes: dict[str, Any]) -> int:
    return sum(not node.get("free") for node in nodes.values()) - 1  # the start costs nothing


def _shown(number: str, node: dict[str, Any], lang: str | None) -> dict[str, Any]:
    row: dict[str, Any] = {"id": int(number), "name": node["name"], "kind": node["kind"], "stats": node["stats"]}
    if local := _local_name(node["name"], lang):
        row["local_name"] = local
    if node.get("choose_one"):
        row["choose_one"] = [
            {**option, **({"local_name": local} if (local := _local_name(option["name"], lang)) else {})}
            for option in node["choose_one"]
        ]
    return row


def _wanted(nodes: dict[str, Any], wish: str, start: str, lang: str | None) -> list[str]:
    """The passives a wish means: the one with that name, else all whose text has every word of it."""
    name = wish.strip().lower()
    named = [n for n, node in nodes.items() if name in (node["name"].lower(), (_local_name(node["name"], lang) or "").lower())]
    if any(nodes[n]["kind"] != "small" for n in named):
        return named
    words = _words(wish)
    return [n for n, node in nodes.items() if n != start and words and words <= _words(_text(node))]


def _connected(nodes: dict[str, Any], start: str, ids: list[Any]) -> list[str]:
    """Those of ``ids`` that hang together with the start, in an order in which they can be taken."""
    wanted = {str(i) for i in ids} & {n for n, node in nodes.items() if not node.get("free")}
    order, todo = [start], deque([start])
    while todo:
        for other in map(str, nodes[todo.popleft()]["links"]):
            if other in wanted and other not in order:
                order.append(other)
                todo.append(other)
    return order[1:]


def progress(tree: str, branch: str) -> dict[str, Any]:
    """{"taken": ids the player ticked on the map, "points": points left to spend or None}"""
    try:
        saved = json.loads(trade_price.SETTINGS_FILE.read_text(encoding="utf-8")).get(PROGRESS_KEY) or {}
        saved = saved.get(f"{tree}/{branch}") or {}
    except (OSError, ValueError, AttributeError):
        saved = {}
    points = saved.get("points")
    return {"taken": list(saved.get("taken") or []), "points": points if isinstance(points, int) else None}


def save_progress(tree: str, branch: str, taken: list[int], points: int | None) -> dict[str, Any]:
    from app.app_settings import save_setting

    data = _data()[tree][branch]
    row = {"taken": [int(n) for n in _connected(data["nodes"], str(data["start"]), taken)], "points": points}
    try:
        saved = json.loads(trade_price.SETTINGS_FILE.read_text(encoding="utf-8")).get(PROGRESS_KEY)
    except (OSError, ValueError):
        saved = None
    save_setting(PROGRESS_KEY, {**(saved if isinstance(saved, dict) else {}), f"{tree}/{branch}": row})
    return row


def tree_map(lang: str = "en") -> dict[str, Any]:
    """Both trees to draw: places, connections and texts in the game's own words, plus the player's points."""
    labels, table = _official_text(lang) or ({}, None)

    def stats(lines: list[str]) -> list[str]:
        return [table.localize_stat(line) for line in lines] if table else lines

    out: dict[str, Any] = {}
    for tree, branches in BRANCHES.items():
        rows = []
        for branch in branches:
            data = _data()[tree][branch]
            nodes = []
            for number, node in data["nodes"].items():
                row = {
                    "id": int(number), "x": node["x"], "y": node["y"], "kind": node["kind"], "name": node["name"],
                    "local_name": _local_name(node["name"], lang), "stats": stats(node["stats"]), "stats_en": node["stats"],
                    "choose_one": [
                        {"name": _local_name(o["name"], lang) or o["name"], "stats": stats(o["stats"])}
                        for o in node.get("choose_one", [])
                    ],
                }
                if node.get("free"):
                    row["free"] = True
                nodes.append(row)
            links = sorted({(min(int(a), b), max(int(a), b)) for a, node in data["nodes"].items() for b in node["links"]})
            rows.append({
                "branch": branch, "title": labels.get(branch) or _TITLES.get(branch), "start": data["start"],
                "nodes": nodes, "links": links, **progress(tree, branch),
            })
        out[tree] = {"title": labels.get(tree) or _TITLES[tree], "branches": rows}
    return out


def plan_tree(
    tree: str,
    branch: str | None = None,
    wants: list[str] | None = None,
    points: int | None = None,
    taken: list[int] | None = None,
    lang: str | None = None,
) -> dict[str, Any]:
    """The branches of a tree; the notables of one branch; or the cheapest connected points for ``wants``.

    ``taken`` are the ids of the passives the player has already; ``lang`` adds the game's own names in it.
    """
    if tree not in BRANCHES:
        return {"ok": False, "error": "unknown_tree", "trees": list(BRANCHES)}
    if not branch or branch not in BRANCHES[tree]:
        out: dict[str, Any] = {"ok": not branch, "tree": tree, "source": _SOURCE, "branches": _overview(tree), "note": _NOTES[tree]}
        if branch:
            out["error"] = "unknown_branch"
        return out
    data = _data()[tree][branch]
    nodes, start = data["nodes"], str(data["start"])
    out = {
        "ok": True, "tree": tree, "branch": branch, "about": BRANCHES[tree][branch], "start": int(start),
        "points_in_branch": _size(nodes), "source": _SOURCE,
        "note": _NOTES[tree] + (_BREACH_NOTE if (tree, branch) == ("atlas", "breach") else ""),
    }
    had = _connected(nodes, start, taken or [])
    if had:
        out["already_taken"] = len(had)
        out["already_taken_notables"] = [nodes[n]["name"] for n in had if nodes[n]["kind"] != "small"]
    if not wants:
        ways = _ways(nodes, {start, *had})
        out["notables"] = sorted(
            (
                {**_shown(n, node, lang), "points_from_start": len(ways[n])}
                for n, node in nodes.items() if node["kind"] != "small" and n != start and n not in had
            ),
            key=lambda row: (row["points_from_start"], row["name"]),
        )
        return out

    # One wish after the other joins the points already taken by the shortest way, the nearest first.
    # ponytail: greedy, so a plan of many wishes can be a point or two above the true minimum (Steiner tree)
    targets: dict[str, list[str]] = {}
    out["not_found"] = []
    for wish in wants:
        found = _wanted(nodes, wish, start, lang)
        if not found:
            out["not_found"].append(wish)
        for n in found:
            if nodes[n].get("free"):
                out.setdefault("free", []).append(nodes[n]["name"])
            elif n in had:
                out.setdefault("have_already", []).append(nodes[n]["name"])
            else:
                targets.setdefault(n, []).append(wish)
    have = [start, *had]
    order: list[str] = []
    while True:
        ways = _ways(nodes, {*have, *order})
        # Notables before the small passives with the same words, then the nearest
        rest = [n for n in targets if n not in order and (points is None or len(order) + len(ways[n]) <= points)]
        if not rest:
            break
        nearest = min(rest, key=lambda n: (len(ways[n]) / (1 if nodes[n]["kind"] == "small" else 2), int(n)))
        order += ways[nearest]
    out["take_in_this_order"] = [
        {**_shown(n, nodes[n], lang), "next_to": nodes[n]["links"], **({"for": targets[n]} if n in targets else {"on_the_way": True})}
        for n in order
    ]
    out["points"] = len(order)
    if missed := [n for n in targets if n not in order]:
        out["out_of_points"] = sorted({nodes[n]["name"] for n in missed})
    return out


def plan_for_player(tree: str, branch: str | None, wants: list[str] | None, points: int | None) -> dict[str, Any]:
    """``plan_tree`` from the points the player ticked on the map, with the names of the app's language."""
    from app.app_settings import ui_language

    saved = progress(tree, branch or "")
    if points is None:
        points = saved["points"]
    out = plan_tree(tree, branch, wants, points, saved["taken"], ui_language())
    if out["ok"] and branch and points is not None:
        out["points_available"] = points
    return out
