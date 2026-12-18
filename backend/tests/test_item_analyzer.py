from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

import app.main as main_mod
from app.item_analyzer import (
    _evaluate_item,
    _evaluate_priority_text,
    analyze_audit,
    get_general_guide,
    match_affixes,
    parse_item_details,
    parse_mods,
)
from app.item_analyzer_target import parse_target_upload, select_stage, suggest_stage_id
from app.sessions import SessionStore

BASE = {
    "CombinedDPS": 1000.0, "TotalDPS": 990.0, "TotalDotDPS": 10.0,
    "Life": 800, "LifeRegen": 0, "Mana": 400, "ManaRegen": 40.3, "ManaPerSecondCost": 40,
    "Spirit": 80, "SpiritUnreserved": 12, "Armour": 500, "PhysicalDamageReduction": 10,
    "Evasion": 50, "FireResist": 29, "ColdResist": 31, "LightningResist": 9, "EmptyCharms": 2,
}

WAND_RAW = """Rarity: RARE
Rare Wand
Withered Wand
Item Level: 40
LevelReq: 30
Implicits: 0
12% increased Cast Speed
20% more Spell Damage
+2 to Level of all Chaos Spell Skills
+70 to maximum Life
+30% to Fire Resistance
+25% to Cold Resistance"""

BODY_RAW = """Rarity: UNIQUE
The Biting Gale
Full Plate
Item Level: 44
LevelReq: 33
Implicits: 0
87% increased Armour
+72 to maximum Life
+13% to all Elemental Resistances"""

BELT_RAW = """Rarity: RARE
Rapture Clasp
Linen Belt
Charm Slots: 2
Item Level: 39
LevelReq: 26
Implicits: 2
Has 2 Charm Slots
+71 to maximum Life
+9% to Fire Resistance
+16% to Lightning Resistance"""

WEAK_BELT_RAW = """Rarity: RARE
Loose Cord
Rawhide Belt
Item Level: 39
LevelReq: 26
Implicits: 1
5% increased Flask Charges gained
+71 to maximum Life
+9% to Fire Resistance"""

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

