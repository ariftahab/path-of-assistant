"""Item Analyzer: rate equipped items against the poe-vault Totems Shaman guide.

Ported from the standalone PoB Item Analyzer. The PoB2 headless worker provides the
snapshot numbers and the stat change from removing each equipped item (``poa_audit``);
this module turns that into ratings, upgrade advice and parsed item details.
"""
from __future__ import annotations

import datetime
import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.item_analyzer_target import _clean_inline, selected_stage, weapon_slot_role
from app.pob_engine import find_pob2_install
from app.weapon_dps import load_weapon_bases

ENDGAME_GUIDE_PATH = Path(__file__).resolve().parents[1] / "data" / "item_analyzer_endgame.json"
GENERAL_GUIDE_PATH = Path(__file__).resolve().parents[1] / "data" / "item_analyzer_general_guide.json"

ORDER = [
    "Weapon 1", "Weapon 2", "Weapon 1 Swap", "Weapon 2 Swap", "Helmet", "Body Armour",
    "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt", "Flask 1", "Flask 2",
    "Charm 1", "Charm 2", "Charm 3",
]
RATING_ORDER = ["Excellent", "Good", "OK", "Weak", "Very weak", "Not active"]


def _resistance_penalty(loaded_build: dict[str, Any] | None) -> float:
    """The PoB2 config resistance penalty (a negative percentage); -60 when unknown."""
    config = (loaded_build or {}).get("pob_config") or {}
    raw = config.get("resistance_penalty")
    if raw is None:
        raw = (config.get("inputs") or {}).get("resistancePenalty")
    try:
        return float(str(raw).replace("%", "").strip()) if raw not in (None, "") else -60.0
    except (TypeError, ValueError):
        return -60.0


def parse_mods(raw: str) -> dict[str, Any]:
    raw = raw or ""
    life = sum(int(x) for x in re.findall(r"\+(\d+) to maximum Life", raw))
    mana = sum(int(x) for x in re.findall(r"\+(\d+) to maximum Mana", raw))
    regen = sum(int(x) for x in re.findall(r"(\d+)% increased Mana Regeneration Rate", raw))
    res = {"Fire": 0, "Cold": 0, "Lightning": 0}
    for m in re.finditer(r"\+(\d+)% to (Fire|Cold|Lightning) Resistance", raw):
        res[m.group(2)] += int(m.group(1))
    all_res = sum(int(x) for x in re.findall(r"\+(\d+)% to all Elemental Resistances", raw))
    for k in res:
        res[k] += all_res
    spell_levels = [int(x) for x in re.findall(r"\+(\d+) to Level of all [A-Za-z ]*Spell Skills", raw)]
    more_spell = sum(int(x) for x in re.findall(r"(\d+)% more Spell Damage", raw))
    extra = [(int(a), b) for a, b in re.findall(r"Gain (\d+)% of Damage as Extra ([A-Za-z]+) Damage", raw)]
    cast_speed = sum(int(x) for x in re.findall(r"(\d+)% increased Cast Speed", raw))
    attack_speed = sum(int(x) for x in re.findall(r"(\d+)% increased Attack Speed", raw))
    move_speed = sum(int(x) for x in re.findall(r"(\d+)% increased Movement Speed", raw))
    physical_pct = sum(int(x) for x in re.findall(r"(\d+)% increased Physical Damage", raw))
    spell_pct = sum(int(x) for x in re.findall(r"(\d+)% increased Spell Damage", raw))
    es_flat = sum(int(x) for x in re.findall(r"\+(\d+) to maximum Energy Shield", raw))
    spirit = sum(int(x) for x in re.findall(r"\+(\d+) to Spirit", raw))
    charm_slots = 0
    m_slots = re.search(r"Charm Slots:\s*(\d+)", raw) or re.search(r"Has (\d+) Charm Slots", raw)
    if m_slots:
        charm_slots = int(m_slots.group(1))
    rarity = ""
    m = re.search(r"^Rarity: (\w+)", raw, re.M)
    if m:
        rarity = m.group(1)
    return {
        "life": life, "mana": mana, "regen": regen, "res": res, "all_res": all_res,
        "spell_levels": sum(spell_levels), "more_spell": more_spell, "extra": extra,
        "cast_speed": cast_speed, "attack_speed": attack_speed, "move_speed": move_speed,
        "physical_pct": physical_pct, "spell_pct": spell_pct, "energy_shield": es_flat,
        "spirit": spirit, "rarity": rarity, "charm2": "Has 2 Charm Slots" in raw,
        "charm_slots": charm_slots,
    }


def slot_kind(slot: str) -> str:
    if "Swap" in slot:
        return "swap"
    if slot == "Weapon 2":
        return "offhand_weapon"
    if slot.startswith("Weapon"):
        return "weapon"
    if slot.startswith("Flask"):
        return "flask"
    if slot.startswith("Charm"):
        return "charm"
    names = {
        "Helmet": "helmet", "Body Armour": "body", "Gloves": "gloves", "Boots": "boots",
        "Belt": "belt", "Amulet": "amulet", "Ring 1": "ring", "Ring 2": "ring", "Ring 3": "ring",
    }
    return names.get(slot, "other")


def _looks_like_offhand(base: str) -> bool:
    low = (base or "").lower()
    return any(k in low for k in ("shield", "focus", "quiver", "buckler", "targe", "okluk", "kalkan", "odak"))


def collect_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for s in data.get("slots", []):
        if (s.get("selItemId") or 0) == 0 or not s.get("itemName"):
            continue
        rem = s.get("remove") or {}
        deltas = rem.get("deltas") if isinstance(rem, dict) else None
        if not isinstance(deltas, dict):
            deltas = {}
        slot = s.get("slotName", "")
        base = s.get("baseName", "")
        kind = slot_kind(slot)
        if kind == "offhand_weapon":
            kind = "offhand" if _looks_like_offhand(base) else "weapon"
        elif slot.startswith("Swap") or kind == "swap":
            base = s.get("baseName", "")
        mods = parse_mods(s.get("raw"))
        items.append({
            "slot": slot,
            "kind": kind,
            "name": s.get("itemName", ""),
            "base": base,
            "rarity": s.get("rarity", ""),
            "ilvl": s.get("itemLevel"),
            "raw": s.get("raw") or "",
            "mods": mods,
            "deltas": deltas,
        })
    return items


def weakness_flags(item: dict[str, Any], archetypes: set[str] | None = None, has_sacred_flow: bool = False) -> list[tuple[str, int]]:
    """Fallback slot checks when a slot has no target priorities. Weight 0 = optional advice only."""
    flags: list[tuple[str, int]] = []
    kind = item["kind"]
    m = item["mods"]
    archetypes = archetypes or set()
    if kind == "weapon":
        raw = item.get("raw") or ""
        raw_low = raw.lower()
        looks_spell = (
            m["spell_levels"] > 0 or m["more_spell"] > 0 or m["spell_pct"] > 0
            or "spell damage" in raw_low or "spell skills" in raw_low
        )
        attack_weapon = ("attack" in archetypes and not looks_spell) or (
            "spell" not in archetypes and (m["physical_pct"] > 0 or "physical damage" in raw_low)
        )
        if attack_weapon:
            has_phys = bool(re.search(r"Physical Damage|Adds .* Physical", raw, re.I))
            if not has_phys:
                flags.append(("no Physical / added weapon damage", 2))
            if m["physical_pct"] <= 0:
                flags.append(("no % increased Physical Damage", 1))
            if m["attack_speed"] <= 0:
                flags.append(("no Attack Speed", 1))
        else:
            if m["spell_levels"] <= 0:
                flags.append(("no +Spell Skill Levels", 2))
            if m["more_spell"] <= 0 and m["spell_pct"] <= 0:
                flags.append(("no Spell Damage", 2))
            if not m["extra"]:
                flags.append(("no Damage as Extra", 1))
            if m["cast_speed"] <= 0:
                flags.append(("no Cast Speed", 0))
            if m["regen"] <= 0:
                flags.append(("no Mana Regeneration", 0))
    elif kind == "flask":
        raw = item["raw"]
        if m["rarity"] == "NORMAL":
            flags.append(("normal flask: no affixes", 2))
        else:
            if "Recovered" not in raw and "Recovery rate" not in raw:
                flags.append(("no increased recovery", 1))
            if "Charges gained" not in raw and "reduced Charges per use" not in raw:
                flags.append(("no charges-gained suffix", 1))
    elif kind in ("helmet", "body", "gloves", "boots", "belt", "amulet", "ring", "charm"):
        if kind != "charm":
            if m["life"] <= 0 and m["energy_shield"] <= 0:
                flags.append(("no Life or Energy Shield", 2))
            elif m["life"] > 0 and m["life"] < 20:
                flags.append(("low +maximum Life (%d)" % m["life"], 1))
            total_res = sum(m["res"].values())
            if total_res <= 0:
                flags.append(("no elemental resistances", 2))
            elif total_res < 20:
                flags.append(("low elemental resistances (%d total)" % total_res, 1))
            if kind == "boots" and m["move_speed"] < 15:
                flags.append(("low movement speed (%d%%)" % m["move_speed"], 1))
            if kind == "belt" and has_sacred_flow and not m["charm2"]:
                flags.append(("missing 2-Charm-Slot implicit (Sacred Flow)", 5))
    return flags


