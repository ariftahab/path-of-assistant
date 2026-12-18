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

from app.pob_engine import find_pob2_install

ENDGAME_GUIDE_PATH = Path(__file__).resolve().parents[1] / "data" / "item_analyzer_endgame.json"

ORDER = [
    "Weapon 1", "Weapon 2 Swap", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet",
    "Ring 1", "Ring 2", "Belt", "Flask 1", "Flask 2",
]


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
    move_speed = sum(int(x) for x in re.findall(r"(\d+)% increased Movement Speed", raw))
    rarity = ""
    m = re.search(r"^Rarity: (\w+)", raw, re.M)
    if m:
        rarity = m.group(1)
    return {
        "life": life, "mana": mana, "regen": regen, "res": res, "all_res": all_res,
        "spell_levels": sum(spell_levels), "more_spell": more_spell, "extra": extra,
        "cast_speed": cast_speed, "move_speed": move_speed, "rarity": rarity,
        "charm2": "Has 2 Charm Slots" in raw,
    }


def slot_kind(slot: str) -> str:
    if "Swap" in slot:
        return "swap"
    if slot.startswith("Weapon"):
        return "weapon"
    if slot.startswith("Flask"):
        return "flask"
    names = {
        "Helmet": "helmet", "Body Armour": "body", "Gloves": "gloves", "Boots": "boots",
        "Belt": "belt", "Amulet": "amulet", "Ring 1": "ring", "Ring 2": "ring", "Ring 3": "ring",
    }
    return names.get(slot, "other")


def collect_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for s in data.get("slots", []):
        if (s.get("selItemId") or 0) == 0 or not s.get("itemName"):
            continue
        rem = s.get("remove") or {}
        deltas = rem.get("deltas") if isinstance(rem, dict) else None
        if not isinstance(deltas, dict):
            deltas = {}
        mods = parse_mods(s.get("raw"))
        items.append({
            "slot": s.get("slotName", ""),
            "kind": slot_kind(s.get("slotName", "")),
            "name": s.get("itemName", ""),
            "base": s.get("baseName", ""),
            "rarity": s.get("rarity", ""),
            "ilvl": s.get("itemLevel"),
            "raw": s.get("raw") or "",
            "mods": mods,
            "deltas": deltas,
        })
    return items


def weakness_flags(item: dict[str, Any]) -> list[tuple[str, int]]:
    flags: list[tuple[str, int]] = []
    kind = item["kind"]
    m = item["mods"]
    if kind == "weapon":
        if m["spell_levels"] <= 0:
            flags.append(("no +Spell Skill Levels", 2))
        if m["more_spell"] <= 0:
            flags.append(("no % more Spell Damage", 2))
        if not m["extra"]:
            flags.append(("no Damage as Extra", 1))
        if m["cast_speed"] <= 0:
            flags.append(("no Cast Speed", 0))
        if m["regen"] <= 0:
            flags.append(("no Mana Regeneration", 1))
    elif kind == "flask":
        if m["rarity"] == "NORMAL":
            flags.append(("normal flask: no affixes", 2))
        else:
            flags.append(("guide wants increased recovery + charges gained per second", 1))
    elif kind in ("helmet", "body", "gloves", "boots", "belt", "amulet", "ring"):
        if m["life"] <= 0:
            flags.append(("no +maximum Life", 2))
        elif m["life"] < 20:
            flags.append(("low +maximum Life (%d)" % m["life"], 2))
        total_res = sum(m["res"].values())
        if total_res <= 0:
            flags.append(("no elemental resistances", 2))
        elif total_res < 20:
            flags.append(("low elemental resistances (%d total)" % total_res, 1))
        if m["mana"] <= 0 and m["regen"] <= 0 and kind != "belt":
            flags.append(("no Mana or Mana Regen", 1))
        if kind == "boots" and m["move_speed"] < 15:
            flags.append(("low movement speed (%d%%)" % m["move_speed"], 1))
        if kind == "belt" and not m["charm2"]:
            flags.append(("missing 2-Charm-Slot implicit", 5))
    return flags


def res_totals(base: dict[str, Any], penalty: float = -60.0) -> dict[str, float]:
    """Gear + ascendancy totals before the PoB2 resistance penalty."""
    offset = -float(penalty)
    return {
        "Fire": (base.get("FireResist", 0) or 0) + offset,
        "Cold": (base.get("ColdResist", 0) or 0) + offset,
        "Lightning": (base.get("LightningResist", 0) or 0) + offset,
    }


