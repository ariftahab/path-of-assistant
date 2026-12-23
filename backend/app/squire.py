"""Squire companion inventory parsing, ordering, and AI context formatting for PoE 2 Knight builds."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from typing import Any

from app.item_parser import NOT_AN_ITEM_MESSAGE, looks_like_item_copy, parse_single_item
from app.item_translate import english_text_for_metrics
from app.passive_tree import get_passive_tree
from app.weapon_dps import load_weapon_bases, weapon_dps_from_base

_RUNE_TAG_RE = re.compile(r"\s*\((?:rune|r[uü]n)\)\s*$", re.IGNORECASE)
_TWO_HAND_BASE_TYPES = {"Two Hand Sword", "Two Hand Axe", "Two Hand Mace", "Warstaff Staff"}
_BONDED_PREFIX = "Bonded:"

SQUIRE_SLOTS: tuple[tuple[str, str], ...] = (
    ("mainHand", "Main Hand"),
    ("offHand", "Off Hand"),
    ("helmet", "Helmet"),
    ("body", "Body Armour"),
    ("gloves", "Gloves"),
    ("boots", "Boots"),
)
SQUIRE_SLOT_LABELS: dict[str, str] = dict(SQUIRE_SLOTS)

_ONE_HAND_MELEE = {
    "one hand swords",
    "one hand axes",
    "one hand maces",
    "spears",
    "daggers",
    "claws",
    "flails",
}
_TWO_HAND_MELEE = {
    "two hand swords",
    "two hand axes",
    "two hand maces",
    "quarterstaves",
}
_MELEE_WEAPONS = _ONE_HAND_MELEE | _TWO_HAND_MELEE
_OFFHAND_SHIELDS = {"shields", "bucklers"}
_ARMOR_SLOT_MAP = {
    "helmets": "helmet",
    "body armours": "body",
    "gloves": "gloves",
    "boots": "boots",
}
_DISALLOWED_CLASSES = {
    "rings",
    "amulets",
    "belts",
    "life flasks",
    "mana flasks",
    "charms",
    "talismans",
    "bows",
    "crossbows",
    "wands",
    "sceptres",
    "staves",
    "quivers",
    "foci",
    "jewels",
    "traps",
}


def is_two_handed_weapon(item: dict[str, Any] | None) -> bool:
    if not isinstance(item, dict):
        return False
    item_class = str(item.get("item_class") or "").strip().lower()
    if item_class in _TWO_HAND_MELEE:
        return True
    base = load_weapon_bases().get(str(item.get("base_type") or item.get("item_class") or "").strip())
    return bool(isinstance(base, dict) and base.get("type") in _TWO_HAND_BASE_TYPES)


def _compatible_slots(item_class: str) -> set[str]:
    if item_class in _ARMOR_SLOT_MAP:
        return {_ARMOR_SLOT_MAP[item_class]}
    if item_class in _OFFHAND_SHIELDS:
        return {"offHand"}
    if item_class in _ONE_HAND_MELEE:
        return {"mainHand", "offHand"}
    if item_class in _TWO_HAND_MELEE:
        return {"mainHand"}
    return set()


def _format_summary_stats(parsed: dict[str, Any]) -> list[str]:
    stats: list[str] = []
    dps = parsed.get("dps")
    if isinstance(dps, dict) and dps.get("total_dps"):
        parts = [f"DPS: {dps['total_dps']}"]
        if dps.get("physical_dps"):
            parts.append(f"Phys {dps['physical_dps']}")
        if dps.get("elemental_dps"):
            parts.append(f"Ele {dps['elemental_dps']}")
        if dps.get("chaos_dps"):
            parts.append(f"Chaos {dps['chaos_dps']}")
        stats.append(" | ".join(parts))
    defences = parsed.get("defences")
    if isinstance(defences, dict):
        for key, value in defences.items():
            if value:
                stats.append(f"{key.replace('_', ' ').title()}: {value}")
    return stats


def parse_squire_item(raw_text: str, slot: str | None = None) -> tuple[str, dict[str, Any]]:
    """Parse a PoE 2 Ctrl+C item copy into a Squire slot and UI-compatible item dict."""
    text = (raw_text or "").strip()
    if not looks_like_item_copy(text):
        raise ValueError(NOT_AN_ITEM_MESSAGE)

    translated = english_text_for_metrics(text)
    parsed = parse_single_item(translated or text)
    if "error" in parsed:
        raise ValueError(str(parsed["error"]))

    item_class = str(parsed.get("item_class") or "").strip().lower()
    if item_class in _DISALLOWED_CLASSES:
        raise ValueError(
            "Squire can only equip non-Talisman melee martial weapons, shields, "
            "helmet, body armour, gloves, and boots."
        )

    compatible = _compatible_slots(item_class)
    if slot:
        target = slot.strip()
        if target not in SQUIRE_SLOT_LABELS:
            raise ValueError(f"Unknown Squire slot: {target}.")
        if compatible and target not in compatible:
            allowed = ", ".join(SQUIRE_SLOT_LABELS[s] for s in sorted(compatible))
            raise ValueError(
                f"{parsed.get('item_class') or 'This item'} cannot be equipped in "
                f"Squire {SQUIRE_SLOT_LABELS[target]} (valid: {allowed})."
            )
        resolved_slot = target
    else:
        if item_class in _ARMOR_SLOT_MAP:
            resolved_slot = _ARMOR_SLOT_MAP[item_class]
        elif item_class in _OFFHAND_SHIELDS:
            resolved_slot = "offHand"
        elif item_class in _MELEE_WEAPONS:
            resolved_slot = "mainHand"
        else:
            raise ValueError(
                "Could not determine a Squire slot for this item. Pick a Squire slot first."
            )

    name = str(parsed.get("name") or parsed.get("base_type") or "Unknown Item").strip()
    base_type = str(parsed.get("base_type") or parsed.get("item_class") or "").strip()
    rarity = str(parsed.get("rarity") or "").strip()

    item: dict[str, Any] = {
        "slot": resolved_slot,
        "slot_label": SQUIRE_SLOT_LABELS[resolved_slot],
        "name": name,
        "slug": name.lower().replace(" ", "-"),
        "item_class": str(parsed.get("item_class") or ""),
        "base_type": base_type,
        "quality": int(parsed.get("quality") or 0),
        "is_unique": rarity.lower() == "unique",
        "rarity": rarity,
        "icon_url": "",
        "stats": _format_summary_stats(parsed),
        "modifiers": [
            str(m)
            for m in (parsed.get("mods") or [])
            if not _RUNE_TAG_RE.search(str(m))
        ],
        "runes": [],
        "rune_mods": list(parsed.get("rune_mods") or []),
        "sockets": int(parsed.get("sockets") or 0),
    }
    for extra in ("dps", "defences", "resistances"):
        if parsed.get(extra):
            item[extra] = parsed[extra]
    return resolved_slot, item


def ordered_squire_items(gear: dict[str, dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Return equipped Squire items in canonical slot order."""
    if not isinstance(gear, dict):
        return []
    out: list[dict[str, Any]] = []
    for slot_id, label in SQUIRE_SLOTS:
        item = gear.get(slot_id)
        if isinstance(item, dict):
            out.append({**item, "slot": slot_id, "slot_label": label})
    return out