def res_totals(base: dict[str, Any], penalty: float = -60.0) -> dict[str, float]:
    """Gear + ascendancy totals before the PoB2 resistance penalty."""
    offset = -float(penalty)
    return {
        "Fire": (base.get("FireResist", 0) or 0) + offset,
        "Cold": (base.get("ColdResist", 0) or 0) + offset,
        "Lightning": (base.get("LightningResist", 0) or 0) + offset,
    }


def _rating_rank(rating: str) -> int:
    try:
        return RATING_ORDER.index(rating)
    except ValueError:
        return len(RATING_ORDER) - 1


def _cap_rating(rating: str, cap: str) -> str:
    """The rating cannot be better than ``cap``; a worse rating is kept."""
    if rating == "Not active":
        return rating
    return RATING_ORDER[max(_rating_rank(rating), _rating_rank(cap))]


def _fallback_rating(item: dict[str, Any], base: dict[str, Any], archetypes: set[str], has_sacred_flow: bool) -> str:
    kind = item["kind"]
    m = item["mods"]
    if kind == "swap":
        return "Not active"
    if kind == "flask":
        raw = item["raw"]
        if m["rarity"] == "NORMAL":
            return "Weak"
        prefix_ok = "Recovered" in raw or "Recovery rate" in raw
        suffix_good = "Charges gained" in raw
        suffix_alt = "reduced Charges per use" in raw
        if prefix_ok and suffix_good:
            return "Excellent"
        if prefix_ok and suffix_alt:
            return "Good"
        return "OK"
    flags = weakness_flags(item, archetypes, has_sacred_flow)
    score = sum(w for _, w in flags if w > 0)
    if score == 0:
        return "Excellent"
    if score <= 2:
        return "Good"
    if score <= 3:
        return "OK"
    if score <= 5:
        return "Weak"
    return "Very weak"


_STOP_WORDS = {
    "increased", "maximum", "flat", "generic", "rare", "base", "all", "the", "and", "or", "to",
    "of", "with", "for", "on", "in", "from", "your", "you", "a", "an", "optional", "adds", "add",
    "more", "also", "applies", "items", "found", "skill", "skills", "damage", "resistance",
    "resistances", "attack", "attacks", "spell", "spells", "melee", "projectile", "minion",
    "trap", "armour", "armor", "energy", "shield", "life", "mana", "speed", "rating", "levels",
    "level", "amount", "recovery", "rate", "charges", "charge", "gained", "per", "use",
}


def _detail_mod_text(det: dict[str, Any]) -> str:
    return "\n".join([*(det.get("implicits") or []), *(det.get("explicits") or [])])


def _raw_sum(raw: str, pattern: str) -> float:
    return sum(float(x) for x in re.findall(pattern, raw, re.I))


def _target_number(text: str) -> float | None:
    nums = re.findall(r"(?<![A-Za-z])\d+(?:\.\d+)?", text.replace(",", ""))
    return float(nums[0]) if nums else None


def _compare_actual(actual: float, target: float | None) -> str:
    if actual <= 0.0001:
        return "missing"
    if target is None:
        return "met"
    if actual >= float(target) - 0.05:
        return "met"
    return "partial"


def _skill_level_total(raw: str, wanted: str) -> float:
    wanted_tokens = set(re.findall(r"[a-z]+", wanted.lower()))
    total = 0.0
    for line in raw.splitlines():
        mm = re.search(r"\+(\d+) to Level of all ([A-Za-z ]+) Skills", line, re.I)
        if not mm:
            continue
        line_tokens = set(re.findall(r"[a-z]+", mm.group(2).lower()))
        if wanted_tokens <= line_tokens:
            total += float(mm.group(1))
        elif "spell" in wanted_tokens and line_tokens == {"spell"}:
            total += float(mm.group(1))
        elif not wanted_tokens and line_tokens:
            total += float(mm.group(1))
    return total


def _actual_resistances(raw: str, m: dict[str, Any]) -> dict[str, float]:
    return {
        "Fire": float(m["res"]["Fire"]),
        "Cold": float(m["res"]["Cold"]),
        "Lightning": float(m["res"]["Lightning"]),
        "Chaos": _raw_sum(raw, r"\+(\d+)% to Chaos Resistance"),
    }


def _item_is_offhand(item: dict[str, Any]) -> bool:
    return item.get("kind") == "offhand" or _looks_like_offhand(item.get("base", "")) or _looks_like_offhand(item.get("name", ""))