def item_rating(item: dict[str, Any], base: dict[str, Any]) -> str:
    kind = item["kind"]
    m = item["mods"]
    if kind == "swap":
        return "Not active"
    flags = weakness_flags(item)
    score = sum(w for _, w in flags)
    if kind == "weapon":
        core = int(m["spell_levels"] > 0) + int(m["more_spell"] > 0) + int(bool(m["extra"]))
        if core >= 3:
            return "Excellent"
        if core == 2:
            return "Good"
        if core == 1:
            return "OK"
        return "Weak"
    if kind == "belt":
        if not m["charm2"]:
            return "Weak"
        if score == 0:
            return "Excellent"
        return "Good" if score <= 2 else "OK"
    if kind == "flask":
        raw = item["raw"]
        if m["rarity"] == "NORMAL":
            return "Weak"
        prefix_ok = "Recovered" in raw
        suffix_good = "Charges gained" in raw
        suffix_alt = "reduced Charges per use" in raw
        if prefix_ok and suffix_good:
            return "Excellent"
        if prefix_ok and suffix_alt:
            return "Good"
        return "OK"
    base_dps = base.get("CombinedDPS") or 0
    dd = item["deltas"].get("CombinedDPS", 0)
    dps_pct = (dd / base_dps * 100.0) if base_dps else 0.0
    if kind == "amulet" and dps_pct <= -3.0:
        score -= 2
    if score <= 1:
        return "Excellent"
    if score == 2:
        return "Good"
    if score == 3:
        return "OK"
    if score <= 5:
        return "Weak"
    return "Very weak"


def signed(v: float, d: int = 0) -> str:
    if abs(v) < 0.0005:
        return "0"
    s = ("{:,.%df}" % d).format(float(v))
    return s if v < 0 else "+" + s


def suggest_mods(item: dict[str, Any], base: dict[str, Any], penalty: float = -60.0) -> str:
    kind = item["kind"]
    m = item["mods"]
    totals = res_totals(base, penalty)
    order = sorted(totals, key=lambda k: totals[k])
    res_pair = " and ".join(order[:2])
    res_line = "+#%% to %s Resistance (or +#%% to all Elemental Resistances); gear totals now Fire %s, Cold %s, Lightning %s" % (
        res_pair, signed(totals["Fire"]), signed(totals["Cold"]), signed(totals["Lightning"]))
    if kind == "weapon":
        parts = [
            "higher +Level of all Spell Skills / +Level of all Physical Spell Skills",
            "higher % more Spell Damage",
            "Gain #% of Damage as Extra Fire/Cold/Lightning Damage",
            "Cast Speed",
        ]
        if m["regen"] <= 0:
            parts.append("% increased Mana Regeneration Rate")
        parts.append("2x Iron Runes for extra Spell Damage (guide tip)")
        return "; ".join(parts)
    if kind == "swap":
        return "no need: this slot is inactive in the active weapon set (only matters if you weapon-swap)"
    if kind == "flask":
        what = "life" if ("Life Flask" in item["name"] or "Life Flask" in item["base"]) else "mana"
        base_text = "prefix: #% increased Amount Recovered; suffix: #% increased Charges gained per second"
        if m["rarity"] == "NORMAL":
            return base_text + " (replace the normal %s flask)" % what
        if "reduced Charges per use" in item["raw"]:
            return base_text + " (your %s flask now has increased recovery + reduced charges per use)" % what
        return base_text
    if kind == "belt":
        parts = ["Has 2 Charm Slots (implicit, required for Sacred Flow)", "+# to maximum Life",
                 "+#% to Fire and Lightning Resistance", "% increased Mana Recovery from Flasks"]
        return "; ".join(parts)
    if kind == "ring":
        return "+# to maximum Life; +Fire/Lightning Resistance (" + res_pair.lower() + " are your lowest); +# to maximum Mana and/or % increased Mana Regeneration Rate"
    if kind == "amulet":
        return "keep % increased Spell Damage + Cast Speed, then add +# to maximum Life; +Fire/Lightning Resistance; +# maximum Mana or % increased Mana Regeneration Rate"
    if kind == "boots":
        return "20%%+ increased Movement Speed; %s; +# to maximum Life; %% increased Mana Regeneration Rate; Armour/Evasion base" % res_line
    if kind in ("helmet", "body", "gloves"):
        return "+# to maximum Life (high tier); %s; %% increased Mana Regeneration Rate or +# to maximum Mana; Armour base" % res_line
    return "+# to maximum Life; " + res_line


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


