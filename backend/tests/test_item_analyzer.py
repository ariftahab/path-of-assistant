from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

import app.main as main_mod
from app.item_analyzer import (
    analyze_audit,
    item_rating,
    match_affixes,
    parse_item_details,
    parse_mods,
    suggest_mods,
    weakness_flags,
)

BASE = {
    "CombinedDPS": 1000.0, "TotalDPS": 990.0, "TotalDotDPS": 10.0,
    "Life": 800, "LifeRegen": 0, "Mana": 400, "ManaRegen": 30, "ManaPerSecondCost": 20,
    "Spirit": 80, "SpiritUnreserved": 12, "Armour": 500, "PhysicalDamageReduction": 10,
    "Evasion": 50, "FireResist": 29, "ColdResist": 31, "LightningResist": 9, "EmptyCharms": 2,
}

STAFF_RAW = """Rarity: RARE
Glyph Cry
Chiming Staff
Item Level: 35
LevelReq: 25
Implicits: 1
50% increased Spell Damage
+2 to Level of all Spell Skills
54% more Spell Damage
Gain 37% of Damage as Extra Fire Damage
12% increased Cast Speed
77% increased Mana Regeneration Rate"""

BELT_RAW = """Rarity: RARE
Rapture Clasp
Linen Belt
Charm Slots: 2
Item Level: 39
LevelReq: 26
Implicits: 2
Has 2 Charm Slots
40% increased Mana Recovery from Flasks
+71 to maximum Life
+9% to Fire Resistance
+16% to Lightning Resistance"""

FLASK_RAW = """Rarity: MAGIC
Full-bodied Gargantuan Life Flask
Item Level: 44
LevelReq: 40
51% increased Amount Recovered
21% increased Charges gained"""

HELMET_RAW = """Rarity: RARE
Plain Helm
Iron Circlet
Item Level: 20
LevelReq: 10
Implicits: 0
+15 to maximum Life"""

BOOTS_RAW = """Rarity: RARE
Honour Spur
Stacked Sabatons
Item Level: 40
LevelReq: 33
Implicits: 0
20% increased Movement Speed
+30 to maximum Life
+20% to Fire Resistance
+10 to maximum Mana"""

SWAP_RAW = """Rarity: RARE
Agony Bastion
Painted Tower Shield
Item Level: 19
LevelReq: 6
Implicits: 0
+30 to maximum Life"""

AUDIT = {
    "base": BASE,
    "minion": {"EmptyCharms": 2},
    "mainSkill": {"name": "Bonestorm", "socketGroup": 3, "gems": []},
    "slots": [
        {
            "slotName": "Weapon 1", "selItemId": 1, "itemName": "Glyph Cry, Chiming Staff",
            "baseName": "Chiming Staff", "rarity": "RARE", "itemLevel": 35, "raw": STAFF_RAW,
            "remove": {"deltas": {"CombinedDPS": -500, "Mana": -20}},
        },
        {
            "slotName": "Helmet", "selItemId": 2, "itemName": "Plain Helm",
            "baseName": "Iron Circlet", "rarity": "RARE", "itemLevel": 20, "raw": HELMET_RAW,
            "remove": {"deltas": {"Armour": -50}},
        },
        {
            "slotName": "Boots", "selItemId": 3, "itemName": "Honour Spur",
            "baseName": "Stacked Sabatons", "rarity": "RARE", "itemLevel": 40, "raw": BOOTS_RAW,
            "remove": {"deltas": {"MovementSpeedMod": -0.2, "Life": -30}},
        },
        {
            "slotName": "Belt", "selItemId": 4, "itemName": "Rapture Clasp",
            "baseName": "Linen Belt", "rarity": "RARE", "itemLevel": 39, "raw": BELT_RAW,
            "remove": {"deltas": {"Life": -71, "Spirit": -79, "FireResist": -9, "LightningResist": -16}},
        },
        {
            "slotName": "Flask 1", "selItemId": 5, "itemName": "Full-bodied Gargantuan Life Flask",
            "baseName": "Gargantuan Life Flask", "rarity": "MAGIC", "itemLevel": 44, "raw": FLASK_RAW,
            "remove": {"deltas": []},
        },
        {
            "slotName": "Weapon 2 Swap", "selItemId": 6, "itemName": "Agony Bastion",
            "baseName": "Painted Tower Shield", "rarity": "RARE", "itemLevel": 19, "raw": SWAP_RAW,
            "remove": {"deltas": []},
        },
    ],
}

AFFIX_LINE = (
    '["TestLife1"] = { type = "Prefix", affix = "Hale", "+(10-19) to maximum Life", '
    'statOrder = { 1 }, level = 1, group = "IncreasedLife", '
    'weightKey = { "helmet", "default", }, weightVal = { 1, 1, }, },'
)