def _match_clause(clause: str, item: dict[str, Any], det: dict[str, Any]) -> str:
    low = re.sub(r"\(optional\)?\)?", "", clause.lower(), flags=re.I)
    low = re.sub(r"\s+", " ", low).strip().rstrip(".)/ ").strip()
    if not low:
        return "info"
    raw = item.get("raw") or ""
    m = item["mods"]
    target = _target_number(low)
    kind = item["kind"]

    if "charm slot" in low or "charm slots" in low:
        if "has" in low or re.search(r"\b2\s+charm", low):
            actual = float(m.get("charm_slots") or 0)
            return _compare_actual(actual, target or 2.0)
        extra = _raw_sum(raw, r"\+(\d+) Charm Slot")
        return _compare_actual(extra or float(m.get("charm_slots") or 0), target or 1.0)

    lm = re.search(r"level of (?:all )?(.+?) skills", low)
    if lm or "skill levels" in low:
        actual = _skill_level_total(raw, lm.group(1) if lm else "spell")
        return _compare_actual(actual, target)

    if "damage as extra" in low or ("extra" in low and "damage" in low):
        elems = [e for e in ("fire", "cold", "lightning", "chaos", "physical") if e in low]
        total = 0.0
        for amount, elem in re.findall(r"Gain (\d+)% of Damage as Extra ([A-Za-z]+) Damage", raw, re.I):
            if not elems or elem.lower() in elems:
                total += float(amount)
        return _compare_actual(total, target)

    if "resist" in low:
        vals = _actual_resistances(raw, m)
        elems = [e for e in ("Fire", "Cold", "Lightning", "Chaos") if e.lower() in low]
        if not elems and ("all elemental" in low or "elemental resist" in low):
            elems = ["Fire", "Cold", "Lightning"]
        if not elems:
            return _compare_actual(sum(vals.values()), target)
        statuses = [_compare_actual(vals[e], target if len(elems) == 1 else None) for e in elems]
        if all(s == "met" for s in statuses):
            return "met"
        if any(s in ("met", "partial") for s in statuses):
            return "partial" if any(s in ("partial", "missing") for s in statuses) else "met"
        return "missing"

    if kind == "flask" or any(k in low for k in (
        "charges gained", "amount recovered", "recovery rate", "recovered", "reduced charges",
        "flask charges", "charm charges", "maximum charges",
    )):
        if "charm charges" in low:
            return _compare_actual(_raw_sum(raw, r"(\d+)% increased Charm Charges gained"), target)
        if "reduced charges per use" in low:
            return _compare_actual(_raw_sum(raw, r"(\d+)% reduced Charges per use"), target)
        if ("charges" in low and "gain" in low) or "charges gained" in low:
            return _compare_actual(_raw_sum(raw, r"(\d+)% increased Charges gained"), target)
        if "amount recovered" in low:
            return _compare_actual(_raw_sum(raw, r"(\d+)% increased Amount Recovered"), target)
        if "maximum charges" in low:
            return _compare_actual(_raw_sum(raw, r"(\d+)% increased Maximum Charges"), target)
        if "recovery" in low or "recovered" in low:
            actual = _raw_sum(raw, r"(\d+)% increased (?:Amount Recovered|Recovery rate)")
            if not actual and "recovered" in raw.lower():
                actual = 1.0
            return _compare_actual(actual, target)
        if "flask" in low and "charge" in low:
            actual = _raw_sum(raw, r"(\d+)% increased (?:Maximum )?Charges") + _raw_sum(
                raw, r"(\d+)% (?:reduced Charges per use|increased Charges gained)"
            )
            return _compare_actual(actual, target)

    if "energy shield" in low:
        if "increased" in low:
            actual = _raw_sum(raw, r"(\d+)% increased (?:maximum )?Energy Shield")
        else:
            props_es = det.get("props", {}).get("Energy Shield")
            actual = float(m.get("energy_shield") or 0) or (float(props_es) if props_es else 0.0)
        return _compare_actual(actual, target)

    if "armour" in low or "armor" in low:
        if "elemental" in low and ("applies" in low or "also" in low):
            actual = _raw_sum(raw, r"(\d+)% of Armour also applies to Elemental Damage")
            return _compare_actual(actual, target)
        if "increased" in low:
            actual = _raw_sum(raw, r"(\d+)% increased Armour")
        elif "flat" in low or "to armour" in low:
            actual = _raw_sum(raw, r"\+(\d+) to Armour")
        else:
            props_arm = det.get("props", {}).get("Armour")
            actual = max(
                _raw_sum(raw, r"\+(\d+) to Armour"),
                _raw_sum(raw, r"(\d+)% increased Armour"),
                float(props_arm) if props_arm else 0.0,
            )
        return _compare_actual(actual, target)

    if "spirit" in low:
        if "increased spirit" in low:
            actual = _raw_sum(raw, r"(\d+)% increased Spirit")
        else:
            actual = float(m.get("spirit") or 0) or _raw_sum(raw, r"(\d+)% increased Spirit")
        return _compare_actual(actual, target)

    if "mana regeneration" in low or "mana regen" in low:
        return _compare_actual(float(m.get("regen") or 0), target)

    if "mana recovery from flasks" in low:
        return _compare_actual(_raw_sum(raw, r"(\d+)% increased Mana Recovery from Flasks"), target)

    if "maximum mana" in low:
        return _compare_actual(float(m.get("mana") or 0), target)

    if "mana leech" in low or "mana on kill" in low or "mana per enemy" in low:
        actual = 0.0
        if "leech" in low:
            actual += 1.0 if re.search(r"Leech.*Mana|Mana.*Leech", raw, re.I) else 0.0
        if "kill" in low or "enemy" in low:
            actual += _raw_sum(raw, r"Gain (\d+) Mana per enemy killed")
        return _compare_actual(actual, target)

    if low == "mana" or low.startswith("mana "):
        actual = max(float(m.get("mana") or 0), float(m.get("regen") or 0))
        return _compare_actual(actual, target)

    if "life regen" in low or "life regeneration" in low:
        actual = _raw_sum(raw, r"Regenerate ([\d.]+)%? of maximum Life per second") + _raw_sum(
            raw, r"([\d.]+) Life Regeneration per second"
        )
        return _compare_actual(actual, target)

    if "life leech" in low or ("leech" in low and "life" in low):
        return "met" if re.search(r"Leech.*Life|Life.*Leech", raw, re.I) else "missing"

    if "life on kill" in low or "life per enemy" in low:
        return _compare_actual(_raw_sum(raw, r"Gain (\d+) Life per enemy killed"), target)

    if "life recovery" in low or "flask life recovery" in low:
        return _compare_actual(_raw_sum(raw, r"(\d+)% increased Flask Life Recovery rate"), target)

    if "maximum life" in low or low == "life" or low.startswith("maximum life"):
        return _compare_actual(float(m.get("life") or 0), target)

    if "movement speed" in low:
        return _compare_actual(float(m.get("move_speed") or 0), target)

    if "cast speed" in low:
        return _compare_actual(float(m.get("cast_speed") or 0), target)

    if "attack speed" in low:
        return _compare_actual(_raw_sum(raw, r"(\d+)% increased Attack Speed"), target)

    if "spell damage" in low:
        if "more" in low:
            actual = float(m.get("more_spell") or 0)
        elif "increased" in low:
            actual = float(m.get("spell_pct") or 0)
        else:
            actual = float(m.get("spell_pct") or 0) + float(m.get("more_spell") or 0)
        return _compare_actual(actual, target)

    if "physical damage" in low or ("physical" in low and "damage" in low):
        if "to attacks" in low or "adds" in low or "added" in low:
            matches = re.findall(r"Adds (\d+)\s+to\s+(\d+)\s+Physical Damage to Attacks", raw, re.I)
            actual = sum((float(a) + float(b)) / 2.0 for a, b in matches)
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", low)]
            tgt = (nums[0] + nums[1]) / 2.0 if len(nums) >= 2 and "adds" in low else (nums[0] if nums else None)
            return _compare_actual(actual, tgt)
        if "increased" in low:
            return _compare_actual(_raw_sum(raw, r"(\d+)% increased Physical Damage"), target)
        actual = _raw_sum(raw, r"(\d+)% increased Physical Damage")
        add_matches = re.findall(r"Adds (\d+)\s+to\s+(\d+)\s+Physical Damage", raw, re.I)
        actual += sum((float(a) + float(b)) / 2.0 for a, b in add_matches)
        if "to attacks" in raw.lower() and not actual:
            actual = 1.0
        return _compare_actual(actual, target)

    if any(e in low for e in ("fire", "cold", "lightning", "chaos")) and "damage" in low:
        for el in ("fire", "cold", "lightning", "chaos"):
            matches = re.findall(rf"Adds (\d+)\s+to\s+(\d+)\s+{el} Damage", raw, re.I)
            if matches:
                actual = sum((float(a) + float(b)) / 2.0 for a, b in matches)
                return _compare_actual(actual, target)
        actual = _raw_sum(raw, r"(\d+)% increased (?:Fire|Cold|Lightning|Chaos) Damage")
        if not actual and re.search(r"Gain \d+% of Damage as Extra .*? Damage", raw, re.I):
            actual = 1.0
        return _compare_actual(actual, target)

    if "rarity" in low:
        return _compare_actual(_raw_sum(raw, r"(\d+)% increased Rarity of Items found"), target)

    if "all attributes" in low:
        return _compare_actual(_raw_sum(raw, r"\+(\d+) to all Attributes"), target)
    for attr in ("strength", "dexterity", "intelligence"):
        if attr in low:
            actual = _raw_sum(raw, rf"\+(\d+) to {attr}") + _raw_sum(raw, r"\+(\d+) to all Attributes")
            return _compare_actual(actual, target)

    if "accuracy" in low:
        actual = _raw_sum(raw, r"\+(\d+) to Accuracy Rating") + _raw_sum(raw, r"(\d+)% increased Accuracy Rating")
        return _compare_actual(actual, target)

    if "critical" in low:
        actual = _raw_sum(raw, r"\+?(\d+(?:\.\d+)?)%? (?:increased )?Critical (?:Hit|Strike) Chance")
        if not actual:
            actual = _raw_sum(raw, r"Critical Hit Chance: (\d+(?:\.\d+)?)")
        if not actual and "critical" in raw.lower():
            actual = 1.0
        return _compare_actual(actual, target)

    if "block" in low:
        actual = _raw_sum(raw, r"\+?(\d+)% (?:increased )?Block Chance")
        if not actual and "block" in raw.lower():
            actual = 1.0
        return _compare_actual(actual, target)

    if "stun threshold" in low:
        return _compare_actual(_raw_sum(raw, r"\+(\d+) to Stun Threshold"), target)

    if "stun" in low or "freeze" in low or "slow" in low:
        return "met" if any(word in raw.lower() for word in ("stun", "freeze", "slow")) else "missing"

    tokens = [w for w in re.findall(r"[a-z]+", low) if len(w) > 2 and w not in _STOP_WORDS]
    mod_text = _detail_mod_text(det).lower()
    if tokens:
        hits = [w for w in tokens if w in mod_text]
        if len(hits) == len(tokens):
            return "met"
        if hits:
            return "partial"
    return "info"


def _evaluate_priority_text(text: str, item: dict[str, Any], det: dict[str, Any]) -> str:
    cleaned = re.sub(r"\(optional\)?\)?", "", text, flags=re.I).strip().rstrip(")")
    clauses = [c.strip() for c in re.split(r"\s+/\s+|\s+or\s+|,\s*", cleaned) if c.strip()]
    if not clauses:
        clauses = [cleaned]
    statuses = [_match_clause(c, item, det) for c in clauses]
    if any(s == "met" for s in statuses):
        return "met"
    if any(s == "partial" for s in statuses):
        return "partial"
    if any(s == "missing" for s in statuses):
        return "missing"
    return "info"


def _stage_for(target: dict[str, Any] | None) -> dict[str, Any] | None:
    return selected_stage(target)


_ITEM_WEAPON_ROLES = {
    "Weapon 1": (1, "main"),
    "Weapon 2": (1, "off"),
    "Weapon 1 Swap": (2, "main"),
    "Weapon 2 Swap": (2, "off"),
}

_ITEM_CLASS_PATTERNS = [
    ("quarterstaff", r"\bquarterstaff\b"),
    ("staff", r"\b(staff|warstaff)\b"),
    ("crossbow", r"\bcrossbow\b"),
    ("bow", r"\bbow\b"),
    ("wand", r"\bwand\b"),
    ("sceptre", r"\b(sceptre|scepter)\b"),
    ("mace", r"\b(mace|maces|hammer|maul|sledge|club)\b"),
    ("sword", r"\b(sword|swords)\b"),
    ("axe", r"\b(axe|axes|hatchet)\b"),
    ("spear", r"\b(spear|pike)\b"),
    ("dagger", r"\b(dagger|knife|stiletto)\b"),
    ("claw", r"\bclaw\b"),
    ("flail", r"\bflail\b"),
    ("talisman", r"\btalisman\b"),
    ("trap", r"\btrap\b"),
    ("shield", r"\b(shield|buckler|targe)\b"),
    ("focus", r"\bfocus\b"),
    ("quiver", r"\bquiver\b"),
]


def _classes_in_text(text: str) -> list[str]:
    low = (text or "").lower()
    return [name for name, pattern in _ITEM_CLASS_PATTERNS if re.search(pattern, low)]


def _actual_weapon_info(item: dict[str, Any]) -> dict[str, Any]:
    text = f"{item.get('base', '')} {item.get('name', '')}"
    classes = _classes_in_text(text)
    hands: int | None = None
    base_type = str((load_weapon_bases().get(item.get("base") or "") or {}).get("type") or "")
    if base_type:
        low_type = base_type.lower()
        if "two hand" in low_type or "two-handed" in low_type:
            hands = 2
        elif "one hand" in low_type or "one-handed" in low_type:
            hands = 1
        if not classes:
            classes = _classes_in_text(base_type)
    if hands is None and re.search(r"\btwo[- ]?handed\b|\b2h\b", text, re.I):
        hands = 2
    return {"classes": set(classes), "hands": hands, "label": item.get("base") or item.get("name") or "item"}