def find_squire_item_set(root: ET.Element) -> ET.Element | None:
    """Locate the PoB2 <ItemSet> linked to Summon Squire (skillMinionItemSet or title='Squire')."""
    items_el = root.find("Items")
    if items_el is None:
        return None
    item_sets = items_el.findall("ItemSet")
    if not item_sets:
        return None
    active_set_id = items_el.attrib.get("activeItemSet")
    active_set = next(
        (s for s in item_sets if active_set_id and s.attrib.get("id") == active_set_id),
        item_sets[0],
    )
    by_id = {s.attrib.get("id"): s for s in item_sets if s.attrib.get("id")}

    skills_el = root.find("Skills")
    if skills_el is not None:
        active_ss_id = skills_el.attrib.get("activeSkillSet")
        skill_sets = skills_el.findall("SkillSet")
        target_ss = next(
            (ss for ss in skill_sets if active_ss_id and ss.attrib.get("id") == active_ss_id),
            skill_sets[0] if skill_sets else skills_el,
        )
        for gem in target_ss.findall("Skill/Gem"):
            skill_minion = (gem.attrib.get("skillMinion") or "").strip().lower()
            skill_id = (gem.attrib.get("skillId") or "").strip()
            name_spec = (gem.attrib.get("nameSpec") or "").strip().lower()
            if skill_minion == "squire" or skill_id == "SquireCompanionPlayer" or "summon squire" in name_spec:
                ref = gem.attrib.get("skillMinionItemSet") or gem.attrib.get("skillMinionItemSetCalcs")
                candidate = by_id.get(ref) if ref else None
                if candidate is not None and candidate is not active_set:
                    return candidate

    for iset in item_sets:
        if iset is not active_set and (iset.attrib.get("title") or "").strip().lower() == "squire":
            return iset
    return None