def test_rating_rules_and_weakness_flags():
    weapon = {"kind": "weapon", "name": "Glyph Cry", "base": "Chiming Staff", "slot": "Weapon 1",
              "rarity": "RARE", "ilvl": 35, "raw": STAFF_RAW, "mods": parse_mods(STAFF_RAW), "deltas": {"CombinedDPS": -500}}
    assert item_rating(weapon, BASE) == "Excellent"
    assert [t for t, w in weakness_flags(weapon) if w > 0] == []

    belt = {"kind": "belt", "name": "Rapture Clasp", "base": "Linen Belt", "slot": "Belt",
            "rarity": "RARE", "ilvl": 39, "raw": BELT_RAW, "mods": parse_mods(BELT_RAW), "deltas": {}}
    assert item_rating(belt, BASE) == "Excellent"
    # No 2-Charm implicit is a major belt gap
    weak_belt = {**belt, "raw": BELT_RAW.replace("Has 2 Charm Slots", "10% increased Flask Charges"), "mods": parse_mods(BELT_RAW.replace("Has 2 Charm Slots", ""))}
    assert item_rating(weak_belt, BASE) == "Weak"

    flask = {"kind": "flask", "name": "Life Flask", "base": "Gargantuan Life Flask", "slot": "Flask 1",
             "rarity": "MAGIC", "ilvl": 44, "raw": FLASK_RAW, "mods": parse_mods(FLASK_RAW), "deltas": {}}
    assert item_rating(flask, BASE) == "Excellent"
    normal_flask = {**flask, "rarity": "NORMAL", "raw": "Rarity: NORMAL\nLife Flask", "mods": parse_mods("Rarity: NORMAL")}
    assert item_rating(normal_flask, BASE) == "Weak"

    helmet = {"kind": "helmet", "name": "Plain Helm", "base": "Iron Circlet", "slot": "Helmet",
              "rarity": "RARE", "ilvl": 20, "raw": HELMET_RAW, "mods": parse_mods(HELMET_RAW), "deltas": {}}
    assert item_rating(helmet, BASE) == "Weak"
    assert any("low +maximum Life" in t for t, _ in weakness_flags(helmet))

    swap = {"kind": "swap", "name": "Agony Bastion", "base": "Painted Tower Shield", "slot": "Weapon 2 Swap",
            "rarity": "RARE", "ilvl": 19, "raw": SWAP_RAW, "mods": parse_mods(SWAP_RAW), "deltas": {}}
    assert item_rating(swap, BASE) == "Not active"


def test_suggest_mods_uses_resistance_penalty_and_slot_kind():
    helmet = {"kind": "helmet", "name": "Plain Helm", "base": "Iron Circlet", "slot": "Helmet",
              "rarity": "RARE", "ilvl": 20, "raw": HELMET_RAW, "mods": parse_mods(HELMET_RAW), "deltas": {}}
    # With penalty -60 the gear totals are 89/91/69, so Lightning and Fire are the lowest
    text = suggest_mods(helmet, BASE, -60.0)
    assert "Lightning and Fire" in text and "Fire +89, Cold +91, Lightning +69" in text
    # With penalty -30 the gear totals are 59/61/39, same lowest pair but different totals
    assert "Fire +59, Cold +61, Lightning +39" in suggest_mods(helmet, BASE, -30.0)
    boots = {"kind": "boots", "name": "Honour Spur", "base": "Stacked Sabatons", "slot": "Boots",
             "rarity": "RARE", "ilvl": 40, "raw": BOOTS_RAW, "mods": parse_mods(BOOTS_RAW), "deltas": {}}
    assert "20%+ increased Movement Speed" in suggest_mods(boots, BASE, -60.0)
    swap = {"kind": "swap", "name": "Agony Bastion", "base": "Painted Tower Shield", "slot": "Weapon 2 Swap",
            "rarity": "RARE", "ilvl": 19, "raw": SWAP_RAW, "mods": parse_mods(SWAP_RAW), "deltas": {}}
    assert suggest_mods(swap, BASE, -60.0).startswith("no need")


def test_parse_details_and_affix_match(tmp_path: Path):
    det = parse_item_details(BELT_RAW)
    assert det["item_level"] == "39" and det["level_req"] == "26"
    assert det["props"]["Charm Slots"] == "2"
    assert det["implicits"] == ["Has 2 Charm Slots", "40% increased Mana Recovery from Flasks"]
    assert "+71 to maximum Life" in det["explicits"]

    data_dir = tmp_path / "Data"
    data_dir.mkdir()
    (data_dir / "ModItem.lua").write_text(AFFIX_LINE, encoding="utf-8")
    helmet = {"slot": "Helmet", "kind": "helmet", "ilvl": 20, "base": "Iron Circlet", "name": "Plain Helm"}
    matched = match_affixes(helmet, ["+15 to maximum Life"], tmp_path)
    assert matched == [{"type": "Prefix", "affix": "Hale", "tier": 1, "level": 1, "lines": ["+15 to maximum Life"]}]
    # A line the mod database does not know is kept as an EXPLICIT entry
    unknown = match_affixes(helmet, ["Some special crafted mod"], tmp_path)
    assert unknown[0]["type"] == "MOD" and unknown[0]["lines"] == ["Some special crafted mod"]
    # Without an install the same lines are kept, not dropped
    assert match_affixes(helmet, ["+15 to maximum Life"], None)[0]["lines"] == ["+15 to maximum Life"]