def _target_expected_weapon_info(slot_target: dict[str, Any]) -> dict[str, Any]:
    texts = [str(slot_target.get("base_hint") or ""), str(slot_target.get("unique_name") or "")]
    texts += [str(n) for n in (slot_target.get("notes") or [])]
    joined = " ".join(texts)
    classes = set(_classes_in_text(joined))
    two_handed = bool(re.search(r"\btwo[- ]?handed\b|\b2h\b", joined, re.I))
    label = (
        str(slot_target.get("unique_name") or "")
        or str(slot_target.get("base_hint") or "")
        or " / ".join(sorted(classes))
    )
    return {"classes": classes, "two_handed": two_handed, "label": label}


def _unique_fallback_allowed(slot_target: dict[str, Any]) -> bool:
    text = " ".join(
        [str(slot_target.get("base_hint") or "")]
        + [str(n) for n in (slot_target.get("notes") or [])]
        + [str(p.get("text") or "") for p in (slot_target.get("priorities") or [])]
    )
    return bool(re.search(
        r"cannot afford|can't afford|rare fallback|or a rare|alternative|look for a rare", text, re.I
    ))


def _target_key_candidates(item: dict[str, Any], stage: dict[str, Any] | None) -> list[str]:
    slot = item.get("slot", "")
    role = _ITEM_WEAPON_ROLES.get(slot)
    if role is None:
        return [slot]
    if not stage:
        return []
    slots = stage.get("slots") or {}
    target_roles: dict[str, tuple[int, str]] = {}
    for key, target_slot in slots.items():
        tr = weapon_slot_role(key, target_slot)
        if tr:
            target_roles[key] = tr
    if not target_roles:
        return []
    weapon_set, hand = role
    ordered: list[str] = []

    def take(pred) -> None:
        for key, tr in target_roles.items():
            if key not in ordered and pred(tr):
                ordered.append(key)

    if weapon_set == 2:
        # Weapon-set-2 items only match a set-2 target hand (never the active-set target)
        take(lambda tr: tr == (2, hand))
        return ordered
    take(lambda tr: tr == (1, hand))
    take(lambda tr: tr == (1, "off" if hand == "main" else "main"))
    take(lambda tr: tr == (2, hand))
    take(lambda tr: tr == (2, "off" if hand == "main" else "main"))
    take(lambda _tr: True)
    return ordered


def _detect_archetypes(loaded_build: dict[str, Any] | None, target: dict[str, Any] | None, stage: dict[str, Any] | None) -> set[str]:
    texts: list[str] = []
    if target:
        texts += [str(target.get("name") or ""), str(target.get("ascendancy_name") or target.get("ascendancy") or "")]
        texts += [str(n) for n in (target.get("description_notes") or [])]
    if stage:
        texts.append(str(stage.get("name") or ""))
        for sl in (stage.get("slots") or {}).values():
            texts += [str(sl.get("base_hint") or ""), str(sl.get("unique_name") or "")]
            texts += [str(p.get("text") or "") for p in (sl.get("priorities") or [])]
            texts += [str(n) for n in (sl.get("notes") or [])]
        for sk in stage.get("skills") or []:
            texts.append(str(sk.get("name") or ""))
            texts += [str(sp.get("name") or "") for sp in (sk.get("supports") or [])]
    if not target and loaded_build:
        texts += [str(loaded_build.get("title") or ""), str(loaded_build.get("class_name") or ""), str(loaded_build.get("ascendancy") or "")]
        variants = loaded_build.get("variants") or [{}]
        v0 = variants[0] if variants else {}
        for sk in v0.get("skills") or []:
            texts.append(str(sk.get("name") or ""))
            texts += [str(sp.get("name") or "") for sp in (sk.get("supports") or [])]
        for it in v0.get("items") or []:
            texts += [str(it.get("item_class") or ""), str(it.get("base_type") or ""), str(it.get("name") or "")]
    joined = " ".join(texts).lower()
    arch: set[str] = set()
    if re.search(r"\b(skeletons?|zombies?|raging spirit|minion skills|minion damage)\b", joined):
        arch.add("minion")
    if re.search(r"\btrap(s)?\b", joined):
        arch.add("trap")
    if re.search(r"spell skills|spell damage|cast speed|\bspell\b|\bspells\b", joined):
        arch.add("spell")
    if re.search(r"melee skills|projectile skills|attack speed|physical damage to attacks|two-handed (mace|sword|axe)|\bbow\b|\bcrossbow\b|\bquarterstaff\b", joined):
        arch.add("attack")
    if not arch and loaded_build and (target is not None):
        # fall back to the imported character's own items/skills when the target is quiet
        return _detect_archetypes(loaded_build, None, None)
    return arch


def _build_context(loaded_build: dict[str, Any] | None, target: dict[str, Any] | None, base: dict[str, Any], penalty: float) -> dict[str, Any]:
    lb = loaded_build or {}
    variants = lb.get("variants") or [{}]
    v0 = variants[0] if variants else {}
    passives = v0.get("passives") or {}
    notables = [str(n.get("name") or "") for n in (passives.get("notables") or [])]
    keystones = [str(n.get("name") or "") for n in (passives.get("keystones") or [])]
    has_sacred_flow = any(n.lower() == "sacred flow" for n in notables + keystones)
    totals = res_totals(base, penalty)
    res_order = sorted(totals, key=lambda k: totals[k])
    low_res = [k for k in res_order if float(base.get(f"{k}Resist", 0) or 0) < 75]
    mana_cost = float(base.get("ManaPerSecondCost", 0) or 0)
    mana_regen = float(base.get("ManaRegen", 0) or 0)
    mana_sustain = mana_cost > 0 and (mana_regen - mana_cost) <= 1.0
    spirit_total = float(base.get("Spirit", 0) or 0)
    spirit_unreserved = float(base.get("SpiritUnreserved", 0) or 0)
    stage = _stage_for(target)
    try:
        char_level = int(float(lb.get("level"))) if lb.get("level") not in (None, "") else None
    except (TypeError, ValueError):
        char_level = None
    return {
        "base": base, "penalty": penalty, "totals": totals, "res_order": res_order,
        "low_res": low_res, "mana_sustain": mana_sustain, "mana_cost": mana_cost,
        "mana_regen": mana_regen, "spirit_total": spirit_total,
        "spirit_unreserved": spirit_unreserved,
        "spirit_low": spirit_total > 0 and spirit_unreserved <= 5,
        "has_sacred_flow": has_sacred_flow, "char_level": char_level,
        "archetypes": _detect_archetypes(lb, target, stage),
        "stage": stage, "target": target,
    }


@lru_cache(maxsize=1)
def get_general_guide() -> dict[str, Any]:
    return json.loads(GENERAL_GUIDE_PATH.read_text(encoding="utf-8"))


def _general_items(item: dict[str, Any], ctx: dict[str, Any], limit: int = 4) -> list[dict[str, Any]]:
    kb = get_general_guide()
    kind = item.get("kind", "other")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(entries: list[dict[str, Any]] | None) -> None:
        for entry in entries or []:
            if len(out) >= limit:
                return
            text = _clean_inline(str(entry.get("text") or ""))
            if not text or text in seen:
                continue
            seen.add(text)
            src_id = str(entry.get("source") or "")
            src = (kb.get("sources") or {}).get(src_id) or {}
            out.append({
                "text": text, "status": "info", "optional": False,
                "source_id": src_id, "source_title": str(src.get("title") or ""),
                "url": str(src.get("url") or ""),
            })

    archetype_tips = kb.get("archetype_tips") or {}
    for arch in sorted(ctx.get("archetypes") or set()):
        add(((archetype_tips.get(arch) or {}).get(kind)) or [])
    add(((kb.get("slot_tips") or {}).get(kind)) or [])
    if not out:
        add(((kb.get("slot_tips") or {}).get("other")) or [])
    if len(out) < 3:
        add((kb.get("overall_tips") or [])[:1])
    return out


def _description_notes_for_item(target: dict[str, Any] | None, item: dict[str, Any]) -> list[str]:
    if not target:
        return []
    notes = [str(n) for n in (target.get("description_notes") or []) if str(n).strip()]
    if not notes:
        return []
    kind = item.get("kind", "")
    kw_map = {
        "weapon": ("weapon", "mace", "sword", "axe", "bow", "crossbow", "staff", "wand", "sceptre", "quarterstaff", "dagger", "spear"),
        "offhand": ("offhand", "shield", "focus", "quiver", "sceptre"),
        "swap": ("weapon", "sceptre", "shield", "focus", "quiver"),
        "helmet": ("helmet", "helm"),
        "body": ("body armour", "body armor", "ornate plate", "chest"),
        "gloves": ("glove",),
        "boots": ("boot",),
        "belt": ("belt",),
        "amulet": ("amulet", "anoint"),
        "ring": ("ring",),
        "flask": ("flask",),
        "charm": ("charm",),
    }
    kws = kw_map.get(kind)
    if not kws:
        return []
    slot = str(item.get("slot") or "").lower()
    matched: list[str] = []
    for note in notes:
        low = note.lower()
        if not any(k in low for k in kws):
            continue
        if "weapon set 2" in low and not any(s in slot for s in ("swap", "weapon 2")):
            continue
        if "weapon set 1" in low and "swap" in slot:
            continue
        matched.append(note)
    return matched


