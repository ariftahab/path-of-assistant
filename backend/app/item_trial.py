"""Any item in the build, measured in PoB2: one from the trade site, a screenshot or the player's words, or a worn item after a craft.

A Ctrl+C copy is compared by the server itself (``item_compare``). Everything else reaches the chat only as text or a
picture, so the model names the base and the mods here and gets the same kind of result.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from app.item_compare import _character_impact

MAX_MODS = 30
_CHANGES = {
    "Life": "life", "EnergyShield": "energy_shield", "Ward": "runic_ward", "Mana": "mana", "Spirit": "spirit", "Armour": "armour",
    "Evasion": "evasion", "FireResistTotal": "fire_resistance", "ColdResistTotal": "cold_resistance",
    "LightningResistTotal": "lightning_resistance", "ChaosResistTotal": "chaos_resistance",
    "LifeRegen": "life_regen", "ManaRegen": "mana_regen", "MovementSpeedMod": "movement_speed",
    "Str": "strength", "Dex": "dexterity", "Int": "intelligence",
}
_NOTE = (
    "Whole-character results from PoB2 with the build's main skill and Config, against what is worn in that slot now. Resistances "
    "under `changes` are uncapped totals: above the maximum (usually 75) more does nothing. Nothing was changed in the build. "
    "`attributes_short`: with this item the character no longer meets the attribute requirements of the gear and gems it wears, and what "
    "needs them stops working. The numbers above do not show that. Say it first, with how much is missing. "
    "`not_calculated` lists mods PoB2 left out of these numbers: say what they do in play, with a number only when you can calculate it "
    "from the build, marked as your estimate. A new item has no quality and no runes: measure it with --quality 20 and rune mods too."
)
# PoB2's own notes in front of a mod line: {crafted}, {tags:life}, {range:0.5}
_PREFIX_RE = re.compile(r"\{[^}]*\}")


def worn_items(build_xml: str) -> dict[str, str]:
    """PoB2's text of every item the build wears, by PoB2 slot name."""
    try:
        items = ET.fromstring(build_xml).find("Items")
    except ET.ParseError:
        return {}
    if items is None:
        return {}
    texts = {item.get("id"): (item.text or "").strip() for item in items.findall("Item")}
    sets = items.findall("ItemSet")
    active = next((s for s in sets if s.get("id") == items.get("activeItemSet")), sets[0] if sets else items)
    return {
        str(slot.get("name")): texts[slot.get("itemId")]
        for slot in active.findall("Slot") if texts.get(slot.get("itemId")) and slot.get("name")
    }


def _find_slot(worn: dict[str, str], wanted: str) -> str | None:
    wanted = wanted.strip().lower()
    return next((s for s in worn if s.lower() == wanted), None) or next((s for s in worn if s.lower().startswith(wanted)), None)


def _base_of(text: str) -> str:
    """The base type line of a PoB2 item text: the third line of a rare or unique, the second of the others."""
    lines = text.splitlines()
    named = lines[0].upper().endswith(("RARE", "UNIQUE", "RELIC")) if lines else False
    return lines[2 if named else 1].strip() if len(lines) > 2 else ""


def _plain(line: str) -> str:
    return re.sub(r"\s+", " ", _PREFIX_RE.sub("", line)).strip().lower()


def _changed(text: str, add: list[str], remove: list[str]) -> tuple[str, list[str]]:
    """The item text with mods taken out and added, and the ``remove`` entries no line matched."""
    lines = text.splitlines()
    missed = []
    # Only below the header: a mod may contain the item's name
    start = next((i + 1 for i, line in enumerate(lines) if line.startswith("Implicits:")), 3)
    for entry in remove:
        found = next((i for i in range(start, len(lines)) if _plain(entry) and _plain(entry) in _plain(lines[i])), None)
        if found is None:
            missed.append(entry)
            continue
        del lines[found]
        implicits = re.match(r"Implicits: (\d+)$", lines[start - 1])
        if implicits and found < start + int(implicits.group(1)):
            lines[start - 1] = f"Implicits: {int(implicits.group(1)) - 1}"
    return "\n".join(lines + add), missed


def _verdict(dps: float | None, ehp: float | None) -> str:
    dps, ehp = dps or 0, ehp or 0
    if abs(dps) < 0.5 and abs(ehp) < 0.5:
        return "no measurable difference"
    if dps > -0.5 and ehp > -0.5:
        return "better"
    if dps < 0.5 and ehp < 0.5:
        return "worse"
    return "more damage, less survival" if dps > 0 else "more survival, less damage"