FLASK_RAW = """Rarity: MAGIC
Hearty Gargantuan Life Flask
Item Level: 44
LevelReq: 40
52% increased Recovery rate
33% increased Charges gained"""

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
    "mainSkill": {"name": "Essence Drain", "socketGroup": 3, "gems": []},
    "slots": [
        {
            "slotName": "Weapon 1", "selItemId": 1, "itemName": "Rare Wand, Withered Wand",
            "baseName": "Withered Wand", "rarity": "RARE", "itemLevel": 40, "raw": WAND_RAW,
            "remove": {"deltas": {"CombinedDPS": -500, "Mana": -20}},
        },
        {
            "slotName": "Body Armour", "selItemId": 2, "itemName": "The Biting Gale",
            "baseName": "Full Plate", "rarity": "UNIQUE", "itemLevel": 44, "raw": BODY_RAW,
            "remove": {"deltas": {"Armour": -586, "Life": -72}},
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
            "slotName": "Flask 1", "selItemId": 5, "itemName": "Hearty Gargantuan Life Flask",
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

TARGET = {
    "source": "builder_build", "filename": "Test.build", "name": "Test target",
    "author": "tester", "link": "https://example.com/build", "ascendancy": "Druid2",
    "ascendancy_name": "Shaman",
    "description_notes": ["Weapon Set 2 Weapon 2: any sceptre with Purity of Fire or Ice"],
    "stages": [{
        "id": "stage-1", "name": "Endgame", "file": "Test.build", "order": 0,
        "skills": [{"id": "x", "name": "Essence Drain", "supports": []}],
        "passives_count": 10, "description_notes": [],
        "slots": {
            "Weapon 1": {
                "slot": "Weapon 1", "slot_label": "Weapon 1", "source_inventory_id": "Weapon1",
                "base_hint": "Withered Wand", "unique_name": None, "level_interval": [1, 100],
                "notes": [],
                "priorities": [
                    {"rank": 1, "text": "9% increased Cast Speed", "optional": False},
                    {"rank": 2, "text": "13% more Spell Damage", "optional": False},
                    {"rank": 3, "text": "+1 to Level of all Chaos Spell Skills", "optional": False},
                ],
            },
            "Body Armour": {
                "slot": "Body Armour", "slot_label": "Body Armour", "source_inventory_id": "BodyArmour1",
                "base_hint": "Full Plate", "unique_name": None, "level_interval": [1, 100],
                "notes": ["Mandatory: Idol of Maxarius"],
                "priorities": [
                    {"rank": 1, "text": "Maximum Life", "optional": False},
                    {"rank": 2, "text": "Resistances", "optional": False},
                    {"rank": 3, "text": "Mana Regen (optional)", "optional": True},
                ],
            },
            "Belt": {
                "slot": "Belt", "slot_label": "Belt", "source_inventory_id": "Belt1",
                "base_hint": "Heavy Belt", "unique_name": None, "level_interval": None,
                "notes": [],
                "priorities": [
                    {"rank": 1, "text": "Maximum Life", "optional": False},
                    {"rank": 2, "text": "Has 2 Charm Slots", "optional": False},
                    {"rank": 3, "text": "Resistances", "optional": False},
                ],
            },
            "Boots": {
                "slot": "Boots", "slot_label": "Boots", "source_inventory_id": "Boots1",
                "base_hint": "Generic Armour Base Boots", "unique_name": None, "level_interval": None,
                "notes": [],
                "priorities": [
                    {"rank": 1, "text": "Movement Speed", "optional": False},
                    {"rank": 2, "text": "Maximum Life", "optional": False},
                ],
            },
            "Flask 1": {
                "slot": "Flask 1", "slot_label": "Flask 1", "source_inventory_id": "Flask1",
                "base_hint": "Ultimate Life Flask", "unique_name": None, "level_interval": None,
                "notes": [],
                "priorities": [
                    {"rank": 1, "text": "increased Recovery rate", "optional": False},
                    {"rank": 2, "text": "increased Charges gained", "optional": False},
                ],
            },
        },
    }],
    "selected_stage_id": "stage-1",
}

LOADED = {
    "title": "Test Shaman (Lv 50)", "class_name": "Druid", "ascendancy": "Shaman", "level": 50,
    "pob_config": {"resistance_penalty": -30},
    "variants": [{
        "passives": {"notables": [{"name": "Sacred Flow"}], "keystones": []},
        "skills": [{"name": "Essence Drain", "supports": []}],
        "items": [],
    }],
}


def _raw_zip(files: dict[str, dict]) -> bytes:
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, json.dumps(data))
    return bio.getvalue()


def test_parse_mobalytics_zip_stages_and_suggest():
    stage1 = {
        "name": "ACT 1 - ED Contagion Lich", "author": "DEADRABB1T",
        "link": "https://mobalytics.gg/poe-2/builds/chaos-dot-lich", "ascendancy": "Witch3",
        "inventory_slots": [
            {"inventory_id": "Weapon1", "level_interval": [1, 100],
             "additional_text": "Withered Wand\n1. 9% increased Cast Speed\n2. 13% more Spell Damage\n3. +1 to Level of all Chaos Spell Skills"},
            {"inventory_id": "Helm1", "level_interval": [16, 100],
             "additional_text": "Beaded Circlet\n1. +60 to maximum Life\n2. +16% to Fire Resistance"},
            {"inventory_id": "Flask1", "level_interval": [10, 100], "additional_text": "Greater Life Flask"},
            {"inventory_id": "Flask1", "level_interval": [10, 100], "additional_text": "Greater Mana Flask"},
        ],
        "skills": [{"id": "Metadata/Items/Gems/SkillGemEssenceDrain", "level_interval": [6, 100],
                    "support_skills": [{"id": "Metadata/Items/Gem/SupportGemSwiftAfflictionTwo"}]}],
        "passives": [{"id": "a"}, {"id": "b"}],
    }
    stage2 = json.loads(json.dumps(stage1))
    stage2["name"] = "ACT 2 - ED Contagion Lich"
    raw = _raw_zip({"ACT 2 - ED Contagion Lich.build": stage2, "ACT 1 - ED Contagion Lich.build": stage1})

    target = parse_target_upload("ED Contagion Lich.zip", raw)
    assert target["source"] == "mobalytics_zip"
    assert target["name"] == "ED Contagion Lich"  # zip filename becomes the umbrella target name
    assert target["ascendancy"] == "Witch3" and target["ascendancy_name"] == "Lich"
    assert [s["name"] for s in target["stages"]] == ["ACT 1 - ED Contagion Lich", "ACT 2 - ED Contagion Lich"]
    s1 = target["stages"][0]
    assert s1["slots"]["Weapon 1"]["base_hint"] == "Withered Wand"
    assert [p["text"] for p in s1["slots"]["Weapon 1"]["priorities"]] == [
        "9% increased Cast Speed", "13% more Spell Damage", "+1 to Level of all Chaos Spell Skills",
    ]
    assert s1["slots"]["Weapon 1"]["notes"] == []
    assert s1["slots"]["Weapon 1"]["level_interval"] == [1, 100]
    # Duplicate Flask1 entries map to Flask 1 and Flask 2
    assert s1["slots"]["Flask 1"]["base_hint"] == "Greater Life Flask"
    assert s1["slots"]["Flask 2"]["base_hint"] == "Greater Mana Flask"
    assert s1["skills"][0]["name"] == "Essence Drain"
    assert s1["skills"][0]["supports"][0]["name"] == "Swift Affliction Two"
    assert s1["passives_count"] == 2
    assert target["stages"][0]["id"] == "ACT 1 - ED Contagion Lich.build"
    assert suggest_stage_id(target, 40) == "ACT 2 - ED Contagion Lich.build"
    selected = select_stage(target, "ACT 1 - ED Contagion Lich.build")
    assert selected["selected_stage_id"] == "ACT 1 - ED Contagion Lich.build"


def test_parse_builder_build_markup_unique_notes_and_description():
    data = {
        "name": "Shaman - Endgame Setup", "ascendancy": "Druid2",
        "link": "https://www.poe-vault.com/poe2/tools/build-planner?hash=abc",
        "description": (
            "Other gear:\nWeapon Set 2 Weapon 2: ANY SCEPTRE that has Purity of Fire, Purity of Ice or Purity of Lightning. (Shrine Sceptre)\n"
            "  37% increased Spirit\n  Note: STAT PRIORITY:\n1. Spirit (as much as possible!)\n2. Maximum Mana or Mana Regen (optional)\n"
            "___\nSocket \"Rune of Liberation\" inside (grants +1 extra Charm slot)"
        ),
        "inventory_slots": [
            {"inventory_id": "Helm1", "additional_text": (
                "<m>{<b>{Generic Armour Base Helmet, Masked Greathelm}\n100% increased Armour\n+139 to maximum Life\n"
                "<i>{STAT PRIORITY:\n1. Maximum Life\n2. Increased Armour / Flat Armour\n3. Resistances\n"
                "4. Strength, Mana Regen (optional)\n\nIt is mandatory to have \"Idol of Eeshta\" socketed.}}"
            )},
            {"inventory_id": "Weapon2", "unique_name": "The Hammer of Faith", "additional_text": (
                "<m>{<i>{If you're using the \"Rigwald's Ferocity\" Support Gem, the weapon MUST remain in Weapon Set II!}}"
            )},
            {"inventory_id": "Flask1", "additional_text": (
                "<m>{<b>{Hearty Ultimate Life Flask of the Continuous, Ultimate Life Flask}\n"
                "52% increased Recovery rate\n33% increased Charges gained}"
            )},
            {"inventory_id": "Flask1", "unique_name": "Lavianga's Spirits"},
        ],
        "skills": [{"id": "Metadata/Items/Gems/SkillGemAncestralWarriorTotem",
                    "support_skills": ["Metadata/Items/Gems/SkillGemSunder"]}],
        "passives": [{"id": "one"}],
    }
    target = parse_target_upload("Shaman - Endgame Setup.build", json.dumps(data).encode())
    assert target["source"] == "builder_build"
    assert target["ascendancy_name"] == "Shaman"
    stage = target["stages"][0]
    offhand2 = stage["slots"]["Offhand 2"]
    assert offhand2["weapon_set"] == 2 and offhand2["weapon_hand"] == "off"
    assert offhand2["base_hint"] == "Shrine Sceptre"
    assert [p["text"] for p in offhand2["priorities"]] == [
        "Spirit (as much as possible!)", "Maximum Mana or Mana Regen (optional)",
    ]
    assert [p["optional"] for p in offhand2["priorities"]] == [False, True]
    assert any("ANY SCEPTRE" in n and "Purity of Fire" in n for n in offhand2["notes"])
    assert any("Rune of Liberation" in n for n in offhand2["notes"])
    assert offhand2["slot_label"].startswith("Set 2")
    helm = stage["slots"]["Helmet"]
    assert helm["base_hint"] == "Generic Armour Base Helmet, Masked Greathelm"
    assert [p["text"] for p in helm["priorities"]] == [
        "Maximum Life", "Increased Armour / Flat Armour", "Resistances", "Strength, Mana Regen (optional)",
    ]
    assert [p["optional"] for p in helm["priorities"]] == [False, False, False, True]
    assert any("Idol of Eeshta" in n for n in helm["notes"])
    assert len(helm["notes"]) == 1  # markup/no duplicate
    weapon2 = stage["slots"]["Weapon 2"]
    assert weapon2["unique_name"] == "The Hammer of Faith"
    assert weapon2["weapon_set"] == 2 and weapon2["weapon_hand"] == "main"
    assert any("Weapon Set II" in n for n in weapon2["notes"])
    flask1 = stage["slots"]["Flask 1"]
    assert [p["text"] for p in flask1["priorities"]] == [
        "52% increased Recovery rate", "33% increased Charges gained",
    ]
    assert stage["slots"]["Flask 2"]["unique_name"] == "Lavianga's Spirits"


STAFF_RAW = """Rarity: RARE
Glyph Cry
Chiming Staff
Item Level: 35
LevelReq: 25
Implicits: 1
50% increased Spell Damage
+2 to Level of all Physical Spell Skills
54% more Spell Damage
Gain 37% of Damage as Extra Fire Damage
77% increased Mana Regeneration Rate"""

MACE_RAW = """Rarity: RARE
Rare Mace
Aberrant Sledge
Item Level: 60
LevelReq: 45
Implicits: 0
+50 to Strength
80% increased Physical Damage
Adds 20 to 30 Physical Damage
+2 to Level of all Melee Skills"""


def _shaman_weapon_target():
    data = {
        "name": "Shaman - Endgame Setup", "ascendancy": "Druid2",
        "description": (
            "Other gear:\nWeapon Set 2 Weapon 2: ANY SCEPTRE that has Purity of Fire, Purity of Ice or Purity of Lightning. (Shrine Sceptre)\n"
            "  37% increased Spirit\n  Note: STAT PRIORITY:\n1. Spirit (as much as possible!)\n2. Maximum Mana or Mana Regen (optional)\n"
            "___\nSocket \"Rune of Liberation\" inside (grants +1 extra Charm slot)"
        ),
        "inventory_slots": [{
            "inventory_id": "Weapon2", "unique_name": "The Hammer of Faith",
            "additional_text": (
                "<m>{<i>{If you're using the \"Rigwald's Ferocity\" Support Gem, your weapon MUST remain in Weapon Set II! "
                "If you cannot afford the unique one, look for a rare two-handed mace with a lot of physical damage and some Skill Gem levels.}}"
            ),
        }],
        "skills": [],
    }
    target = parse_target_upload("Shaman - Endgame Setup.build", json.dumps(data).encode())
    return select_stage(target, target["stages"][0]["id"])


def test_weapon_set2_target_blocks_staff_and_wrong_offhand():
    from app.item_analyzer import _build_context

    target = _shaman_weapon_target()
    stage = target["stages"][0]
    ctx = _build_context(LOADED, target, BASE, -30.0)
    staff_det = parse_item_details(STAFF_RAW)
    staff = _make_item(STAFF_RAW, slot="Weapon 1", kind="weapon", name="Glyph Cry", base="Chiming Staff")
    evaluation = _evaluate_item(staff, staff_det, BASE, ctx, stage, target)
    assert evaluation["rating"] == "Weak"
    assert "Wrong weapon type for target" in evaluation["reason"]
    assert "Chiming Staff" in evaluation["reason"] and "staff" in evaluation["reason"]
    assert "The Hammer of Faith" in evaluation["reason"] and "two-handed mace" in evaluation["reason"]
    target_block = next(b for b in evaluation["look_for_blocks"] if b["source"] == "target")
    assert any(i.get("kind") == "class" and i["status"] == "missing" for i in target_block["items"])
    assert any("rare fallback allowed" in i["text"] for i in target_block["items"])
    assert any(i.get("kind") == "note" and "Weapon Set II" in i["text"] for i in target_block["items"])

    shield_det = parse_item_details(SWAP_RAW)
    shield = _make_item(SWAP_RAW, slot="Weapon 2 Swap", kind="swap", name="Agony Bastion", base="Painted Tower Shield")
    shield_eval = _evaluate_item(shield, shield_det, BASE, ctx, stage, target)
    assert shield_eval["rating"] in ("Weak", "Very weak")
    assert "Weapon set 2 item" in shield_eval["reason"]
    assert "Wrong weapon type for target" in shield_eval["reason"]
    assert "Painted Tower Shield" in shield_eval["reason"] and "Shrine Sceptre" in shield_eval["reason"]
    assert "Spirit (as much as possible!)" in shield_eval["reason"]
    shield_target = next(b for b in shield_eval["look_for_blocks"] if b["source"] == "target")
    assert any("Rune of Liberation" in i["text"] for i in shield_target["items"])
    assert any(i.get("optional") and i["text"] == "Maximum Mana or Mana Regen (optional)" for i in shield_target["items"])


def test_weapon_set2_allows_rare_two_handed_mace_fallback():
    from app.item_analyzer import _build_context

    target = _shaman_weapon_target()
    stage = target["stages"][0]
    ctx = _build_context(LOADED, target, BASE, -30.0)
    det = parse_item_details(MACE_RAW)
    mace = _make_item(MACE_RAW, slot="Weapon 1 Swap", kind="swap", name="Rare Mace", base="Aberrant Sledge")
    evaluation = _evaluate_item(mace, det, BASE, ctx, stage, target)
    assert evaluation["rating"] == "Good"
    assert "Wrong weapon type" not in evaluation["reason"]
    assert "missing target unique" not in evaluation["reason"]
    assert "Matches target weapon type" in evaluation["reason"]


def test_unique_target_without_rare_fallback_is_required():
    from app.item_analyzer import _build_context

    target = json.loads(json.dumps(TARGET))
    target["stages"][0]["slots"]["Flask 2"] = {
        "slot": "Flask 2", "slot_label": "Flask 2", "source_inventory_id": "Flask1",
        "base_hint": "", "unique_name": "Lavianga's Spirits", "priorities": [], "notes": [],
        "level_interval": None, "weapon_set": None, "weapon_hand": None,
    }
    det = parse_item_details(FLASK_RAW.replace("Life Flask", "Mana Flask"))
    flask = _make_item(FLASK_RAW.replace("Life Flask", "Mana Flask"), slot="Flask 2", kind="flask",
                       name="Hearty Gargantuan Mana Flask", base="Gargantuan Mana Flask")
    ctx = _build_context(LOADED, target, BASE, -30.0)
    evaluation = _evaluate_item(flask, det, BASE, ctx, target["stages"][0], target)
    assert evaluation["rating"] == "Weak"
    assert "missing target unique: Lavianga's Spirits" in evaluation["reason"]
    target_block = next(b for b in evaluation["look_for_blocks"] if b["source"] == "target")
    assert any(i.get("kind") == "unique" and i["status"] == "missing" for i in target_block["items"])


def test_analyze_audit_reports_missing_set2_main_hand(tmp_path: Path):
    target = _shaman_weapon_target()
    audit = json.loads(json.dumps(AUDIT))
    audit["slots"] = [
        {
            "slotName": "Weapon 1", "selItemId": 1, "itemName": "Glyph Cry, Chiming Staff",
            "baseName": "Chiming Staff", "rarity": "RARE", "itemLevel": 35, "raw": STAFF_RAW,
            "remove": {"deltas": {"CombinedDPS": -500}},
        },
        {
            "slotName": "Weapon 2 Swap", "selItemId": 2, "itemName": "Agony Bastion",
            "baseName": "Painted Tower Shield", "rarity": "RARE", "itemLevel": 19, "raw": SWAP_RAW,
            "remove": {"deltas": []},
        },
    ]
    result = analyze_audit(audit, loaded_build=LOADED, install_dir=tmp_path, target=target)
    by_slot = {it["slot"]: it for it in result["items"]}
    assert by_slot["Weapon 1"]["rating"] == "Weak"
    assert "Wrong weapon type for target" in by_slot["Weapon 1"]["reason"]
    assert by_slot["Weapon 2 Swap"]["rating"] in ("Weak", "Very weak")
    assert "Shrine Sceptre" in by_slot["Weapon 2 Swap"]["reason"]
    missing = result["missing_target_slots"]
    assert [m["slot_key"] for m in missing] == ["Weapon 2"]
    assert missing[0]["unique_name"] == "The Hammer of Faith"
    assert missing[0]["slot_label"].startswith("Set 2")
    assert "Target weapon slots not equipped" in result["report"]


def test_parse_upload_rejects_bad_input():
    import pytest

    for filename, content in (
        ("notes.txt", b"not json"),
        ("bad.json", b'{"hello": "world"}'),
        ("empty.zip", b"PK\x03\x04junk"),
    ):
        with pytest.raises(ValueError):
            parse_target_upload(filename, content)


def _make_item(raw: str, slot: str = "Weapon 1", kind: str = "weapon", name: str = "Test Item", base: str = "Withered Wand") -> dict:
    return {
        "slot": slot, "kind": kind, "name": name, "base": base, "rarity": "RARE",
        "ilvl": 40, "raw": raw, "mods": parse_mods(raw), "deltas": {},
    }


def test_priority_matching_met_partial_missing_optional():
    det = parse_item_details(WAND_RAW)
    item = _make_item(WAND_RAW, name="Rare Wand")
    assert _evaluate_priority_text("9% increased Cast Speed", item, det) == "met"
    assert _evaluate_priority_text("15% increased Cast Speed", item, det) == "partial"
    assert _evaluate_priority_text("13% more Spell Damage", item, det) == "met"
    assert _evaluate_priority_text("+1 to Level of all Chaos Spell Skills", item, det) == "met"
    assert _evaluate_priority_text("+2 to Level of all Chaos Spell Skills", item, det) == "met"
    assert _evaluate_priority_text("+3 to Level of all Chaos Spell Skills", item, det) == "partial"
    assert _evaluate_priority_text("+35% to Fire Resistance", item, det) == "partial"
    assert _evaluate_priority_text("+30% to Fire Resistance", item, det) == "met"
    assert _evaluate_priority_text("+10% to Chaos Resistance", item, det) == "missing"
    assert _evaluate_priority_text("Maximum Mana, Mana Regen or Spirit", item, det) == "missing"

    body_det = parse_item_details(BODY_RAW)
    body = _make_item(BODY_RAW, slot="Body Armour", kind="body", name="The Biting Gale", base="Full Plate")
    assert _evaluate_priority_text("Maximum Life", body, body_det) == "met"
    assert _evaluate_priority_text("Resistances", body, body_det) == "met"
    assert _evaluate_priority_text("Increased Armour / Flat Armour", body, body_det) == "met"
    assert _evaluate_priority_text("Spirit", body, body_det) == "missing"

    boots_det = parse_item_details(BOOTS_RAW)
    boots = _make_item(BOOTS_RAW, slot="Boots", kind="boots", name="Honour Spur", base="Stacked Sabatons")
    assert _evaluate_priority_text("Movement Speed", boots, boots_det) == "met"
    assert _evaluate_priority_text("10% increased Movement Speed", boots, boots_det) == "met"
    assert _evaluate_priority_text("25% increased Movement Speed", boots, boots_det) == "partial"

    flask_det = parse_item_details(FLASK_RAW)
    flask = _make_item(FLASK_RAW, slot="Flask 1", kind="flask", name="Hearty Gargantuan Life Flask", base="Gargantuan Life Flask")
    assert _evaluate_priority_text("increased Recovery rate", flask, flask_det) == "met"
    assert _evaluate_priority_text("33% increased Charges gained", flask, flask_det) == "met"


def test_body_item_excellent_without_contradictory_optional_mana_gap():
    body_det = parse_item_details(BODY_RAW)
    item = _make_item(BODY_RAW, slot="Body Armour", kind="body", name="The Biting Gale", base="Full Plate")
    loaded = json.loads(json.dumps(LOADED))
    loaded["variants"][0]["passives"]["notables"] = []  # no Sacred Flow for this case
    from app.item_analyzer import _build_context
    ctx = _build_context(loaded, TARGET, BASE, -30.0)
    evaluation = _evaluate_item(item, body_det, BASE, ctx, TARGET["stages"][0], TARGET)
    assert evaluation["rating"] == "Excellent"
    assert "Mana" not in evaluation["reason"]
    assert "Meets core target priorities" in evaluation["reason"]
    target_block = next(b for b in evaluation["look_for_blocks"] if b["source"] == "target")
    optional = next(i for i in target_block["items"] if i.get("optional"))
    assert optional["status"] == "missing" and optional["text"] == "Mana Regen (optional)"
    build_block = next(b for b in evaluation["look_for_blocks"] if b["source"] == "build")
    assert any("Mana sustain is tight" in i["text"] for i in build_block["items"])
    general_block = next(b for b in evaluation["look_for_blocks"] if b["source"] == "general")
    assert general_block["items"][0]["url"].startswith("https://")
    assert general_block["items"][0]["source_title"]


def test_missing_core_target_priority_lowers_rating_and_matches_reason():
    body_det = parse_item_details(BODY_RAW)
    item = _make_item(BODY_RAW, slot="Body Armour", kind="body", name="The Biting Gale", base="Full Plate")
    target = json.loads(json.dumps(TARGET))
    prio = target["stages"][0]["slots"]["Body Armour"]["priorities"]
    prio.insert(1, {"rank": 2, "text": "Spirit", "optional": False})
    prio[3]["rank"] = 4
    from app.item_analyzer import _build_context
    ctx = _build_context(LOADED, target, BASE, -30.0)
    evaluation = _evaluate_item(item, body_det, BASE, ctx, target["stages"][0], target)
    assert evaluation["rating"] in ("OK", "Weak")
    assert "Missing core target: Spirit" in evaluation["reason"]


def test_sacred_flow_belt_hard_constraint_and_swap_not_active():
    weak_det = parse_item_details(WEAK_BELT_RAW)
    weak_belt = _make_item(WEAK_BELT_RAW, slot="Belt", kind="belt", name="Loose Cord", base="Rawhide Belt")
    from app.item_analyzer import _build_context
    ctx = _build_context(LOADED, TARGET, BASE, -30.0)
    evaluation = _evaluate_item(weak_belt, weak_det, BASE, ctx, TARGET["stages"][0], TARGET)
    assert evaluation["rating"] == "Weak"
    assert "missing 2-Charm-Slot implicit" in evaluation["reason"]

    swap_det = parse_item_details(SWAP_RAW)
    swap = _make_item(SWAP_RAW, slot="Weapon 2 Swap", kind="swap", name="Agony Bastion", base="Painted Tower Shield")
    ctx = _build_context(LOADED, None, BASE, -30.0)
    evaluation = _evaluate_item(swap, swap_det, BASE, ctx, None, None)
    assert evaluation["rating"] == "Not active"
    assert evaluation["reason"].startswith("Weapon set 2 only")


def test_analyze_audit_returns_target_blocks_and_details(tmp_path: Path):
    data_dir = tmp_path / "Data"
    data_dir.mkdir()
    (data_dir / "ModItem.lua").write_text(
        '["TestLife1"] = { type = "Prefix", affix = "Hale", "+(10-19) to maximum Life", '
        'statOrder = { 1 }, level = 1, group = "IncreasedLife", '
        'weightKey = { "helmet", "default", }, weightVal = { 1, 1, }, },',
        encoding="utf-8",
    )
    result = analyze_audit(AUDIT, loaded_build=LOADED, install_dir=tmp_path, target=TARGET)
    assert result["ok"] is True
    assert result["res_penalty"] == -30.0
    assert result["target"]["name"] == "Test target"
    assert result["target"]["stage_name"] == "Endgame"
    assert result["main_skill"]["name"] == "Essence Drain"
    assert result["character"]["ascendancy"] == "Shaman"
    by_slot = {it["slot"]: it for it in result["items"]}
    assert by_slot["Weapon 1"]["rating"] == "Excellent"
    assert by_slot["Weapon 1"]["reason"].startswith("Meets core target priorities")
    assert by_slot["Weapon 1"]["look_for_blocks"][0]["source"] == "target"
    assert by_slot["Weapon 1"]["details"]["item_level"] == "40"
    assert by_slot["Body Armour"]["rating"] == "Excellent"
    assert "Mana" not in by_slot["Body Armour"]["reason"]
    assert by_slot["Belt"]["rating"] == "Excellent"
    assert by_slot["Weapon 2 Swap"]["rating"] == "Not active"
    assert by_slot["Flask 1"]["rating"] == "Excellent"
    assert any(b["source"] == "build" for b in by_slot["Boots"]["look_for_blocks"])
    assert "## Snapshot (PoB numbers)" in result["report"]
    assert "Target: Test target — Endgame" in result["report"]
    assert "Item ratings and modifiers to look for" in result["report"]


def test_general_guide_has_cited_sources():
    kb = get_general_guide()
    assert "conquestcapped" in kb["sources"]
    assert kb["sources"]["conquestcapped"]["url"].startswith("https://conquestcapped.com/")
    assert "mobalytics" in kb["sources"] and "genshinlab" in kb["sources"]
    assert "fextralife" in kb["sources"] and "poe2wiki" in kb["sources"]
    assert kb["slot_tips"]["boots"] and kb["archetype_tips"]["spell"]["weapon"]


def test_target_and_audit_endpoints(monkeypatch, tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.db")
    monkeypatch.setattr(main_mod, "session_store", store)
    xml_file = tmp_path / "build.xml"
    xml_file.write_text(
        '<PathOfBuilding2><Build className="Druid" ascendClassName="Shaman" level="50"/></PathOfBuilding2>',
        encoding="utf-8",
    )
    build = {
        "url": "pob2-local://Audit", "title": "Test Shaman (Lv 50)",
        "class_name": "Druid", "ascendancy": "Shaman", "level": 50,
        "pob_xml_path": str(xml_file), "pob_config": {"resistance_penalty": -30},
        "variants": [{"items": [], "skills": [], "passives": {}}],
    }
    session = store.create_session(title="Target test", loaded_build=build)
    sid = session["id"]
    client = TestClient(main_mod.app)

    builder = {
        "name": "Shaman - Endgame Setup", "ascendancy": "Druid2",
        "inventory_slots": [{
            "inventory_id": "BodyArmour1",
            "additional_text": "<m>{<b>{Full Plate}\n<i>{STAT PRIORITY:\n1. Maximum Life\n2. Resistances}}",
        }],
        "skills": [],
    }
    b64 = base64.b64encode(json.dumps(builder).encode()).decode()

    r = client.post("/api/item-analyzer/target/parse", json={"filename": "Shaman.build", "content_base64": b64, "session_id": sid})
    assert r.status_code == 200
    parsed = r.json()
    assert parsed["suggested_stage_id"] == "Shaman.build"
    assert parsed["target"]["stages"][0]["slots"]["Body Armour"]["priorities"][0]["text"] == "Maximum Life"

    # Audit refuses to run before a target is uploaded
    monkeypatch.setattr(main_mod.pob_engine, "audit_items", lambda xml: AUDIT)
    r = client.post("/api/item-analyzer/audit", json={"session_id": sid})
    assert r.status_code == 400 and "Upload a build target" in r.json()["detail"]

    r = client.post("/api/item-analyzer/target", json={
        "session_id": sid, "filename": "Shaman.build", "content_base64": b64, "stage_id": "Shaman.build",
    })
    assert r.status_code == 200
    assert r.json()["target"]["selected_stage_id"] == "Shaman.build"

    r = client.get(f"/api/item-analyzer/target?session_id={sid}")
    assert r.status_code == 200 and r.json()["target"]["name"] == "Shaman - Endgame Setup"

    r = client.post("/api/item-analyzer/audit", json={"session_id": sid})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["target"]["name"] == "Shaman - Endgame Setup"
    assert body["items"] and body["items"][0]["look_for_blocks"]

    r = client.delete(f"/api/item-analyzer/target?session_id={sid}")
    assert r.status_code == 200
    r = client.get(f"/api/item-analyzer/target?session_id={sid}")
    assert r.status_code == 200 and r.json()["target"] is None


def test_endgame_guide_endpoint():
    client = TestClient(main_mod.app)
    r = client.get("/api/item-analyzer/endgame")
    assert r.status_code == 200
    body = r.json()
    assert body["title"] == "Rage Totems Shaman - Endgame"
    assert body["guide_url"].startswith("https://www.poe-vault.com/")
    assert len(body["gear"]) >= 5 and body["endgame_checks"]