def _build_need_items(item: dict[str, Any], ctx: dict[str, Any]) -> list[dict[str, Any]]:
    kind = item.get("kind", "")
    base = ctx["base"]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(text: str, status: str = "info") -> None:
        if text in seen:
            return
        seen.add(text)
        out.append({
            "text": text, "status": status, "optional": False,
            "source_id": "pob2", "source_title": "Your build (PoB2 snapshot)", "url": "",
        })

    res_kinds = {"helmet", "body", "gloves", "boots", "belt", "amulet", "ring", "offhand", "swap"}
    if kind in res_kinds and ctx["low_res"]:
        low = ctx["low_res"]
        eff = ", ".join(f"{k} {signed(float(base.get(f'{k}Resist', 0) or 0))}%" for k in low[:3])
        totals = ", ".join(f"{k} {signed(ctx['totals'][k])}" for k in ctx["res_order"])
        pair = " / ".join(low[:2])
        add(f"Resistances below 75%: {eff} (gear totals {totals}). Look for +{pair} Resistance.")
    if ctx["mana_sustain"] and kind in {"weapon", "offhand", "helmet", "body", "gloves", "ring", "amulet", "belt"}:
        add(
            f"Mana sustain is tight: regen {fnum(ctx['mana_regen'], 1)}/s vs drain {fnum(ctx['mana_cost'], 1)}/s "
            "(almost no spare Mana). Mana Regeneration Rate or Maximum Mana helps."
        )
    if ctx["spirit_low"] and kind in {"weapon", "offhand", "helmet", "body", "amulet", "ring", "belt"}:
        add(
            f"Spirit is almost fully reserved ({fnum(ctx['spirit_unreserved'], 0)} of "
            f"{fnum(ctx['spirit_total'], 0)} unreserved). Spirit on gear lets you reserve more."
        )
    if ctx["has_sacred_flow"]:
        if kind == "belt":
            add("Sacred Flow is allocated: this build needs a belt with 2 Charm Slots.")
        elif kind == "charm":
            add("Sacred Flow is allocated: every empty Charm slot gives +40 Spirit — keep charm slots empty on purpose.")
    return out


def _name_matches(actual: str, target: str) -> bool:
    norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())
    a, t = norm(actual), norm(target)
    return bool(a and t and (t in a or a in t))


def _evaluate_item(
    item: dict[str, Any],
    det: dict[str, Any],
    base: dict[str, Any],
    ctx: dict[str, Any],
    stage: dict[str, Any] | None,
    target: dict[str, Any] | None,
) -> dict[str, Any]:
    kind = item["kind"]
    slot_target = None
    target_key = ""
    unavailable: str | None = None
    if stage:
        for key in _target_key_candidates(item, stage):
            if key in (stage.get("slots") or {}):
                slot_target = stage["slots"][key]
                target_key = key
                break
        if slot_target:
            interval = slot_target.get("level_interval")
            if (
                isinstance(interval, list) and len(interval) == 2 and isinstance(interval[0], (int, float))
                and ctx.get("char_level") is not None and ctx["char_level"] < interval[0]
            ):
                unavailable = (
                    f"Target upgrade listed from level {int(interval[0])}; "
                    "not required for your current character level yet."
                )
                slot_target = None
                target_key = ""

    evaluated: list[dict[str, Any]] = []
    target_items: list[dict[str, Any]] = []
    hard_gaps: list[str] = []
    cap_rank = 0
    unique_met = False
    class_met: bool | None = None
    expected_weapon: dict[str, Any] = {}
    if unavailable:
        target_items.append({"text": unavailable, "status": "info", "optional": False, "kind": "note"})

    if slot_target:
        unique_name = slot_target.get("unique_name")
        if unique_name:
            unique_met = _name_matches(item.get("name", ""), unique_name) or _name_matches(item.get("base", ""), unique_name)
            fallback_allowed = _unique_fallback_allowed(slot_target)
            if unique_met:
                unique_status = "met"
                unique_text = f"Target unique: {unique_name}"
            elif fallback_allowed:
                unique_status = "info"
                unique_text = f"Target unique: {unique_name} (rare fallback allowed)"
            else:
                unique_status = "missing"
                unique_text = f"Target unique: {unique_name}"
                hard_gaps.append(f"missing target unique: {unique_name}")
                cap_rank = max(cap_rank, 3)
            target_items.append({
                "text": unique_text, "status": unique_status, "optional": False, "kind": "unique",
            })
        base_hint = slot_target.get("base_hint")
        if base_hint:
            target_items.append({"text": f"Base: {base_hint}", "status": "info", "optional": False, "kind": "base"})

        if weapon_slot_role(target_key, slot_target) or kind in ("weapon", "offhand", "swap"):
            expected_weapon = _target_expected_weapon_info(slot_target)
            actual_weapon = _actual_weapon_info(item)
            if expected_weapon.get("classes"):
                if unique_met:
                    class_met = True
                elif actual_weapon.get("classes"):
                    class_met = bool(actual_weapon["classes"] & expected_weapon["classes"])
                if class_met is False:
                    expected_classes = " / ".join(sorted(expected_weapon["classes"]))
                    expected_desc = (
                        ("two-handed " if expected_weapon.get("two_handed") and len(expected_weapon["classes"]) == 1 else "")
                        + expected_classes
                    )
                    actual_classes = " / ".join(sorted(actual_weapon.get("classes") or [])) or "unknown"
                    hard_gaps.append(
                        f"Wrong weapon type for target: {actual_weapon.get('label')} ({actual_classes}) "
                        f"≠ {expected_weapon.get('label')} ({expected_desc})"
                    )
                    cap_rank = max(cap_rank, 3)
                    target_items.append({
                        "text": f"Expected weapon type: {expected_desc}",
                        "status": "missing", "optional": False, "kind": "class",
                    })
                elif class_met:
                    expected_classes = " / ".join(sorted(expected_weapon["classes"]))
                    expected_desc = (
                        ("two-handed " if expected_weapon.get("two_handed") and len(expected_weapon["classes"]) == 1 else "")
                        + expected_classes
                    )
                    target_items.append({
                        "text": f"Expected weapon type: {expected_desc}",
                        "status": "met", "optional": False, "kind": "class",
                    })
                    if expected_weapon.get("two_handed") and actual_weapon.get("hands") == 1:
                        hard_gaps.append(
                            f"Wrong weapon size for target: {actual_weapon.get('label')} is one-handed, "
                            f"target wants two-handed ({expected_classes})"
                        )
                        cap_rank = max(cap_rank, 3)

        for idx, p in enumerate(slot_target.get("priorities") or []):
            text = str(p.get("text") or "").strip()
            if not text:
                continue
            optional = bool(p.get("optional"))
            status = _evaluate_priority_text(text, item, det)
            rank = int(p.get("rank") or (idx + 1))
            evaluated.append({"rank": rank, "text": text, "optional": optional, "status": status})
            target_items.append({"text": text, "status": status, "optional": optional, "kind": "priority", "rank": rank})
        for note in slot_target.get("notes") or []:
            if str(note).strip():
                target_items.append({"text": str(note), "status": "info", "optional": False, "kind": "note"})

    if target:
        for note in _description_notes_for_item(target, item):
            target_items.append({"text": note, "status": "info", "optional": False, "kind": "note"})
    # de-duplicate target notes (a slot note can also appear in description)
    deduped_target_items: list[dict[str, Any]] = []
    seen_notes: set[str] = set()
    for entry in target_items:
        if entry.get("kind") == "note":
            key = entry["text"].strip().lower()
            if key in seen_notes:
                continue
            seen_notes.add(key)
        deduped_target_items.append(entry)
    target_items = deduped_target_items

    if ctx.get("has_sacred_flow"):
        if kind == "belt" and not item["mods"].get("charm2"):
            hard_gaps.append("missing 2-Charm-Slot implicit (required for Sacred Flow)")
            cap_rank = max(cap_rank, 3)
        if kind == "charm":
            hard_gaps.append("Sacred Flow allotted: keep charm slots empty (+40 Spirit each)")
            cap_rank = max(cap_rank, 3)
    neg_res = re.findall(r"(?<![\w+])(-\d+(?:\.\d+)?)% to (Fire|Cold|Lightning|Chaos) Resistance", item.get("raw") or "", re.I)
    if neg_res:
        hard_gaps.append("negative resistance: " + ", ".join(f"{val}% {elem}" for val, elem in neg_res))
        cap_rank = max(cap_rank, 2)
    hard_gaps = list(dict.fromkeys(hard_gaps))

    core = [p for p in evaluated if not p["optional"] and p["status"] in ("met", "partial", "missing")]
    flags: list[str] = []
    reason = ""
    if core:
        weights = {id(p): (2 if p["rank"] <= 2 else 1) for p in core}
        total = sum(weights[id(p)] for p in core)
        lost = sum(
            weights[id(p)] if p["status"] == "missing" else (weights[id(p)] * 0.5 if p["status"] == "partial" else 0)
            for p in core
        )
        ratio = (lost / total) if total else 0.0
        if ratio <= 0.0001:
            rank = 0
        elif ratio <= 0.25:
            rank = 1
        elif ratio <= 0.5:
            rank = 2
        elif ratio <= 0.75:
            rank = 3
        else:
            rank = 4
        rating = RATING_ORDER[rank]
        if cap_rank:
            rating = _cap_rating(rating, RATING_ORDER[cap_rank])
        missing = [p["text"] for p in core if p["status"] == "missing"]
        partial = [p["text"] for p in core if p["status"] == "partial"]
        met = [p["text"] for p in core if p["status"] == "met"]
        flags = missing + partial
        if rating == "Excellent":
            reason = "Meets core target priorities: " + "; ".join(met[:3]) + ("…" if len(met) > 3 else "")
        else:
            parts = []
            if missing:
                parts.append("Missing core target: " + "; ".join(missing[:3]) + ("…" if len(missing) > 3 else ""))
            if partial:
                parts.append("Below target: " + "; ".join(partial[:3]) + ("…" if len(partial) > 3 else ""))
            reason = "; ".join(parts)
    elif slot_target:
        if hard_gaps:
            rating = "Weak"
            if cap_rank:
                rating = _cap_rating(rating, RATING_ORDER[cap_rank])
            flags = list(hard_gaps)
        elif unique_met:
            rating = "Excellent"
            reason = f"Meets target unique: {slot_target.get('unique_name')}"
        elif class_met:
            rating = "Good"
            reason = (
                f"Matches target weapon type: {expected_weapon.get('label') or 'target base'}"
                if expected_weapon else "Matches target base guidance."
            )
        elif slot_target.get("base_hint"):
            rating = "Good"
            reason = f"Matches target base guidance: {slot_target.get('base_hint')}"
        else:
            rating = "Good"
            reason = "Matches the target's slot guidance (no core stat priorities listed)."
        if cap_rank and hard_gaps:
            rating = _cap_rating(rating, RATING_ORDER[cap_rank])
    else:
        rating = _fallback_rating(item, base, ctx["archetypes"], ctx["has_sacred_flow"])
        if cap_rank:
            rating = _cap_rating(rating, RATING_ORDER[cap_rank])
        if rating == "Not active":
            reason = "Weapon set 2 only - does not change the active set's stats."
        elif rating == "Excellent":
            reason = "Meets core checks for this slot."
        else:
            fallback = [t for t, w in weakness_flags(item, ctx["archetypes"], ctx["has_sacred_flow"]) if w > 0]
            flags = fallback or ["falls short of core slot checks"]
            reason = "; ".join(flags)

    if hard_gaps:
        reason = (reason + "; " if reason else "") + "; ".join(hard_gaps)
        flags = list(dict.fromkeys([*flags, *hard_gaps]))
    if not reason:
        reason = "Target priorities not fully met"
    if kind == "swap" and rating != "Not active":
        reason = "Weapon set 2 item (no active-set PoB effect). " + reason

    blocks: list[dict[str, Any]] = []
    if target_items:
        title = f"Target: {stage.get('name') if stage else (target or {}).get('name', 'Target')}"
        blocks.append({"source": "target", "title": title, "items": target_items})
    build_items = _build_need_items(item, ctx)
    if build_items:
        blocks.append({"source": "build", "title": "Your build needs", "items": build_items})
    general_items = _general_items(item, ctx)
    if general_items:
        blocks.append({"source": "general", "title": "General guidance", "items": general_items})

    flattened = "; ".join(
        entry["text"] for block in blocks for entry in block["items"] if entry.get("text")
    )
    return {
        "rating": rating,
        "reason": reason,
        "flags": flags,
        "look_for_blocks": blocks,
        "look_for": flattened,
    }