def _slot_row(result: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    impact = _character_impact(result, entry, None)
    base, after = result.get("base") or {}, entry.get("stats") or {}
    ehp = None
    if impact.get("ehp_before"):
        ehp = round((impact["ehp_after"] - impact["ehp_before"]) / impact["ehp_before"] * 100, 1)
    row = {
        "slot": entry.get("slot"), "replaces": entry.get("equipped"), "verdict": _verdict(impact.get("dps_pct"), ehp),
        **{k: impact.get(k) for k in ("dps_before", "dps_after", "dps_pct", "dps_before_without_barrage", "dps_after_without_barrage", "ehp_before", "ehp_after")},
        "ehp_pct": ehp, "attributes_short": impact.get("attributes_short"), "resistances": impact.get("resistances"),
        "changes": {
            label: round(after[key] - base[key], 2)
            for key, label in _CHANGES.items() if key in after and key in base and abs(after[key] - base[key]) >= 0.01
        },
        **{k: entry[k] for k in ("points", "path", "path_dps_pct", "path_ehp_pct") if entry.get(k) is not None},
    }
    if row["attributes_short"]:
        row["verdict"] += ", but it breaks an attribute requirement"
    return {k: v for k, v in row.items() if v not in (None, {}, [])}


def try_item(
    build_xml: str, engine: Any, base: str | None = None, mods: list[str] | None = None, slot: str | None = None,
    change: str | None = None, remove: list[str] | None = None, name: str | None = None, rarity: str = "rare", quality: int | None = None,
) -> dict[str, Any]:
    """PoB2's result for an item made of ``base`` and ``mods``, or for the item worn in ``change`` with mods added and removed."""
    mods = [line.strip() for mod in mods or [] for line in mod.splitlines() if line.strip()][:MAX_MODS]
    worn = worn_items(build_xml)
    missed: list[str] = []
    guessed_base = False
    if change:
        slot = _find_slot(worn, change)
        if not slot:
            return {"ok": False, "error": "unknown_slot", "message": f"Nothing is worn in '{change}'.", "slots": sorted(worn)}
        text, missed = _changed(worn[slot], mods, remove or [])
        if quality is not None:
            text = re.sub(r"(?m)^Quality: .*\n", "", text)
            text = re.sub(r"(?m)^(Implicits: )", rf"Quality: {quality}\n\1", text, count=1)
    else:
        if not mods:
            return {"ok": False, "error": "no_mods", "message": "Give every mod of the item with --mod, in English."}
        if not base:
            own = _find_slot(worn, slot or "")
            if not slot or not own:
                return {"ok": False, "error": "no_base", "message": "Give --base, or --slot to use the base worn there.", "slots": sorted(worn)}
            base, guessed_base = _base_of(worn[own]), True
            if worn[own].upper().startswith("RARITY: MAGIC"):
                rarity = "magic"  # its base stands inside its name, where PoB2 looks for it only on a magic item
        header = [f"Rarity: {rarity.upper()}", *([] if rarity == "magic" and guessed_base else [name or "Tried Item"]), base.strip()]
        text = "\n".join([*header, *([f"Quality: {quality}"] if quality else []), "Implicits: 0", *mods])
    result = engine.compare_item(build_xml, text)
    if not result or not result.get("slots"):
        reason = "PoB2 could not calculate this item"
        if not change:
            reason += f": check that '{base}' is the exact English base type (`items --name`), or leave --base out and give --slot"
        return {"ok": False, "error": "not_calculated", "message": reason + ". If it fails again, judge the item yourself and say so."}
    entries = result["slots"]
    if slot:
        entries = [e for e in entries if str(e.get("slot", "")).lower().startswith(slot.lower())] or entries
    unread = [str(line) for line in result.get("unsupported") or [] if line]
    out: dict[str, Any] = {
        "ok": True, "source": "Path of Building 2", "tried": mods, "removed": [r for r in remove or [] if r not in missed] if change else [], "base": base or _base_of(text),
        "results": [_slot_row(result, e) for e in entries], "not_calculated": unread, "not_found_to_remove": missed, "note": _NOTE,
    }
    if guessed_base:
        out["base_note"] = "The base is that of the worn item: the real one may have another implicit or other base defences."
    return {k: v for k, v in out.items() if v not in (None, [])}
