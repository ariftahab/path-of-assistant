"""The game's internal item and stat ids in the words the game shows, from the installed PoB2.

Maxroll guides name things by id: ``.../FourBodyStr15`` is an Abyssal Cuirass, ``base_maximum_life: 40``
is "+40 to maximum Life". What PoB2 can't tell (or without PoB2) comes back empty, never as a code.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from app import pob_data
from app.passive_tree import get_passive_tree
from app.pob_tree import LuaTableParser

logger = logging.getLogger(__name__)

_BASE_RE = re.compile(r'itemBases\["([^"]+)"\]\s*=\s*\{\s*name\s*=\s*"([^"]+)"')
_UNIQUE_RE = re.compile(r"\[\[\s*\n(.*?)\]\]", re.S)
_PLACEHOLDER_RE = re.compile(r"\{(\d?)(?::([+-]?)d)?\}")
_NUMBER_RE = re.compile(r"[+-]?(?:\(-?[\d.]+--?[\d.]+\)|\d+(?:\.\d+)?)")

# How PoB2 (Modules/StatDescriber.lua) turns a stored value into the one shown
_RULES: dict[str, Callable[[float], float]] = {
    "negate": lambda v: -v,
    "double": lambda v: v * 2,
    "divide_by_ten_1dp_if_required": lambda v: round(v / 10, 1),
    "divide_by_one_hundred": lambda v: v / 100,
    "divide_by_one_hundred_2dp": lambda v: round(v / 100, 2),
    "divide_by_one_hundred_2dp_if_required": lambda v: round(v / 100, 2),
    "divide_by_one_thousand": lambda v: v / 1000,
    "per_minute_to_per_second": lambda v: v // 6 / 10,
    "per_minute_to_per_second_0dp": lambda v: round(v / 60),
    "per_minute_to_per_second_1dp": lambda v: round(v / 60, 1),
    "per_minute_to_per_second_2dp": lambda v: round(v / 60, 2),
    "per_minute_to_per_second_2dp_if_required": lambda v: round(v / 60, 2),
    "milliseconds_to_seconds": lambda v: v / 1000,
    "milliseconds_to_seconds_0dp": lambda v: round(v / 1000),
    "milliseconds_to_seconds_1dp": lambda v: round(v / 1000, 1),
    "milliseconds_to_seconds_2dp": lambda v: round(v / 1000, 2),
    "milliseconds_to_seconds_2dp_if_required": lambda v: round(v / 1000, 2),
}
_NO_CHANGE = {"reminderstring", "canonical_line", "canonical_stat"}

# Maxroll's own totals and filters, which the game has no line for
_MAXROLL_GOALS = {
    "pseudo.pseudo_total_resistance": "Resistances",
    "pseudo.pseudo_total_elemental_resistance": "Elemental Resistances",
    "pseudo.pseudo_total_all_elemental_resistances": "Elemental Resistances",
    "pseudo.pseudo_total_chaos_resistance": "Chaos Resistance",
    "pseudo.pseudo_total_attributes": "Attributes",
    "pseudo.pseudo_total_strength": "Strength",
    "pseudo.pseudo_total_dexterity": "Dexterity",
    "pseudo.pseudo_total_intelligence": "Intelligence",
    "pseudo.pseudo_total_life": "maximum Life",
    "pseudo.pseudo_total_mana": "maximum Mana",
    "pseudo.pseudo_increased_energy_shield": "% increased Energy Shield",
    "filters.armour_filters.ar": "Armour",
    "filters.armour_filters.ev": "Evasion Rating",
    "filters.armour_filters.es": "Energy Shield",
    "filters.weapon_filters.crit": "Critical Hit Chance",
    "filters.weapon_filters.pdps": "Physical Damage",
    "filters.weapon_filters.edps": "Elemental Damage",
}


def _load() -> dict[str, dict]:
    data: dict[str, dict] = {"bases": {}, "uniques": {}, "stats": {}}
    install = pob_data.find_pob2_install()
    if install is None:
        return data
    try:
        for file in sorted((install / "Data" / "Bases").glob("*.lua")):
            data["bases"].update(_BASE_RE.findall(_read(file)))
        for file in sorted((install / "Data" / "Uniques").glob("*.lua")):
            for block in _UNIQUE_RE.findall(_read(file)):
                lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
                if len(lines) > 2:
                    data["uniques"].setdefault(lines[1], []).append((lines[0], {_shape(ln) for ln in lines[2:]}))
        data["stats"] = LuaTableParser(_read(install / "Data" / "StatDescriptions" / "stat_descriptions.lua")).parse()
    except Exception as exc:  # whatever PoB2's files look like, a guide must still load
        logger.warning("Can't read all item texts of PoB2: %s: %s", type(exc).__name__, exc)
    return data


def _read(file: Path) -> str:
    return file.read_text(encoding="utf-8", errors="replace")


_texts = pob_data.FollowsPob2(_load)
cache_clear = _texts.cache_clear


def base_name(path: str) -> str:
    """'Metadata/Items/Amulets/FourAmulet4' -> 'Jade Amulet'."""
    return _texts.get()["bases"].get(path, "")


def _shape(line: str) -> str:
    """A mod without its rolls, so that '(6-10)% increased Life' and '8% increased Life' are the same."""
    return _NUMBER_RE.sub("#", re.sub(r"\{[^}]*\}", "", line)).strip().lower()


def unique_name(base: str, lines: list[str]) -> str:
    """The unique on this base that has most of these mods; "" when two fit equally well."""
    shapes = {_shape(line) for line in lines}
    fits = Counter({name: len(shapes & mods) for name, mods in _texts.get()["uniques"].get(base, [])}).most_common(2)
    if not fits or fits[0][1] * 2 < max(len(shapes), 1) or (len(fits) > 1 and fits[1][1] == fits[0][1]):
        return ""
    return fits[0][0]


def _at(table: Any, index: int) -> Any:
    """table[index] in Lua: the parser makes a list of a plain sequence and a dict of a mixed table."""
    if isinstance(table, list):
        return table[index - 1] if 0 < index <= len(table) else None
    return table.get(index, table.get(str(index))) if isinstance(table, dict) else None


def _describer(stat: str) -> tuple[list[str], list[dict[str, Any]]] | None:
    stats = _texts.get()["stats"]
    number = stats.get(stat) if isinstance(stats, dict) else None
    entry = _at(stats, number) if isinstance(number, int) else None
    variants = _at(entry, 1)
    return (entry["stats"], variants) if variants else None


def _in_limits(variant: dict[str, Any], values: list[float]) -> bool:
    for i, value in enumerate(values, 1):
        low, high = _at(_at(variant["limit"], i), 1), _at(_at(variant["limit"], i), 2)
        if low == "!":  # anything but this value
            if value == high:
                return False
        elif (isinstance(low, (int, float)) and value < low) or (isinstance(high, (int, float)) and value > high):
            return False
    return True


def _passive_name(value: float) -> str:
    node = get_passive_tree().nodes.get(str(int(value) % 65536))
    return (node or {}).get("name") or ""


def _shown_values(variant: dict[str, Any], values: list[float]) -> list[float | str] | None:
    """The values after PoB2's rules, or None when we don't know a rule."""
    shown: list[float | str] = list(values)
    i = 1
    while rule := _at(variant, i):
        i += 1
        kind = rule["k"]
        if kind in _NO_CHANGE:
            continue
        at = rule["v"] - 1
        if kind == "passive_hash":
            shown[at] = _passive_name(values[at])
            if not shown[at]:
                return None
        elif kind in _RULES:
            shown[at] = _RULES[kind](shown[at])
        else:
            return None
    return shown


def _line(stats: list[str], variants: list[dict[str, Any]], given: dict[str, Any]) -> str:
    values = [given.get(s) or 0 for s in stats]
    variant = next((v for v in variants if _in_limits(v, values)), None)
    shown = _shown_values(variant, values) if variant else None
    if shown is None:
        return ""

    def put(match: re.Match[str]) -> str:
        value = shown[int(match[1] or 0)]
        return value if isinstance(value, str) else f"{value:{match[2] or ''}g}"

    return _one_line(_PLACEHOLDER_RE.sub(put, variant["text"]))


def _one_line(text: str) -> str:
    # [Tag|shown text] is a link in the game's texts
    text = re.sub(r"\[(?:[^\]|]*\|)?([^\]]*)\]", r"\1", text)
    return " ".join(text.replace("\\n", " ").replace("%%", "%").split())


def stat_lines(stats: dict[str, Any]) -> dict[str, str]:
    """{mod: 'the line on the item'}; stats of one mod, such as a lowest and highest roll, share a line."""
    given = {s: v for s, v in stats.items() if isinstance(v, (int, float)) and v}
    lines: dict[str, str] = {}
    for stat in given:
        found = _describer(stat)
        if found and found[0][0] not in lines:
            line = _line(*found, given)
            if line:
                lines[found[0][0]] = line
    return lines


def stat_goal(stat: str) -> tuple[str, str] | None:
    """(mod, the stat without a number): 'maximum Life', '% increased Attack Speed'."""
    if stat in _MAXROLL_GOALS:
        return stat, _MAXROLL_GOALS[stat]
    found = _describer(stat)
    if not found:
        return None
    stats, variants = found
    # The wording of an ordinary roll, not that of a special value such as "No Physical Damage"
    alone = [10 if s == stat else 0 for s in stats]
    variant = next((v for v in variants if _in_limits(v, alone)), variants[0])
    if (_at(variant, 1) or {}).get("k") == "passive_hash":  # says nothing without its value
        return None
    text = _PLACEHOLDER_RE.sub("#", variant["text"])
    text = re.sub(r"^\+?#%? to (?=\S)", "", text)
    text = re.sub(r"\+?#( to #)?(?=\s)\s*|\+?#", "", text)
    return stats[0], _one_line(text)