def signed(v: float, d: int = 0) -> str:
    if abs(v) < 0.0005:
        return "0"
    s = ("{:,.%df}" % d).format(float(v))
    return s if v < 0 else "+" + s


_ARMOUR_TAGS = ["armour", "str_armour", "dex_armour", "int_armour", "str_dex_armour", "str_int_armour", "dex_int_armour", "str_dex_int_armour"]
_SLOT_TAGS = {
    "Helmet": ["helmet"] + _ARMOUR_TAGS + ["default"],
    "Body Armour": ["body_armour"] + _ARMOUR_TAGS + ["default"],
    "Gloves": ["gloves"] + _ARMOUR_TAGS + ["default"],
    "Boots": ["boots"] + _ARMOUR_TAGS + ["default"],
    "Belt": ["belt", "default"],
    "Amulet": ["amulet", "default"],
    "Ring 1": ["ring", "default"],
    "Ring 2": ["ring", "default"],
    "Ring 3": ["ring", "default"],
    "Weapon 1": ["staff", "two_hand", "default"],
    "Weapon 2 Swap": ["shield"] + _ARMOUR_TAGS + ["default"],
    "Flask 1": ["life_flask", "flask", "default"],
    "Flask 2": ["mana_flask", "flask", "default"],
}
_AFFIX_DB_CACHE: dict[str, dict[str, Any]] = {}


def _mod_signature(text: str) -> str:
    x = text.replace("(", "").replace(")", "")
    x = re.sub(r"\d+(?:\.\d+)?", "#", x)
    while True:
        t = re.sub(r"#\s*-\s*#", "#", x)
        if t == x:
            break
        x = t
    return re.sub(r"\s+", " ", x).strip().lower()


def _lua_list(line: str, name: str) -> str:
    m = re.search(name + r"\s*=\s*\{([^}]*)\}", line)
    return m.group(1) if m else ""


def _load_affix_db(install_dir: Path | None) -> dict[str, Any]:
    if install_dir is None:
        return {"entries": [], "by_sig": {}, "levels": {}}
    key = str(install_dir)
    cached = _AFFIX_DB_CACHE.get(key)
    if cached is not None:
        return cached
    entries: list[dict[str, Any]] = []
    for fname in ("ModItem.lua", "ModFlask.lua"):
        path = install_dir / "Data" / fname
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line.startswith('["'):
                continue
            typ = re.search(r'type = "([^"]*)"', line)
            if not typ:
                continue
            idx = line.find('affix = "')
            if idx < 0:
                continue
            affm = re.search(r'affix = "([^"]*)"', line)
            start = line.find('",', idx) + 3
            so = line.find("statOrder", start)
            seg = line[start:so if so > 0 else None]
            templates = re.findall(r'"([^"]*)"', seg)
            if not templates:
                continue
            lvl = re.search(r"level = (\d+)", line)
            grp = re.search(r'group = "([^"]*)"', line)
            key_id = line.split('["', 1)[1].split('"] = {', 1)[0]
            wk = re.findall(r'"([^"]*)"', _lua_list(line, "weightKey"))
            wv = [int(x) for x in re.findall(r"-?\d+", _lua_list(line, "weightVal"))]
            weight = dict(zip(wk, wv))
            for t in templates:
                entries.append({
                    "key": key_id, "type": typ.group(1), "affix": affm.group(1) if affm else "",
                    "level": int(lvl.group(1)) if lvl else 0, "group": grp.group(1) if grp else "",
                    "n_templates": len(templates), "weight": weight, "template": t,
                })
    by_sig: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in entries:
        by_sig[_mod_signature(e["template"])].append(e)
    db = {"entries": entries, "by_sig": by_sig, "levels": {}}
    _AFFIX_DB_CACHE[key] = db
    return db


def _weight_ok(entry: dict[str, Any], tags: list[str]) -> bool:
    w = entry.get("weight") or {}
    if not w:
        return True
    return any(w.get(t, 0) > 0 for t in tags)


def _slot_tags(item: dict[str, Any]) -> list[str]:
    slot = item.get("slot", "")
    if slot in _SLOT_TAGS:
        return _SLOT_TAGS[slot]
    kind = item.get("kind", "")
    if kind in ("helmet", "body", "gloves", "boots"):
        return [kind] + _ARMOUR_TAGS + ["default"]
    if kind == "belt":
        return ["belt", "default"]
    if kind == "amulet":
        return ["amulet", "default"]
    if kind == "ring":
        return ["ring", "default"]
    if kind == "flask":
        base = (item.get("base") or "") + item.get("name", "")
        if "Life" in base:
            return ["life_flask", "flask", "default"]
        if "Mana" in base:
            return ["mana_flask", "flask", "default"]
        return ["flask", "default"]
    if kind == "swap":
        return ["shield"] + _ARMOUR_TAGS + ["default"]
    if kind == "weapon":
        return ["staff", "two_hand", "default"]
    return ["default"]