def snapshot_lines(data: dict[str, Any], items: list[dict[str, Any]], penalty: float = -60.0) -> list[str]:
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
    lines.append("- Charms equipped: %d. PoB counts %s empty charm slot(s) => Sacred Flow gives %s Spirit (40 per empty slot)." % (
        len(charm_equipped), empty_charms if empty_charms is not None else "?", fnum(b.get("Spirit", 0))))
    if empty_charms == 2:
        lines.append("  - Guide needs 3 empty slots (belt 2 + the Act 2 side quest's +1). PoB import does not model that quest slot, so if your in-game panel shows 3 slots your Spirit should be 120, not 80. Check this in game.")
    lines.append("- Resistances, Spirit and quest rewards in PoB can differ from in game (see notes at the end).")
    return lines


def short_name(item: dict[str, Any]) -> str:
    return item["name"].split(",")[0]


def item_label(item: dict[str, Any]) -> str:
    bits = [item["rarity"].lower()] if item["rarity"] else []
    if item.get("ilvl"):
        bits.append("ilvl %s" % item["ilvl"])
    return "%s (%s)" % (short_name(item), ", ".join(bits)) if bits else short_name(item)


def build_report(data: dict[str, Any], penalty: float = -60.0) -> str:
    b = data.get("base", {})
    items = collect_items(data)
    by_slot = {it["slot"]: it for it in items}
    L: list[str] = []
    L.append("")
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    ms = data.get("mainSkill") or {}
    L.append("Generated %s | PoB main skill: %s | %d items rated" % (
        now, ms.get("name", "?"), len(items)))
    L.append("")
    L += snapshot_lines(data, items, penalty)
    L.append("")

    L.append("## Item ratings and modifiers to look for")
    L.append("")
    flagged = []
    for it in items:
        flags = weakness_flags(it)
        score = sum(w for _, w in flags)
        shown = [(t, w) for t, w in flags if w > 0]
        if shown:
            flagged.append((score, it, shown))
    flagged.sort(key=lambda x: (-x[0], ORDER.index(x[1]["slot"]) if x[1]["slot"] in ORDER else 99))
    rated = list(items)
    rated.sort(key=lambda it: ORDER.index(it["slot"]) if it["slot"] in ORDER else 99)
    for it in rated:
        flags = weakness_flags(it)
        why = "; ".join(t for t, _w in flags) if flags else "meets the guide checks for its slot"
        L.append("- **%s - %s: %s** - %s" % (it["slot"], short_name(it), item_rating(it, b), why))
        L.append("  - Look for: %s" % suggest_mods(it, b, penalty))
    L.append("")

    L.append("## Upgrade review order (heuristic from the flags above)")
    L.append("")
    n = 0
    offense_skipped = []
    base_dps = b.get("CombinedDPS") or 0
    for score, it, shown in flagged:
        if it["kind"] in ("weapon", "swap", "belt"):
            continue
        dd = it["deltas"].get("CombinedDPS", 0)
        dps_pct = (dd / base_dps * 100.0) if base_dps else 0.0
        if dps_pct < -3.0:
            offense_skipped.append((it, dps_pct))
            continue
        n += 1
        L.append("%d. **%s** (%s) [%s]: %s" % (n, it["slot"], short_name(it), item_rating(it, b), "; ".join(t for t, _ in shown)))
    if n == 0:
        L.append("No upgrade candidates flagged.")
    for it, pct in offense_skipped:
        L.append("")
        L.append("- Offense piece %s (%s): removing it lowers PoB DPS by %.1f%%, so it is not ranked as an upgrade target; replace it only with similar offense plus life/res." % (it["slot"], short_name(it), -pct))
    L.append("")
    L.append("## Removing each item - what PoB says changes")
    L.append("")
    ordered = list(items)
    ordered.sort(key=lambda x: ORDER.index(x["slot"]) if x["slot"] in ORDER else 99)
    for it in ordered:
        L.append("- **%s - %s** -> %s" % (it["slot"], item_label(it), impact_text(it, b)))
    L.append("")
    L.append("## Guide checklist and item notes")
    L.append("")
    w = by_slot.get("Weapon 1")
    if w:
        m = w["mods"]
        extras = ", ".join("+%d%% extra %s" % (v, t.lower()) for v, t in m["extra"]) or "none"
        L.append("- **Weapon 1 (%s)**: +%d spell levels; %d%% more Spell Damage; extra damage: %s; cast speed: %d%%; mana regen: %d%%." % (
            short_name(w), m["spell_levels"], m["more_spell"], extras, m["cast_speed"], m["regen"]))
        if m["spell_levels"] > 0 and m["more_spell"] > 0 and m["extra"]:
            L.append("  - Meets the guide weapon priorities; keep it, upgrade only for higher rolls.")
        if m["cast_speed"] <= 0:
            L.append("  - Only gap from the guide weapon list: no Cast Speed (optional).")
        if "Robust Rune" in w["raw"] or "Desert Rune" in w["raw"]:
            L.append("  - Current runes: Robust Rune + Desert Rune. Guide tip: two Iron Runes for extra Spell Damage; test it in PoB before changing.")
    belt = by_slot.get("Belt")
    if belt:
        m = belt["mods"]
        L.append("- **Belt (%s)**: 2-charm-slot implicit: %s; +%d life; fire res %d, lightning res %d. Removing it drops Spirit from %s to 1." % (
            short_name(belt), "yes" if m["charm2"] else "NO", m["life"], m["res"]["Fire"], m["res"]["Lightning"], fnum(b.get("Spirit", 0))))
    if not [it for it in items if it["slot"].startswith("Charm")]:
        L.append("- **Charms**: none equipped. Keep every charm slot empty for Sacred Flow.")
    for sl in ("Flask 1", "Flask 2"):
        fl = by_slot.get(sl)
        if not fl:
            continue
        if fl["mods"]["rarity"] == "NORMAL":
            detail = "normal rarity, no affixes"
        elif "maximum Charges" in fl["raw"]:
            detail = "has increased maximum Charges"
        else:
            detail = "has affixes"
        L.append("- **%s (%s)**: %s. Guide wants increased recovery prefix + charges gained per second suffix; upgrade flasks as you go." % (
            sl, item_label(fl), detail))
    sw = by_slot.get("Weapon 2 Swap")
    if sw:
        L.append("- **Weapon set 2 swap (%s)**: no effect on active-set PoB stats; only matters if you weapon-swap to set 2." % short_name(sw))
    L.append("")
    L.append("")
    L.append("## Notes and things to verify in game")
    L.append("")
    L.append("- **Main skill:** PoB's selected main skill is %s. The DPS deltas show how that skill changes." % ms.get("name", "?"))
    L.append("- **Resists:** numbers above include the PoB2 config resistance penalty of %s%%. Gear totals before the penalty are in the snapshot. Confirm in game values on the character sheet." % signed(penalty))
    L.append("- **Spirit / charms:** if the in-game charm panel shows 3 empty slots (belt 2 + Act 2 side quest +1), Sacred Flow gives 120 Spirit instead of the 80 PoB models. If it shows only 2, finish the Act 2 side quest for the extra Charm Slot.")
    L.append("- **Freshness:** this uses the build imported into Path of Assistant. Refresh PoB2 after changing gear/gems/passives, then run the audit again.")
    L.append("- **Item comparison rules:** removal tests the active weapon set only; Weapon 2 Swap shows no change unless you weapon-swap. Quest-reward checkboxes and some in-game-only bonuses are not modelled by PoB.")
    L.append("")
    return "\n".join(L)