def squire_gear_from_build(loaded_build: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Extract Squire items imported from PoB2 on the loaded build or its active variant."""
    if not isinstance(loaded_build, dict):
        return {}
    gear: dict[str, dict[str, Any]] = {}
    for src in (_active_build_source(loaded_build), loaded_build):
        for item in src.get("squire_items") or []:
            if not isinstance(item, dict):
                continue
            slot = str(item.get("slot") or "")
            if slot in SQUIRE_SLOT_LABELS and slot not in gear:
                gear[slot] = item
        if gear:
            break
    return gear


def merge_squire_gear(
    loaded_build: dict[str, Any] | None,
    stored_gear: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Merge PoB2-imported Squire items with manual overrides and removal tombstones (value None)."""
    merged = dict(squire_gear_from_build(loaded_build))
    if isinstance(stored_gear, dict):
        for slot, item in stored_gear.items():
            if slot not in SQUIRE_SLOT_LABELS:
                continue
            if item is None:
                merged.pop(slot, None)
            elif isinstance(item, dict):
                merged[slot] = item
    return merged


def has_squire_build(loaded_build: dict[str, Any] | None) -> bool:
    """True when the loaded build is a Knight or uses Summon Squire."""
    if not isinstance(loaded_build, dict):
        return False

    for src in (loaded_build, _active_build_source(loaded_build)):
        if str(src.get("ascendancy") or "").strip().lower() == "knight":
            return True
        for skill in src.get("skills") or []:
            if not isinstance(skill, dict):
                continue
            if "summon squire" in str(skill.get("name") or "").lower():
                return True
            for support in skill.get("supports") or []:
                if isinstance(support, dict) and "summon squire" in str(support.get("name") or "").lower():
                    return True
    return False


def _format_squire_item_line(item: dict[str, Any]) -> str:
    label = item.get("slot_label") or SQUIRE_SLOT_LABELS.get(str(item.get("slot") or ""), "Slot")
    name = item.get("name") or item.get("base_type") or "Item"
    meta_parts = [p for p in (item.get("base_type"), item.get("rarity")) if p and p != name]
    meta = f" ({', '.join(meta_parts)})" if meta_parts else ""
    chunks = [f"- **{label}:** {name}{meta}"]

    dps = item.get("dps")
    if isinstance(dps, dict) and dps.get("total_dps"):
        chunks.append(f"DPS {dps['total_dps']}")
    defences = item.get("defences")
    if isinstance(defences, dict):
        d_parts = [f"{k.replace('_', ' ').title()} {v}" for k, v in defences.items() if v]
        if d_parts:
            chunks.append(", ".join(d_parts))
    resistances = item.get("resistances")
    if isinstance(resistances, dict):
        r_parts = [
            f"{k.capitalize()} {v}%"
            for k, v in resistances.items()
            if k in ("fire", "cold", "lightning", "chaos") and v
        ]
        if r_parts:
            chunks.append("Res: " + ", ".join(r_parts))
    rune_mods = [str(m).strip() for m in (item.get("rune_mods") or []) if str(m).strip()]
    if rune_mods:
        chunks.append("Runes: " + "; ".join(rune_mods[:4]))
    mods = [str(m).strip() for m in (item.get("modifiers") or []) if str(m).strip()]
    if mods:
        chunks.append("Mods: " + "; ".join(mods[:10]))
    return " | ".join(chunks)


def default_squire_config() -> dict[str, Any]:
    return {
        "skill_damage_pct": 100.0,
        "skill_speed_pct": 100.0,
        "recent_skills": 1,
    }


def _clamp_float(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return max(lo, min(hi, num))


def normalize_squire_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    cfg = default_squire_config()
    if not isinstance(raw, dict):
        return cfg
    cfg["skill_damage_pct"] = round(_clamp_float(raw.get("skill_damage_pct"), 100.0, 10.0, 2000.0), 1)
    cfg["skill_speed_pct"] = round(_clamp_float(raw.get("skill_speed_pct"), 100.0, 10.0, 500.0), 1)
    try:
        recent = int(round(float(raw.get("recent_skills", 1))))
    except (TypeError, ValueError):
        recent = 1
    cfg["recent_skills"] = max(0, min(5, recent))
    return cfg


def extract_squire_config(stored: dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(stored, dict) and isinstance(stored.get("_config"), dict):
        return normalize_squire_config(stored["_config"])
    return default_squire_config()


MAX_SQUIRE_SKILLS = 5
_ROMAN_TIER_RE = re.compile(r"\s+(?:I|II|III|IV|V)$")
_SUPPORT_MORE_DMG_RE = re.compile(
    r"(\d+(?:\.\d+)?)%\s+(more|less)\s+(?:Attack\s+|Melee\s+|Physical\s+|Elemental\s+)?Damage\b",
    re.IGNORECASE,
)
_SUPPORT_MORE_AS_RE = re.compile(
    r"(\d+(?:\.\d+)?)%\s+(more|less)\s+Attack\s+Speed\b",
    re.IGNORECASE,
)


def normalize_squire_skills(raw: list[Any] | None) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()[:60]
        if not name:
            continue
        kind = "support" if str(entry.get("kind") or "").strip().lower() == "support" else "skill"
        try:
            level = max(1, min(40, int(round(float(entry.get("level", 20))))))
        except (TypeError, ValueError):
            level = 20
        try:
            quality = max(0, min(30, int(round(float(entry.get("quality", 0))))))
        except (TypeError, ValueError):
            quality = 0
        out.append({"name": name, "kind": kind, "level": level, "quality": quality})
        if len(out) >= MAX_SQUIRE_SKILLS:
            break
    return out


def _support_gem_index() -> dict[str, dict[str, Any]]:
    try:
        from app.pob_gems import load_gems

        gems = load_gems() or []
    except Exception:
        return {}
    return {
        str(g.get("name") or "").strip().lower(): g
        for g in gems
        if isinstance(g, dict) and g.get("support") and g.get("name")
    }


def squire_skills_from_build(loaded_build: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Extract skills/supports socketed inside the Summon Squire group of a PoB2 build."""
    active = _active_build_source(loaded_build)
    support_idx = _support_gem_index()
    for skill in active.get("skills") or []:
        if not isinstance(skill, dict):
            continue
        if "summon squire" not in str(skill.get("name") or "").lower():
            continue
        raw_entries: list[dict[str, Any]] = []
        for sub in skill.get("supports") or []:
            if not isinstance(sub, dict):
                continue
            name = str(sub.get("name") or "").strip()
            if not name:
                continue
            low = name.lower()
            is_support = (
                low in support_idx
                or bool(_ROMAN_TIER_RE.search(name))
                or "support" in low
            )
            raw_entries.append(
                {
                    "name": name,
                    "kind": "support" if is_support else "skill",
                    "level": sub.get("level") or 20,
                    "quality": sub.get("quality") or 0,
                }
            )
        return normalize_squire_skills(raw_entries)
    return []


def merge_squire_skills(
    loaded_build: dict[str, Any] | None,
    stored: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if isinstance(stored, dict) and "_skills" in stored:
        return normalize_squire_skills(stored.get("_skills"))
    return squire_skills_from_build(loaded_build)


_ALLY_MH_SHARE_RE = re.compile(
    r"Allies in your Presence gain added Attack Damage equal\s+to\s+(\d+(?:\.\d+)?)%\s+of your main hand Weapon'?s damage",
    re.IGNORECASE,
)
_ALLY_FLAT_DMG_RE = re.compile(
    r"(?:Allies in your Presence|Minions|Companions).*?Adds\s+(\d+)\s+to\s+(\d+)\s+(?:Physical|Fire|Cold|Lightning|Chaos)\s+Damage",
    re.IGNORECASE,
)
_ALLY_INC_DMG_RE = re.compile(
    r"(?:Minions|Allies in your Presence|Companions)\s+deal\s+(\d+(?:\.\d+)?)%\s+increased\s+(?:Attack\s+|Melee\s+|Physical\s+|Elemental\s+)?Damage",
    re.IGNORECASE,
)
_ALLY_INC_SPEED_RE = re.compile(
    r"(?:Minions|Allies in your Presence|Companions)\s+have\s+(\d+(?:\.\d+)?)%\s+increased\s+Attack(?:\s+and\s+Cast)?\s+Speed",
    re.IGNORECASE,
)
_ALLY_INC_CRIT_RE = re.compile(
    r"(?:Minions|Allies in your Presence|Companions)\s+have\s+(\d+(?:\.\d+)?)%\s+increased\s+Critical\s+Hit\s+Chance",
    re.IGNORECASE,
)
_ALLY_INC_CRIT_BONUS_RE = re.compile(
    r"(?:Minions|Allies in your Presence|Companions)\s+have\s+(\d+(?:\.\d+)?)%\s+increased\s+Critical\s+Damage\s+Bonus",
    re.IGNORECASE,
)
_SQUIRE_FLAT_ATK_RE = re.compile(
    r"Adds\s+(\d+)\s+to\s+(\d+)\s+(?:Physical|Fire|Cold|Lightning|Chaos)\s+Damage\s+to\s+Attacks",
    re.IGNORECASE,
)
_SQUIRE_INC_DMG_RE = re.compile(
    r"(\d+(?:\.\d+)?)%\s+increased\s+(?:Attack|Melee|Physical|Elemental)\s+Damage",
    re.IGNORECASE,
)
_SQUIRE_INC_SPEED_RE = re.compile(
    r"(\d+(?:\.\d+)?)%\s+increased\s+Attack\s+Speed",
    re.IGNORECASE,
)
_SQUIRE_INC_CRIT_RE = re.compile(
    r"(\d+(?:\.\d+)?)%\s+increased\s+Critical\s+Hit\s+Chance",
    re.IGNORECASE,
)
_SQUIRE_INC_CRIT_BONUS_RE = re.compile(
    r"(\d+(?:\.\d+)?)%\s+increased\s+Critical\s+Damage\s+Bonus",
    re.IGNORECASE,
)
_FLAT_STR_RE = re.compile(r"\+(\d+)\s+to\s+Strength\b", re.IGNORECASE)
_FLAT_STR_PAIR_RE = re.compile(r"\+(\d+)\s+to\s+Strength\s+and\s+(?:Dexterity|Intelligence)\b", re.IGNORECASE)
_FLAT_ALL_ATTR_RE = re.compile(r"\+(\d+)\s+to\s+all\s+Attributes\b", re.IGNORECASE)


def _active_build_source(loaded_build: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(loaded_build, dict):
        return {}
    variants = loaded_build.get("variants")
    if isinstance(variants, list):
        idx = loaded_build.get("active_variant_idx")
        if isinstance(idx, int) and 0 <= idx < len(variants) and isinstance(variants[idx], dict):
            return variants[idx]
        if variants and isinstance(variants[0], dict):
            return variants[0]
    return loaded_build


def _item_mod_lines(item: dict[str, Any] | None) -> list[str]:
    if not isinstance(item, dict):
        return []
    out: list[str] = []
    seen_runes: set[str] = set()
    for raw in item.get("rune_mods") or []:
        line = " ".join(_RUNE_TAG_RE.sub("", str(raw)).split())
        if not line or line.startswith(_BONDED_PREFIX):
            continue
        out.append(line)
        seen_runes.add(line.lower())
    for raw in item.get("modifiers") or []:
        text = str(raw)
        is_rune = bool(_RUNE_TAG_RE.search(text))
        line = " ".join(_RUNE_TAG_RE.sub("", text).split())
        if not line or line.startswith(_BONDED_PREFIX):
            continue
        if is_rune and line.lower() in seen_runes:
            continue
        out.append(line)
    return out


def _item_weapon_metrics(item: dict[str, Any] | None) -> tuple[float, float, float] | None:
    """Return ``(avg_hit, aps, crit_chance_pct)`` for a weapon item, or None."""
    if not isinstance(item, dict):
        return None
    dps = item.get("dps")
    if isinstance(dps, dict) and dps.get("total_dps") and dps.get("attacks_per_second"):
        aps = float(dps["attacks_per_second"])
        if aps > 0:
            avg_hit = float(dps["total_dps"]) / aps
            crit = float(dps.get("critical_hit_chance_pct") or 5.0)
            return avg_hit, aps, crit
    calc = weapon_dps_from_base(
        item.get("base_type") or item.get("item_class"),
        _item_mod_lines(item),
        item.get("quality") or 0,
    )
    if isinstance(calc, dict) and calc.get("total_dps") and calc.get("attacks_per_second"):
        aps = float(calc["attacks_per_second"])
        if aps > 0:
            avg_hit = float(calc["total_dps"]) / aps
            crit = float(calc.get("critical_hit_chance_pct") or 5.0)
            return avg_hit, aps, crit
    return None


def calculate_squire_dps(
    gear: dict[str, dict[str, Any]] | None,
    loaded_build: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    skills: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Calculate Squire DPS (using PoB2 MinionDPS when > 0, else a deterministic estimate)."""
    norm_skills = normalize_squire_skills(skills)
    active_skills = [s for s in norm_skills if s["kind"] == "skill"]
    support_gems = [s for s in norm_skills if s["kind"] == "support"]
    cfg = normalize_squire_config(config)
    if config is None and active_skills:
        cfg["recent_skills"] = min(5, len(active_skills))
    squire_gear = gear if isinstance(gear, dict) else {}
    notes: list[str] = []
    contributors: list[str] = []

    mh_metrics = _item_weapon_metrics(squire_gear.get("mainHand"))
    oh_metrics = (
        None
        if is_two_handed_weapon(squire_gear.get("mainHand"))
        else _item_weapon_metrics(squire_gear.get("offHand"))
    )
    if mh_metrics and oh_metrics:
        weapon_avg_hit = (mh_metrics[0] + oh_metrics[0]) / 2.0
        base_aps = ((mh_metrics[1] + oh_metrics[1]) / 2.0) * 1.10
        base_crit = (mh_metrics[2] + oh_metrics[2]) / 2.0
        contributors.append("Dual-wield (+10% AS)")
    elif mh_metrics:
        weapon_avg_hit, base_aps, base_crit = mh_metrics
    elif oh_metrics:
        weapon_avg_hit, base_aps, base_crit = oh_metrics
    else:
        weapon_avg_hit, base_aps, base_crit = 12.0, 1.2, 5.0
        notes.append("No Squire weapon equipped — using unarmed base + Presence/flat added damage.")

    presence_added_hit = 0.0
    squire_flat_hit = 0.0
    increased_damage_pct = 0.0
    attack_speed_pct = 0.0
    inc_crit_chance_pct = 0.0
    inc_crit_bonus_pct = 0.0

    active = _active_build_source(loaded_build)
    passives = active.get("passives") if isinstance(active.get("passives"), dict) else {}
    from app.pob_parser import weapon_set_node_ids

    ws_nodes, active_ws = weapon_set_node_ids(passives)
    inactive_node_ids = {nid for key, ids in ws_nodes.items() if key != active_ws for nid in ids}
    ws_suffix = "Swap" if active_ws == "2" else "Set3" if active_ws == "3" else ""
    mh_slot = f"mainHand{ws_suffix}"
    oh_slot = f"offHand{ws_suffix}"

    base_items = [it for it in (active.get("items") or []) if isinstance(it, dict)]
    swap_items = [it for it in (active.get("swap_items") or []) if isinstance(it, dict)]
    player_items = [
        it for it in base_items if ws_suffix == "" or it.get("slot") not in ("mainHand", "offHand")
    ]
    active_swap = [it for it in swap_items if it.get("slot") in (mh_slot, oh_slot)]
    if active_swap:
        player_items.extend(active_swap)
    elif ws_suffix:
        player_items.extend(it for it in base_items if it.get("slot") in ("mainHand", "offHand"))

    player_mh = next((it for it in player_items if it.get("slot") == mh_slot), None)
    if player_mh is None and ws_suffix:
        player_mh = next((it for it in player_items if it.get("slot") == "mainHand"), None)
    player_mh_metrics = _item_weapon_metrics(player_mh)
    player_mh_hit = player_mh_metrics[0] if player_mh_metrics else 0.0

    stat_lines: list[str] = []
    for it in player_items:
        stat_lines.extend(_item_mod_lines(it))
    if passives.get("selected_ids"):
        try:
            tree_nodes = get_passive_tree().nodes
            for nid in passives["selected_ids"]:
                if str(nid) in inactive_node_ids:
                    continue
                node = tree_nodes.get(str(nid))
                if isinstance(node, dict):
                    stat_lines.extend(" ".join(str(s).split()) for s in (node.get("stats") or []) if s)
        except Exception:
            pass
    for jewel in passives.get("jewels") or []:
        if isinstance(jewel, dict):
            stat_lines.extend(_item_mod_lines(jewel))

    presence_mh_pct = 0.0
    # Join wrapped multi-line mods from PoB2 XML (e.g. The Fallen Formation)
    combined_player_text = "\n".join(stat_lines)
    for m in _ALLY_MH_SHARE_RE.finditer(combined_player_text):
        pct = float(m.group(1))
        presence_mh_pct += pct
        if player_mh_hit > 0:
            presence_added_hit += player_mh_hit * pct / 100.0
    for line in stat_lines:
        for m in _ALLY_FLAT_DMG_RE.finditer(line):
            presence_added_hit += (float(m.group(1)) + float(m.group(2))) / 2.0
        for m in _ALLY_INC_DMG_RE.finditer(line):
            increased_damage_pct += float(m.group(1))
        for m in _ALLY_INC_SPEED_RE.finditer(line):
            attack_speed_pct += float(m.group(1))
        for m in _ALLY_INC_CRIT_RE.finditer(line):
            inc_crit_chance_pct += float(m.group(1))
        for m in _ALLY_INC_CRIT_BONUS_RE.finditer(line):
            inc_crit_bonus_pct += float(m.group(1))

    if presence_mh_pct > 0:
        contributors.append(f"Presence +{presence_mh_pct:g}% MH dmg")

    has_crown_of_eyes = False
    has_iron_will = False
    squire_str = 100
    for slot_id, item in squire_gear.items():
        if slot_id not in SQUIRE_SLOT_LABELS or not isinstance(item, dict):
            continue
        is_weapon_slot = slot_id in ("mainHand", "offHand")
        for line in _item_mod_lines(item):
            low = line.lower()
            if "increases and reductions to spell damage also apply to attacks" in low:
                has_crown_of_eyes = True
            if low == "iron will":
                has_iron_will = True
            for m in _FLAT_STR_RE.finditer(line):
                squire_str += int(m.group(1))
            for m in _FLAT_STR_PAIR_RE.finditer(line):
                squire_str += int(m.group(1))
            for m in _FLAT_ALL_ATTR_RE.finditer(line):
                squire_str += int(m.group(1))
            if is_weapon_slot:
                continue
            for m in _SQUIRE_FLAT_ATK_RE.finditer(line):
                squire_flat_hit += (float(m.group(1)) + float(m.group(2))) / 2.0
            for m in _SQUIRE_INC_DMG_RE.finditer(line):
                increased_damage_pct += float(m.group(1))
            for m in _SQUIRE_INC_SPEED_RE.finditer(line):
                attack_speed_pct += float(m.group(1))
            for m in _SQUIRE_INC_CRIT_RE.finditer(line):
                inc_crit_chance_pct += float(m.group(1))
            for m in _SQUIRE_INC_CRIT_BONUS_RE.finditer(line):
                inc_crit_bonus_pct += float(m.group(1))

    if has_crown_of_eyes and has_iron_will:
        iron_will_pct = (squire_str // 10) * 2.0
        increased_damage_pct += iron_will_pct
        contributors.append(f"Crown of Eyes + Iron Will (+{iron_will_pct:g}% inc, ~{squire_str} Str)")

    base_hit = weapon_avg_hit + presence_added_hit + squire_flat_hit
    skill_mult = cfg["skill_damage_pct"] / 100.0
    inc_mult = 1.0 + increased_damage_pct / 100.0
    more_damage_pct = 20.0 * cfg["recent_skills"]
    more_mult = 1.0 + more_damage_pct / 100.0
    support_as_mult = 1.0
    if support_gems:
        support_idx = _support_gem_index()
        for sg in support_gems:
            meta = support_idx.get(sg["name"].lower())
            if not meta:
                continue
            applied = False
            for eff in meta.get("effects") or []:
                text = " ".join(str(eff).split())
                for m in _SUPPORT_MORE_DMG_RE.finditer(text):
                    pct = float(m.group(1))
                    factor = 1.0 + pct / 100.0 if m.group(2).lower() == "more" else max(0.1, 1.0 - pct / 100.0)
                    more_mult *= factor
                    applied = True
                for m in _SUPPORT_MORE_AS_RE.finditer(text):
                    pct = float(m.group(1))
                    factor = 1.0 + pct / 100.0 if m.group(2).lower() == "more" else max(0.1, 1.0 - pct / 100.0)
                    support_as_mult *= factor
                    applied = True
            if applied:
                contributors.append(f"Support: {sg['name']}")

    crit_chance_pct = min(100.0, base_crit * (1.0 + inc_crit_chance_pct / 100.0))
    crit_bonus = 1.0 * (1.0 + inc_crit_bonus_pct / 100.0)
    crit_multiplier = 1.0 + crit_bonus
    effective_crit_mult = 1.0 + (crit_chance_pct / 100.0) * crit_bonus

    average_hit = base_hit * skill_mult * inc_mult * more_mult * effective_crit_mult
    aps = base_aps * (cfg["skill_speed_pct"] / 100.0) * (1.0 + attack_speed_pct / 100.0) * support_as_mult
    estimated_dps = average_hit * aps

    if increased_damage_pct > 0:
        contributors.append(f"Inc +{increased_damage_pct:g}%")
    if more_damage_pct > 0:
        contributors.append(f"More +{more_damage_pct:g}% ({cfg['recent_skills']} skills)")
    if attack_speed_pct > 0:
        contributors.append(f"AS +{attack_speed_pct:g}%")

    pob_stats = (loaded_build or {}).get("pob_stats") if isinstance(loaded_build, dict) else {}
    minion = (pob_stats or {}).get("minion") if isinstance(pob_stats, dict) else {}
    pob2_minion_dps = float((minion or {}).get("dps") or 0)
    pob2_minion_life = float((minion or {}).get("life") or 0)
    pob2_minion_ehp = float((minion or {}).get("ehp") or 0)
    source = "pob2" if pob2_minion_dps > 0 else "estimate"
    if source == "estimate":
        notes.append(
            "PoB2 reports 0 Minion DPS for Summon Squire; showing deterministic estimate "
            "(excludes enemy resists, accuracy, and unlisted support gem multipliers)."
        )

    return {
        "source": source,
        "pob2_minion_dps": round(pob2_minion_dps, 1),
        "pob2_minion_life": round(pob2_minion_life, 1),
        "pob2_minion_ehp": round(pob2_minion_ehp, 1),
        "estimated_dps": round(estimated_dps, 1),
        "average_hit": round(average_hit, 1),
        "aps": round(aps, 2),
        "crit_chance_pct": round(crit_chance_pct, 1),
        "crit_multiplier": round(crit_multiplier, 2),
        "config": cfg,
        "breakdown": {
            "weapon_avg_hit": round(weapon_avg_hit, 1),
            "presence_added_hit": round(presence_added_hit, 1),
            "squire_flat_hit": round(squire_flat_hit, 1),
            "player_main_hand_avg_hit": round(player_mh_hit, 1),
            "increased_damage_pct": round(increased_damage_pct, 1),
            "more_damage_pct": round(more_damage_pct, 1),
            "attack_speed_pct": round(attack_speed_pct, 1),
            "inc_crit_chance_pct": round(inc_crit_chance_pct, 1),
            "inc_crit_bonus_pct": round(inc_crit_bonus_pct, 1),
            "contributors": contributors,
        },
        "notes": notes,
    }


def _format_squire_gem(entry: dict[str, Any]) -> str:
    bits = [f"Lv {entry['level']}"]
    if entry.get("quality"):
        bits.append(f"{entry['quality']}%")
    return f"{entry['name']} ({'/'.join(bits)})"


def format_squire_context(
    gear: dict[str, dict[str, Any]] | None,
    loaded_build: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    skills: list[dict[str, Any]] | None = None,
) -> str:
    """Format Squire gear, socketed gems, DPS estimate, and Summon Squire rules for the AI prompt."""
    items = ordered_squire_items(gear)
    norm_skills = normalize_squire_skills(skills)
    if not items and not norm_skills and not has_squire_build(loaded_build):
        return ""

    lines = [
        "## SQUIRE COMPANION INVENTORY",
        "- Summon Squire mechanics: 6 slots only (Main Hand, Off Hand, Helmet, Body Armour, Gloves, Boots; no rings, amulet, belt, flasks, or charms). "
        "Non-Talisman melee martial weapons and shields only (2H encourages direct skill use; dual-wield/shield adds blocking/parrying). "
        "Uses only Melee Attacks, Warcries, and Marks socketed into Summon Squire (cannot use skills granted by items). "
        "Gains 20% more damage for each different skill used in the past 8 seconds. "
        "PoB2's exported stats may omit this Squire gear, so treat this inventory as authoritative for what the Squire wears.",
    ]

    dps = calculate_squire_dps(gear, loaded_build, config, norm_skills)
    dps_val = dps["pob2_minion_dps"] if dps["source"] == "pob2" else dps["estimated_dps"]
    dps_label = "PoB2 Minion DPS" if dps["source"] == "pob2" else "Estimated Squire DPS"
    dps_bits = [
        f"{dps_val:,.1f}",
        f"Avg Hit {dps['average_hit']:,.1f}",
        f"APS {dps['aps']:.2f}",
        f"Crit {dps['crit_chance_pct']:.1f}% ({dps['crit_multiplier']:.2f}x)",
    ]
    if dps["pob2_minion_life"] > 0:
        dps_bits.append(f"PoB2 Minion Life {dps['pob2_minion_life']:,.0f}")
    if dps["pob2_minion_ehp"] > 0:
        dps_bits.append(f"EHP {dps['pob2_minion_ehp']:,.0f}")
    lines.append(f"- **{dps_label}:** " + " | ".join(dps_bits))
    contribs = dps["breakdown"]["contributors"]
    if contribs:
        lines.append("- **Squire DPS scaling:** " + "; ".join(contribs))

    if norm_skills:
        active_list = [_format_squire_gem(s) for s in norm_skills if s["kind"] == "skill"]
        support_list = [_format_squire_gem(s) for s in norm_skills if s["kind"] == "support"]
        gem_parts: list[str] = []
        if active_list:
            gem_parts.append("Active: " + ", ".join(active_list))
        if support_list:
            gem_parts.append("Supports: " + ", ".join(support_list))
        lines.append("- **Socketed in Summon Squire:** " + " | ".join(gem_parts))

    if items:
        for item in items:
            lines.append(_format_squire_item_line(item))
        filled = {item["slot"] for item in items}
        empty = [label for slot_id, label in SQUIRE_SLOTS if slot_id not in filled]
        if empty:
            lines.append("Empty Squire slots: " + ", ".join(empty))
    else:
        lines.append("No Squire items have been added to the Squire inventory panel yet.")

    return "\n".join(lines)