def parse_item_details(raw: str) -> dict[str, Any]:
    det: dict[str, Any] = {
        "rarity": "", "item_level": None, "level_req": None, "quality": None,
        "sockets": "", "runes": [], "props": {}, "implicits": [], "explicits": [],
        "corrupted": False,
    }
    lines = (raw or "").splitlines()
    section = "header"
    impl_left = 0
    prop_names = ("Armour", "Evasion Rating", "Evasion", "Energy Shield", "Ward", "Charm Slots")
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("Rarity:"):
            det["rarity"] = line.split(":", 1)[1].strip()
            continue
        if line.startswith("Implicits:"):
            try:
                impl_left = int(line.split(":", 1)[1].strip())
            except ValueError:
                impl_left = 0
            section = "implicit" if impl_left > 0 else "explicit"
            continue
        if section == "implicit" and impl_left > 0:
            clean = re.sub(r"^\{[^}]*\}", "", line).strip()
            clean = re.sub(r"^\{[^}]*\}", "", clean).strip()
            det["implicits"].append(clean)
            impl_left -= 1
            if impl_left == 0:
                section = "explicit"
            continue
        if section == "header":
            if line.startswith("Unique ID:") or line.startswith("Note:"):
                continue
            if line.startswith("Item Level:"):
                det["item_level"] = line.split(":", 1)[1].strip()
            elif line.startswith("LevelReq:"):
                det["level_req"] = line.split(":", 1)[1].strip()
            elif line.startswith("Quality:"):
                det["quality"] = line.split(":", 1)[1].strip()
            elif line.startswith("Sockets:"):
                det["sockets"] = line.split(":", 1)[1].strip()
            elif line.startswith("Rune:"):
                det["runes"].append(line.split(":", 1)[1].strip())
            else:
                label = line.split(":", 1)[0].strip()
                if ":" in line and label in prop_names:
                    det["props"][label] = line.split(":", 1)[1].strip()
            continue
        if line in ("Corrupted", "Mirrored"):
            if line == "Corrupted":
                det["corrupted"] = True
            continue
        if line.startswith("Grants Skill:"):
            det["implicits"].append(line)
            continue
        if line.startswith("Unique ID:") or line.startswith("Note:"):
            continue
        det["explicits"].append(line)
    return det


def match_affixes(item: dict[str, Any], lines: list[str], install_dir: Path | None = None) -> list[dict[str, Any]]:
    db = _load_affix_db(install_dir)
    if not db["entries"]:
        return [{"type": "MOD", "affix": "", "tier": None, "level": None, "lines": [line]} for line in lines]
    ilvl = int(item.get("ilvl") or 0)
    tags = _slot_tags(item)
    found: list[dict[str, Any]] = []
    for line in lines:
        nums = [float(x) for x in re.findall(r"[-+]?\d+(?:\.\d+)?", line.replace(",", ""))]
        cands = [e for e in db["by_sig"].get(_mod_signature(line), []) if e["level"] <= ilvl and _weight_ok(e, tags)]
        good = []
        for e in cands:
            ranges = [(float(a), float(b)) for a, b in re.findall(r"\(\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*\)", e["template"])]
            if ranges:
                if len(nums) == len(ranges) and all(lo <= n <= hi for n, (lo, hi) in zip(nums, ranges)):
                    good.append(e)
            else:
                tnums = [float(x) for x in re.findall(r"[-+]?\d+(?:\.\d+)?", e["template"])]
                if nums == tnums:
                    good.append(e)
        if not good:
            found.append({"line": line, "matched": False})
            continue
        good.sort(key=lambda e: (-e["level"], e["n_templates"] > 1, not e["affix"]))
        found.append({"line": line, "matched": True, "entry": good[0]})
    grouped: list[dict[str, Any]] = []
    index: dict[str, int] = {}
    for m in found:
        if m["matched"]:
            key = m["entry"]["key"]
            if key in index:
                grouped[index[key]]["lines"].append(m["line"])
                continue
            index[key] = len(grouped)
            grouped.append({"matched": True, "lines": [m["line"]], "entry": m["entry"]})
        else:
            grouped.append({"matched": False, "lines": [m["line"]], "entry": None})
    result: list[dict[str, Any]] = []
    for g in grouped:
        if not g["matched"]:
            result.append({"type": "MOD", "affix": "", "tier": None, "level": None, "lines": g["lines"]})
            continue
        e = g["entry"]
        ck = (e["group"], tuple(tags))
        levels = db["levels"].get(ck)
        if levels is None:
            levels = sorted({x["level"] for x in db["entries"] if x["group"] == e["group"] and _weight_ok(x, tags)}, reverse=True)
            db["levels"][ck] = levels
        tier = levels.index(e["level"]) + 1 if e["level"] in levels else None
        result.append({"type": e["type"], "affix": e["affix"], "tier": tier, "level": e["level"], "lines": g["lines"]})
    return result


def fnum(v: Any, d: int = 1) -> str:
    try:
        return ("{:,.%df}" % d).format(float(v))
    except (TypeError, ValueError):
        return str(v)


def impact_text(item: dict[str, Any], base: dict[str, Any]) -> str:
    if item["kind"] == "swap":
        return "no effect on the active weapon set (WS2 only)"
    if item["kind"] == "flask":
        return "flask effect not tracked by these stats"
    d = item["deltas"]
    parts: list[str] = []
    base_dps = base.get("CombinedDPS") or 0
    dps_delta = d.get("CombinedDPS", 0)
    if dps_delta and base_dps:
        parts.append("DPS %s%% (%s)" % (signed(dps_delta / base_dps * 100.0, 1), signed(dps_delta, 1)))
    labels = [
        ("Life", "Life", 0), ("Mana", "Mana", 0), ("ManaRegen", "Mana regen/s", 1),
        ("Spirit", "Spirit", 0), ("Armour", "Armour", 0), ("Evasion", "Evasion", 0),
        ("FireResist", "Fire res", 0), ("ColdResist", "Cold res", 0), ("LightningResist", "Lightning res", 0),
        ("LifeRegen", "Life regen/s", 1),
    ]
    for key, label, dec in labels:
        v = d.get(key)
        if v is None:
            continue
        if key == "Evasion" and abs(v) < 20:
            continue
        parts.append("%s %s" % (label, signed(v, dec)))
    mv = d.get("MovementSpeedMod")
    if mv and item["kind"] == "boots":
        parts.append("Move speed %s%%" % signed(mv * 100.0, 1))
    if not parts:
        return "no change to tracked stats"
    return ", ".join(parts)


def snapshot_lines(data: dict[str, Any], items: list[dict[str, Any]], penalty: float = -60.0, ctx: dict[str, Any] | None = None) -> list[str]:
    b = data.get("base", {})
    lines: list[str] = []
    lines.append("## Snapshot (PoB numbers)")
    lines.append("")
    lines.append("- Life %s | Mana %s | Mana regen %s/s | Spirit %s total, %s unreserved | Armour %s (%s%% PDR) | Evasion %s" % (
        fnum(b.get("Life", 0)), fnum(b.get("Mana", 0)), fnum(b.get("ManaRegen", 0), 1),
        fnum(b.get("Spirit", 0)), fnum(b.get("SpiritUnreserved", 0)), fnum(b.get("Armour", 0)),
        fnum(b.get("PhysicalDamageReduction", 0)), fnum(b.get("Evasion", 0))))
    fire, cold, light = b.get("FireResist", 0), b.get("ColdResist", 0), b.get("LightningResist", 0)
    lines.append("- Resists shown by PoB (resistance penalty %s%%): Fire %s, Cold %s, Lightning %s" % (
        signed(penalty), signed(fire), signed(cold), signed(light)))
    totals = res_totals(b, penalty)
    lines.append("  - Gear + ascendancy totals before penalty: Fire %s, Cold %s, Lightning %s." % (
        signed(totals["Fire"]), signed(totals["Cold"]), signed(totals["Lightning"])))
    lines.append("  - In game values can differ; confirm on the character sheet." if penalty == -60 else
                 "  - Confirm the expected act value on the character sheet.")
    lines.append("- DPS (PoB main skill %s): %s combined (%s hit + %s dot)" % (
        (data.get("mainSkill") or {}).get("name", "?"), fnum(b.get("CombinedDPS", 0)),
        fnum(b.get("TotalDPS", 0)), fnum(b.get("TotalDotDPS", 0))))
    cost = b.get("ManaPerSecondCost") or 0
    if cost:
        lines.append("- Mana drain for the PoB main skill: %s/s vs %s/s regen (only %s/s spare)." % (
            fnum(cost, 1), fnum(b.get("ManaRegen", 0), 1), fnum((b.get("ManaRegen", 0) - cost), 1)))
    charm_equipped = [it for it in items if it["slot"].startswith("Charm")]
    empty_charms = b.get("EmptyCharms", (data.get("minion") or {}).get("EmptyCharms"))
    lines.append("- Charms equipped: %d. PoB counts %s empty charm slot(s) => Sacred Flow gives %s Spirit (40 per empty slot if Sacred Flow is allocated)." % (
        len(charm_equipped), empty_charms if empty_charms is not None else "?", fnum(b.get("Spirit", 0))))
    if empty_charms == 2 and (ctx is None or ctx.get("has_sacred_flow")):
        lines.append("  - The in-game charm panel can include a quest charm slot that PoB does not model. Check it in game.")
    lines.append("- Resistances, Spirit and quest rewards in PoB can differ from in game (see notes at the end).")
    return lines


def short_name(item: dict[str, Any]) -> str:
    return item["name"].split(",")[0]


def item_label(item: dict[str, Any]) -> str:
    bits = [item["rarity"].lower()] if item["rarity"] else []
    if item.get("ilvl"):
        bits.append("ilvl %s" % item["ilvl"])
    return "%s (%s)" % (short_name(item), ", ".join(bits)) if bits else short_name(item)