def analyze_audit(
    data: dict[str, Any],
    loaded_build: dict[str, Any] | None = None,
    install_dir: Path | None = None,
) -> dict[str, Any]:
    """Turn a PoB2 audit result into snapshot numbers, rated item cards and the Markdown report."""
    base = data.get("base") or {}
    penalty = _resistance_penalty(loaded_build)
    resolved_install = install_dir if install_dir is not None else find_pob2_install()
    items = collect_items(data)
    items.sort(key=lambda it: ORDER.index(it["slot"]) if it["slot"] in ORDER else 99)

    out_items: list[dict[str, Any]] = []
    for it in items:
        rating = item_rating(it, base)
        flags = weakness_flags(it)
        if it["kind"] == "swap":
            reason = "Weapon set 2 only - does not change the active set's stats."
        elif flags:
            reason = "; ".join(t for t, _w in flags)
        else:
            reason = "Meets the guide checks for this slot."
        det = parse_item_details(it.get("raw") or "")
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
            "rating": rating,
            "flags": [t for t, _w in flags],
            "reason": reason,
            "look_for": suggest_mods(it, base, penalty),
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
    return {
        "ok": True,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "res_penalty": penalty,
        "base": base,
        "main_skill": data.get("mainSkill") or {},
        "character": character,
        "items": out_items,
        "report": build_report(data, penalty),
    }


@lru_cache(maxsize=1)
def get_endgame_guide() -> dict[str, Any]:
    return json.loads(ENDGAME_GUIDE_PATH.read_text(encoding="utf-8"))