def test_analyze_audit_builds_rated_cards_and_report(tmp_path: Path):
    data_dir = tmp_path / "Data"
    data_dir.mkdir()
    (data_dir / "ModItem.lua").write_text(AFFIX_LINE, encoding="utf-8")
    build = {
        "title": "Shaman Sigil of Power (Lv 50)",
        "class_name": "Druid", "ascendancy": "Shaman", "level": 50,
        "pob_config": {"resistance_penalty": -30},
    }
    result = analyze_audit(AUDIT, loaded_build=build, install_dir=tmp_path)
    assert result["ok"] is True
    assert result["res_penalty"] == -30.0
    assert result["main_skill"]["name"] == "Bonestorm"
    assert result["character"]["ascendancy"] == "Shaman"

    by_slot = {it["slot"]: it for it in result["items"]}
    assert [it["slot"] for it in result["items"]] == [
        "Weapon 1", "Weapon 2 Swap", "Helmet", "Boots", "Belt", "Flask 1",
    ]
    assert by_slot["Weapon 1"]["rating"] == "Excellent"
    assert by_slot["Weapon 1"]["reason"] == "Meets the guide checks for this slot."
    assert by_slot["Helmet"]["rating"] == "Weak"
    assert "low +maximum Life" in by_slot["Helmet"]["reason"]
    assert by_slot["Helmet"]["affixes"][0]["affix"] == "Hale"
    assert by_slot["Weapon 1"]["details"]["runes"] == []
    assert by_slot["Belt"]["look_for"].startswith("Has 2 Charm Slots")
    assert "DPS -50.0%" in by_slot["Weapon 1"]["impact"]
    assert "Move speed -20.0%" in by_slot["Boots"]["impact"]
    assert by_slot["Weapon 2 Swap"]["impact"] == "no effect on the active weapon set (WS2 only)"
    assert by_slot["Flask 1"]["impact"] == "flask effect not tracked by these stats"

    assert "## Snapshot (PoB numbers)" in result["report"]
    assert "resistance penalty -30%" in result["report"]
    assert "Glyph Cry" in result["report"]
    assert "Generated" in result["report"]


def test_audit_endpoint_rates_session_build_and_explains_missing_pob2(monkeypatch, tmp_path: Path):
    xml_file = tmp_path / "build.xml"
    xml_file.write_text(
        '<PathOfBuilding2><Build className="Druid" ascendClassName="Shaman" level="50"/></PathOfBuilding2>',
        encoding="utf-8",
    )
    build = {
        "url": "pob2-local://Audit", "title": "Shaman Sigil of Power (Lv 50)",
        "class_name": "Druid", "ascendancy": "Shaman", "level": 50,
        "pob_xml_path": str(xml_file), "pob_config": {"resistance_penalty": -30},
    }
    monkeypatch.setattr(
        main_mod, "_resolve_active_overlay_session",
        lambda _sid: {"id": "s1", "loaded_build": build},
    )
    seen: dict[str, str] = {}

    def fake_audit(xml_text: str):
        seen["xml"] = xml_text
        return AUDIT

    monkeypatch.setattr(main_mod.pob_engine, "audit_items", fake_audit)
    client = TestClient(main_mod.app)
    r = client.post("/api/item-analyzer/audit", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert seen["xml"] == xml_file.read_text(encoding="utf-8")
    assert body["res_penalty"] == -30
    assert len(body["items"]) == 6
    assert body["items"][0]["slot"] == "Weapon 1" and body["items"][0]["rating"] == "Excellent"
    assert body["report"] and "Bonestorm" in body["report"]

    # A Mobalytics guide has no PoB2 XML: the endpoint explains why instead of calling PoB2
    monkeypatch.setattr(
        main_mod, "_resolve_active_overlay_session",
        lambda _sid: {"id": "s2", "loaded_build": {"url": "https://mobalytics.gg/poe-2/builds/x", "variants": []}},
    )
    r = client.post("/api/item-analyzer/audit", json={})
    assert r.status_code == 400
    assert "not a PoB2 build" in r.json()["detail"]

    # Unknown session id is a 404
    r = client.post("/api/item-analyzer/audit", json={"session_id": "does-not-exist"})
    assert r.status_code == 404


def test_endgame_guide_endpoint():
    client = TestClient(main_mod.app)
    r = client.get("/api/item-analyzer/endgame")
    assert r.status_code == 200
    body = r.json()
    assert body["title"] == "Rage Totems Shaman - Endgame"
    assert body["guide_url"].startswith("https://www.poe-vault.com/")
    assert len(body["gear"]) >= 5 and body["endgame_checks"]