def _report_look_for(blocks: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for block in blocks:
        source = block.get("source")
        entries = []
        for entry in block.get("items") or []:
            text = str(entry.get("text") or "").strip()
            if not text:
                continue
            if source == "target" and entry.get("kind") == "priority":
                status = entry.get("status", "info")
                suffix = f" [{status}" + (", optional" if entry.get("optional") else "") + "]"
                entries.append(text + suffix)
            elif source == "target" and entry.get("kind") == "note":
                entries.append(text)
            elif source == "general":
                title = entry.get("source_title") or "guide"
                entries.append(f"{text} (source: {title})")
            else:
                entries.append(text)
        if entries:
            parts.append(f"{block.get('title') or source}: " + "; ".join(entries))
    return " | ".join(parts)


def _missing_target_weapon_slots(stage: dict[str, Any] | None, raw_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not stage:
        return []
    equipped_roles = {_ITEM_WEAPON_ROLES[it["slot"]] for it in raw_items if it.get("slot") in _ITEM_WEAPON_ROLES}
    missing: list[dict[str, Any]] = []
    for key, slot_target in (stage.get("slots") or {}).items():
        role = weapon_slot_role(key, slot_target)
        if not role or role in equipped_roles:
            continue
        missing.append({
            "slot_key": key,
            "slot_label": slot_target.get("slot_label") or key,
            "base_hint": slot_target.get("base_hint") or "",
            "unique_name": slot_target.get("unique_name") or "",
            "weapon_set": role[0],
            "weapon_hand": role[1],
            "priorities": slot_target.get("priorities") or [],
        })
    return missing


def build_report(
    data: dict[str, Any],
    out_items: list[dict[str, Any]],
    raw_items: list[dict[str, Any]],
    penalty: float = -60.0,
    target: dict[str, Any] | None = None,
    stage: dict[str, Any] | None = None,
    ctx: dict[str, Any] | None = None,
) -> str:
    base = data.get("base") or {}
    by_slot = {it["slot"]: it for it in raw_items}
    ms = data.get("mainSkill") or {}
    L: list[str] = []
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    target_label = (
        f"{target.get('name', 'Target')} — {stage.get('name', '')}".strip(" —")
        if target else "No target uploaded (general guidance only)"
    )
    L.append("")
    L.append("Generated %s | Target: %s | PoB main skill: %s | %d items rated" % (
        now, target_label, ms.get("name", "?"), len(out_items)))
    L.append("")
    L += snapshot_lines(data, raw_items, penalty, ctx)
    L.append("")

    L.append("## Item ratings and modifiers to look for")
    L.append("")
    for item in out_items:
        L.append("- **%s - %s: %s** - %s" % (item["slot"], item["short_name"], item["rating"], item["reason"]))
        look = _report_look_for(item.get("look_for_blocks") or [])
        if look:
            L.append("  - Look for: %s" % look)
    L.append("")

    L.append("## Upgrade review order (heuristic from the ratings above)")
    L.append("")
    base_dps = base.get("CombinedDPS") or 0
    candidates = [
        item for item in out_items
        if item["rating"] in ("Very weak", "Weak", "OK", "Good") and item["kind"] not in ("weapon", "swap")
    ]
    candidates.sort(key=lambda item: (
        -_rating_rank(item["rating"]),
        ORDER.index(item["slot"]) if item["slot"] in ORDER else 99,
    ))
    n = 0
    offense_skipped: list[tuple[dict[str, Any], float]] = []
    for item in candidates:
        raw = by_slot.get(item["slot"]) or {}
        dd = (raw.get("deltas") or {}).get("CombinedDPS", 0)
        dps_pct = (dd / base_dps * 100.0) if base_dps else 0.0
        if dps_pct < -3.0:
            offense_skipped.append((item, dps_pct))
            continue
        n += 1
        gaps = "; ".join(item.get("flags") or []) or item["reason"]
        L.append("%d. **%s** (%s) [%s]: %s" % (n, item["slot"], item["short_name"], item["rating"], gaps))
    if n == 0:
        L.append("No upgrade candidates flagged.")
    for item, pct in offense_skipped:
        L.append("")
        L.append("- Offense piece %s (%s): removing it lowers PoB DPS by %.1f%%, so it is not ranked as an upgrade target; replace it only with similar offense plus life/res." % (item["slot"], item["short_name"], -pct))
    L.append("")
    L.append("## Removing each item - what PoB says changes")
    L.append("")
    for item in out_items:
        bits = [item["rarity"].lower()] if item.get("rarity") else []
        if item.get("ilvl"):
            bits.append("ilvl %s" % item["ilvl"])
        label = "%s (%s)" % (item["name"], ", ".join(bits)) if bits else item["name"]
        L.append("- **%s - %s** -> %s" % (item["slot"], label, item["impact"]))
    L.append("")
    L.append("## Notes and things to verify in game")
    L.append("")
    L.append("- **Main skill:** PoB's selected main skill is %s. The DPS deltas show how that skill changes." % ms.get("name", "?"))
    L.append("- **Resists:** numbers above include the PoB2 config resistance penalty of %s%%. Gear totals before the penalty are in the snapshot. Confirm in game values on the character sheet." % signed(penalty))
    if target:
        L.append("- **Target:** %s (source: %s%s)." % (
            target.get("name", "Uploaded build"),
            target.get("source", "file"),
            f", {target.get('link')}" if target.get("link") else "",
        ))
        if target.get("description_notes"):
            L.append("  - Target notes: " + " | ".join(str(n) for n in target["description_notes"][:4]))
    L.append("- **Freshness:** this uses the build imported into Path of Assistant. Refresh PoB2 after changing gear/gems/passives, then run the audit again.")
    L.append("- **Item comparison rules:** removal tests the active weapon set only; weapon-swap slots show no change to active stats unless you weapon-swap. Quest-reward checkboxes and some in-game-only bonuses are not modelled by PoB.")
    if ctx and ctx.get("has_sacred_flow"):
        L.append("- **Spirit / charms:** Sacred Flow is allocated; each empty charm slot gives +40 Spirit. Check the in-game charm slots and quest bonuses as PoB may not model them all.")
    L.append("")
    return "\n".join(L)


def analyze_audit(
    data: dict[str, Any],
    loaded_build: dict[str, Any] | None = None,
    install_dir: Path | None = None,
    target: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Turn a PoB2 audit result and the uploaded target into snapshot, rated items and report."""
    base = data.get("base") or {}
    penalty = _resistance_penalty(loaded_build)
    resolved_install = install_dir if install_dir is not None else find_pob2_install()
    ctx = _build_context(loaded_build, target, base, penalty)
    stage = ctx["stage"]
    raw_items = collect_items(data)
    raw_items.sort(key=lambda it: ORDER.index(it["slot"]) if it["slot"] in ORDER else 99)
    missing_target_slots = _missing_target_weapon_slots(stage, raw_items)

    out_items: list[dict[str, Any]] = []
    for it in raw_items:
        det = parse_item_details(it.get("raw") or "")
        evaluation = _evaluate_item(it, det, base, ctx, stage, target)
        is_unique = (it.get("rarity") or "").upper() == "UNIQUE"
        affixes = [] if is_unique else match_affixes(it, det["explicits"], resolved_install)
        out_items.append({
            "slot": it["slot"],
            "kind": it["kind"],
            "name": it["name"],
            "short_name": short_name(it),
            "base": it["base"],
            "rarity": it["rarity"],
            "ilvl": it["ilvl"],
            "is_unique": is_unique,
            "rating": evaluation["rating"],
            "flags": evaluation["flags"],
            "reason": evaluation["reason"],
            "look_for": evaluation["look_for"],
            "look_for_blocks": evaluation["look_for_blocks"],
            "impact": impact_text(it, base),
            "details": det,
            "affixes": affixes,
        })

    character = None
    if loaded_build:
        character = {
            "title": loaded_build.get("title") or "",
            "class_name": loaded_build.get("class_name") or "",
            "ascendancy": loaded_build.get("ascendancy") or "",
            "level": loaded_build.get("level"),
        }
    target_summary = None
    if target:
        target_summary = {
            "name": target.get("name") or "",
            "source": target.get("source") or "",
            "filename": target.get("filename") or "",
            "author": target.get("author") or "",
            "link": target.get("link") or "",
            "ascendancy": target.get("ascendancy") or "",
            "ascendancy_name": target.get("ascendancy_name") or "",
            "stage_id": stage.get("id") if stage else None,
            "stage_name": stage.get("name") if stage else "",
            "archetypes": sorted(ctx["archetypes"]),
        }
    report = build_report(data, out_items, raw_items, penalty, target, stage, ctx)
    if missing_target_slots:
        lines = ["", "## Target weapon slots not equipped", ""]
        for slot in missing_target_slots:
            label = slot.get("unique_name") or slot.get("base_hint") or slot.get("slot_key")
            lines.append(f"- **{slot.get('slot_label') or slot.get('slot_key')}**: {label}")
        report = report + "\n" + "\n".join(lines) + "\n"
    return {
        "ok": True,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "res_penalty": penalty,
        "base": base,
        "main_skill": data.get("mainSkill") or {},
        "character": character,
        "target": target_summary,
        "missing_target_slots": missing_target_slots,
        "items": out_items,
        "report": report,
    }


@lru_cache(maxsize=1)
def get_endgame_guide() -> dict[str, Any]:
    return json.loads(ENDGAME_GUIDE_PATH.read_text(encoding="utf-8"))
