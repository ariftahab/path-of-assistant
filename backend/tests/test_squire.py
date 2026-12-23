from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.agent import _build_fresh_prompt, _build_resumed_prompt, _compute_context_hash
from app.sessions import SessionStore
from app.squire import format_squire_context, has_squire_build, ordered_squire_items, parse_squire_item

MACE_TEXT = """Item Class: One Hand Maces
Rarity: Unique
Brutus' Lead Sprinkler
Ritual Sceptre
--------
Physical Damage: 25-45
Attacks per Second: 1.40
--------
Item Level: 68
--------
+45 to Strength
Adds 4 to 7 Fire Damage to Attacks per 10 Strength
"""

SHIELD_TEXT = """Item Class: Shields
Rarity: Rare
Grim Bastion
Tower Shield
--------
Armour: 320
--------
Item Level: 70
--------
+80 to maximum Life
+25% to Fire Resistance
"""

HELMET_TEXT = """Item Class: Helmets
Rarity: Unique
Leer Cast
Festival Mask
--------
Evasion Rating: 120
--------
Item Level: 55
--------
+30 to maximum Life
Allies in your Presence deal 50% increased Damage
"""

RING_TEXT = """Item Class: Rings
Rarity: Rare
Entropy Loop
Ruby Ring
--------
Item Level: 72
--------
+30% to Fire Resistance
"""

BOW_TEXT = """Item Class: Bows
Rarity: Rare
Storm Song
Dualstring Bow
--------
Physical Damage: 80-160
Attacks per Second: 1.50
--------
Item Level: 75
"""

TALISMAN_TEXT = """Item Class: Talismans
Rarity: Rare
Wild Claw
Primal Talisman
--------
Physical Damage: 50-90
Attacks per Second: 1.40
--------
Item Level: 70
"""


def test_parse_squire_item_auto_detect_and_override():
    slot, mace = parse_squire_item(MACE_TEXT)
    assert slot == "mainHand"
    assert mace["name"] == "Brutus' Lead Sprinkler"
    assert mace["is_unique"] is True
    assert mace["slot_label"] == "Main Hand"
    assert mace["dps"]["total_dps"] > 0

    off_slot, off_mace = parse_squire_item(MACE_TEXT, "offHand")
    assert off_slot == "offHand"
    assert off_mace["slot_label"] == "Off Hand"

    sh_slot, shield = parse_squire_item(SHIELD_TEXT)
    assert sh_slot == "offHand"
    assert shield["resistances"]["fire"] == 25

    h_slot, helm = parse_squire_item(HELMET_TEXT)
    assert h_slot == "helmet"
    assert helm["name"] == "Leer Cast"


def test_parse_squire_item_rejections():
    for bad in (RING_TEXT, BOW_TEXT, TALISMAN_TEXT, "not an item at all"):
        with pytest.raises(ValueError):
            parse_squire_item(bad)

    with pytest.raises(ValueError):
        parse_squire_item(HELMET_TEXT, "mainHand")

    with pytest.raises(ValueError):
        parse_squire_item(SHIELD_TEXT, "helmet")

    with pytest.raises(ValueError):
        parse_squire_item(MACE_TEXT, "belt")


def test_ordered_squire_items_and_context():
    _, helm = parse_squire_item(HELMET_TEXT)
    _, mace = parse_squire_item(MACE_TEXT)
    gear = {"helmet": helm, "mainHand": mace}
    items = ordered_squire_items(gear)
    assert [i["slot"] for i in items] == ["mainHand", "helmet"]

    assert format_squire_context({}, None) == ""
    assert has_squire_build({"ascendancy": "Knight"}) is True
    assert has_squire_build({"skills": [{"name": "Summon Squire"}]}) is True
    assert has_squire_build({"ascendancy": "Titan"}) is False

    knight_empty = format_squire_context({}, {"ascendancy": "Knight"})
    assert "## SQUIRE COMPANION INVENTORY" in knight_empty
    assert "No Squire items" in knight_empty

    with_gear = format_squire_context(gear, {"ascendancy": "Knight"})
    assert "Brutus' Lead Sprinkler" in with_gear
    assert "Leer Cast" in with_gear
    assert "Empty Squire slots: Off Hand, Body Armour, Gloves, Boots" in with_gear


def test_squire_prompt_and_hash_invalidation():
    base_hash = _compute_context_hash({}, {"ascendancy": "Titan"}, "wiki_only")
    assert base_hash == _compute_context_hash({}, {"ascendancy": "Titan"}, "wiki_only", squire_gear={})

    _, mace = parse_squire_item(MACE_TEXT)
    squire_hash = _compute_context_hash({}, {"ascendancy": "Titan"}, "wiki_only", squire_gear={"mainHand": mace})
    assert squire_hash != base_hash

    fresh = _build_fresh_prompt(
        [{"role": "user", "content": "How is my squire?"}],
        sources_mode="wiki_only",
        loaded_build={"ascendancy": "Knight"},
        squire_gear={"mainHand": mace},
    )
    assert "## SQUIRE COMPANION INVENTORY" in fresh
    assert "Brutus' Lead Sprinkler" in fresh

    resumed = _build_resumed_prompt(
        "Update check",
        sources_mode="wiki_only",
        context_changed=True,
        loaded_build={"ascendancy": "Knight"},
        squire_gear={"mainHand": mace},
    )
    assert "Brutus' Lead Sprinkler" in resumed


def test_session_store_squire_env_sharing_and_cleanup(tmp_path):
    store = SessionStore(tmp_path / "sessions.db")
    s1 = store.create_session(title="Chat 1", env_key="knight-1", env_title="Knight")
    s2 = store.create_session(title="Chat 2", env_key="knight-1", env_title="Knight")
    s_gen = store.create_session(title="General", env_key="general", env_title="General")

    _, mace = parse_squire_item(MACE_TEXT)
    store.set_squire_gear(s1, {"mainHand": mace})

    assert store.get_squire_gear(s2)["mainHand"]["name"] == "Brutus' Lead Sprinkler"
    assert store.get_squire_gear(s_gen) == {}

    store.delete_session(s1["id"])
    assert store.get_squire_gear(s2)["mainHand"]["name"] == "Brutus' Lead Sprinkler"
    store.delete_session(s2["id"])
    with store._connect() as conn:
        rows = conn.execute("SELECT * FROM squire_inventories").fetchall()
    assert rows == []


def test_squire_api_endpoints(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions.db")
    monkeypatch.setattr(main_mod, "session_store", store)
    session = store.create_session(title="Knight Build", env_key="knight-api", env_title="Knight")
    client = TestClient(main_mod.app)

    res = client.get("/api/squire", params={"session_id": session["id"]})
    assert res.status_code == 200
    assert res.json()["items"] == []
    assert "config" in res.json()
    assert "dps" in res.json()

    bad = client.post(
        "/api/squire/item",
        json={"session_id": session["id"], "raw_text": RING_TEXT},
    )
    assert bad.status_code == 400

    ok = client.post(
        "/api/squire/item",
        json={"session_id": session["id"], "raw_text": MACE_TEXT},
    )
    assert ok.status_code == 200
    assert ok.json()["slot"] == "mainHand"
    assert len(ok.json()["items"]) == 1

    removed = client.delete(
        "/api/squire/item",
        params={"session_id": session["id"], "slot": "mainHand"},
    )
    assert removed.status_code == 200
    assert removed.json()["items"] == []


POB2_SQUIRE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
  <Build ascendClassName="Knight" className="Duelist" level="95" mainSocketGroup="1">
    <PlayerStat stat="CombinedDPS" value="0"/>
    <MinionStat stat="CombinedDPS" value="0"/>
  </Build>
  <Items activeItemSet="1" weaponSet="1">
    <Item id="1">
      Rarity: UNIQUE
      The Hammer of Faith
      Giant Maul
      Implicits: 0
      340% increased Physical Damage
    </Item>
    <Item id="15">
      Rarity: UNIQUE
      Bushwhack
      Lizardscale Boots
      Evasion: 190
      Implicits: 0
      25% increased Movement Speed
    </Item>
    <Item id="16">
      Rarity: UNIQUE
      Irongrasp
      Knight Armour
      Armour: 454
      Implicits: 0
      +100 to Strength
    </Item>
    <Item id="17">
      Rarity: UNIQUE
      Crown of Eyes
      Vermeil Circlet
      Energy Shield: 143
      Implicits: 0
      +14 to all Attributes
    </Item>
    <Item id="18">
      Rarity: UNIQUE
      The Master's Reach
      Tethering Bands
      Armour: 383
      Implicits: 0
      +125 to maximum Life
    </Item>
    <ItemSet id="1" title="Default" weaponSet="1">
      <Slot itemId="1" name="Weapon 1"/>
    </ItemSet>
    <ItemSet id="2" title="Squire" weaponSet="1">
      <Slot itemId="17" name="Helmet"/>
      <Slot itemId="16" name="Body Armour"/>
      <Slot itemId="18" name="Gloves"/>
      <Slot itemId="15" name="Boots"/>
    </ItemSet>
  </Items>
  <Skills activeSkillSet="1">
    <SkillSet id="1">
      <Skill enabled="true" id="1">
        <Gem enabled="true" level="20" nameSpec="Summon Squire" skillId="SquireCompanionPlayer" skillMinion="Squire" skillMinionItemSet="2"/>
      </Skill>
    </SkillSet>
  </Skills>
  <Tree activeSpec="1">
    <Spec nodes="" treeVersion="1_0"/>
  </Tree>
</PathOfBuilding2>
"""


def test_pob2_squire_itemset_import_and_details():
    from app.pob_details import build_details
    from app.pob_parser import parse_pob_xml

    build = parse_pob_xml(POB2_SQUIRE_XML)
    squire_items = build["variants"][0]["squire_items"]
    assert {it["slot"]: it["name"] for it in squire_items} == {
        "helmet": "Crown of Eyes",
        "body": "Irongrasp",
        "gloves": "The Master's Reach",
        "boots": "Bushwhack",
    }

    details = build_details(POB2_SQUIRE_XML)
    assert "### Items saved in PoB2 but NOT equipped" not in details
    assert "Other item set, not in use (Squire)" not in details
    assert "Squire Helmet: Crown of Eyes" in details


def test_squire_api_merges_pob2_and_tombstones(tmp_path, monkeypatch):
    from app.pob_parser import parse_pob_xml

    store = SessionStore(tmp_path / "sessions.db")
    monkeypatch.setattr(main_mod, "session_store", store)
    build = parse_pob_xml(POB2_SQUIRE_XML)
    session = store.create_session(
        title="Knight PoB2",
        env_key="knight-pob2",
        env_title="Knight",
        loaded_build=build,
    )
    client = TestClient(main_mod.app)

    initial = client.get("/api/squire", params={"session_id": session["id"]})
    assert initial.status_code == 200
    assert {it["slot"]: it["name"] for it in initial.json()["items"]} == {
        "helmet": "Crown of Eyes",
        "body": "Irongrasp",
        "gloves": "The Master's Reach",
        "boots": "Bushwhack",
    }

    equipped = client.post(
        "/api/squire/item",
        json={"session_id": session["id"], "raw_text": MACE_TEXT},
    )
    assert equipped.status_code == 200
    assert len(equipped.json()["items"]) == 5
    assert any(it["slot"] == "mainHand" and it["name"] == "Brutus' Lead Sprinkler" for it in equipped.json()["items"])

    removed_helm = client.delete(
        "/api/squire/item",
        params={"session_id": session["id"], "slot": "helmet"},
    )
    assert removed_helm.status_code == 200
    slots_after = {it["slot"] for it in removed_helm.json()["items"]}
    assert "helmet" not in slots_after
    assert slots_after == {"mainHand", "body", "gloves", "boots"}

    after_reload = client.get("/api/squire", params={"session_id": session["id"]})
    assert "helmet" not in {it["slot"] for it in after_reload.json()["items"]}


def test_squire_dps_calculation_presence_and_synergies():
    from app.pob_parser import parse_pob_xml
    from app.squire import calculate_squire_dps, merge_squire_gear

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
  <Build ascendClassName="Knight" className="Duelist" level="95" mainSocketGroup="1">
    <PlayerStat stat="CombinedDPS" value="0"/>
    <MinionStat stat="CombinedDPS" value="0"/>
    <MinionStat stat="Life" value="1973"/>
    <MinionStat stat="TotalEHP" value="49153.5"/>
    <MinionStat stat="EnergyShield" value="249"/>
  </Build>
  <Items activeItemSet="1" weaponSet="1">
    <Item id="1">
      Rarity: UNIQUE
      The Hammer of Faith
      Giant Maul
      Quality: 20
      Implicits: 0
      340% increased Physical Damage
      10% reduced Attack Speed
    </Item>
    <Item id="2">
      Rarity: RARE
      Skull Cry
      Chronal Sceptre
      Implicits: 1
      Allies in your Presence deal 80% increased Damage
      Allies in your Presence deal 83% increased Damage
    </Item>
    <Item id="3">
      Rarity: UNIQUE
      The Fallen Formation
      Lamellar Mail
      Implicits: 0
      Allies in your Presence gain added Attack Damage equal
      to 14% of your main hand Weapon's damage
    </Item>
    <Item id="4">
      Rarity: UNIQUE
      Crown of Eyes
      Vermeil Circlet
      Implicits: 0
      Increases and Reductions to Spell damage also apply to Attacks
    </Item>
    <Item id="5">
      Rarity: UNIQUE
      Irongrasp
      Knight Armour
      Implicits: 0
      +100 to Strength
      Iron Will
    </Item>
    <ItemSet id="1" title="Default" weaponSet="1">
      <Slot itemId="1" name="Weapon 1"/>
      <Slot itemId="2" name="Weapon 2"/>
      <Slot itemId="3" name="Body Armour"/>
    </ItemSet>
    <ItemSet id="2" title="Squire" weaponSet="1">
      <Slot itemId="4" name="Helmet"/>
      <Slot itemId="5" name="Body Armour"/>
    </ItemSet>
  </Items>
  <Skills activeSkillSet="1">
    <SkillSet id="1">
      <Skill enabled="true" id="1">
        <Gem enabled="true" level="20" nameSpec="Summon Squire" skillId="SquireCompanionPlayer" skillMinion="Squire" skillMinionItemSet="2"/>
      </Skill>
    </SkillSet>
  </Skills>
  <Tree activeSpec="1"><Spec nodes="" treeVersion="1_0"/></Tree>
</PathOfBuilding2>
"""
    build = parse_pob_xml(xml)
    gear = merge_squire_gear(build, None)
    dps_unarmed = calculate_squire_dps(gear, build)
    assert dps_unarmed["source"] == "estimate"
    assert dps_unarmed["pob2_minion_life"] == 1973
    assert dps_unarmed["pob2_minion_ehp"] == 49153.5
    assert dps_unarmed["breakdown"]["presence_added_hit"] > 0
    assert dps_unarmed["breakdown"]["increased_damage_pct"] >= 163
    assert dps_unarmed["estimated_dps"] > 0
    assert any("Crown of Eyes + Iron Will" in c for c in dps_unarmed["breakdown"]["contributors"])

    _, mace = parse_squire_item(MACE_TEXT)
    dps_armed = calculate_squire_dps({**gear, "mainHand": mace}, build)
    assert dps_armed["breakdown"]["weapon_avg_hit"] > dps_unarmed["breakdown"]["weapon_avg_hit"]
    assert dps_armed["estimated_dps"] > dps_unarmed["estimated_dps"]


def test_squire_config_endpoint_and_hash_invalidation(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions.db")
    monkeypatch.setattr(main_mod, "session_store", store)
    session = store.create_session(title="Knight Cfg", env_key="knight-cfg", env_title="Knight")
    client = TestClient(main_mod.app)

    res = client.post(
        "/api/squire/config",
        json={
            "session_id": session["id"],
            "skill_damage_pct": 250,
            "skill_speed_pct": 120,
            "recent_skills": 3,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["config"]["skill_damage_pct"] == 250.0
    assert body["config"]["recent_skills"] == 3
    assert body["dps"]["breakdown"]["more_damage_pct"] == 60.0

    _, mace = parse_squire_item(MACE_TEXT)
    h1 = _compute_context_hash({}, {"ascendancy": "Knight"}, "wiki_only", squire_gear={"mainHand": mace}, squire_config={"recent_skills": 1})
    h2 = _compute_context_hash({}, {"ascendancy": "Knight"}, "wiki_only", squire_gear={"mainHand": mace}, squire_config={"recent_skills": 3})
    assert h1 != h2

    fresh = _build_fresh_prompt(
        [{"role": "user", "content": "How strong is my squire?"}],
        sources_mode="wiki_only",
        loaded_build={"ascendancy": "Knight"},
        squire_gear={"mainHand": mace},
        squire_config={"recent_skills": 3},
    )
    assert "Estimated Squire DPS:" in fresh


def test_pasted_rune_not_double_counted_and_bonded_ignored():
    from app.squire import calculate_squire_dps

    helm_with_rune = """Item Class: Helmets
Rarity: Rare
Rune Helm
Festival Mask
--------
Armour: 120
--------
Item Level: 70
--------
25% increased Attack Damage (rune)
Bonded: 100% increased Attack Damage (rune)
"""
    _, helm = parse_squire_item(helm_with_rune)
    assert all("(rune)" not in m.lower() for m in helm["modifiers"])
    dps = calculate_squire_dps({"helmet": helm}, {"ascendancy": "Knight"})
    assert dps["breakdown"]["increased_damage_pct"] == 25.0


def test_squire_dps_filters_inactive_weapon_set_passives_and_uses_swap_mh(monkeypatch):
    import app.squire as squire_mod

    class _FakeTree:
        nodes = {
            "1": {"stats": ["Minions deal 20% increased Damage"]},
            "2": {"stats": ["Minions deal 99% increased Damage"]},
        }

    monkeypatch.setattr(squire_mod, "get_passive_tree", lambda: _FakeTree())
    loaded_build = {
        "ascendancy": "Knight",
        "items": [
            {
                "slot": "mainHand",
                "base_type": "Giant Maul",
                "modifiers": [],
                "quality": 0,
            },
            {
                "slot": "body",
                "modifiers": [
                    "Allies in your Presence gain added Attack Damage equal to 10% of your main hand Weapon's damage"
                ],
            },
        ],
        "swap_items": [
            {
                "slot": "mainHandSwap",
                "base_type": "Giant Maul",
                "modifiers": ["100% increased Physical Damage"],
                "quality": 20,
            }
        ],
        "passives": {
            "selected_ids": [1, 2],
            "weapon_set_nodes": {"1": ["2"], "2": ["1"]},
            "active_weapon_set": 2,
        },
    }
    dps = squire_mod.calculate_squire_dps({}, loaded_build)
    assert dps["breakdown"]["increased_damage_pct"] == 20.0
    assert dps["breakdown"]["player_main_hand_avg_hit"] > 200


def test_squire_two_hand_and_offhand_mutually_exclusive(tmp_path, monkeypatch):
    from app.squire import calculate_squire_dps

    store = SessionStore(tmp_path / "sessions.db")
    monkeypatch.setattr(main_mod, "session_store", store)
    session = store.create_session(title="Knight 2H", env_key="knight-2h", env_title="Knight")
    client = TestClient(main_mod.app)

    two_hand_text = """Item Class: Two Hand Maces
Rarity: Rare
Doom Maul
Giant Maul
--------
Physical Damage: 120-180
Attacks per Second: 1.00
--------
Item Level: 75
"""
    assert client.post("/api/squire/item", json={"session_id": session["id"], "raw_text": SHIELD_TEXT}).status_code == 200
    after_2h = client.post("/api/squire/item", json={"session_id": session["id"], "raw_text": two_hand_text}).json()
    assert {it["slot"] for it in after_2h["items"]} == {"mainHand"}

    after_shield = client.post("/api/squire/item", json={"session_id": session["id"], "raw_text": SHIELD_TEXT}).json()
    assert {it["slot"] for it in after_shield["items"]} == {"offHand"}

    # Guard direct calculator calls too: 2H mainHand must never dual-wield with offHand.
    _, two_h = parse_squire_item(two_hand_text)
    _, one_h = parse_squire_item(MACE_TEXT, "offHand")
    dps_both = calculate_squire_dps({"mainHand": two_h, "offHand": one_h}, {"ascendancy": "Knight"})
    dps_2h_only = calculate_squire_dps({"mainHand": two_h}, {"ascendancy": "Knight"})
    assert dps_both["estimated_dps"] == dps_2h_only["estimated_dps"]
    assert "Dual-wield (+10% AS)" not in dps_both["breakdown"]["contributors"]


def test_squire_socketed_skills_import_api_and_context(tmp_path, monkeypatch):
    from app.squire import format_squire_context, squire_skills_from_build

    loaded_build = {
        "ascendancy": "Knight",
        "skills": [
            {
                "name": "Summon Squire",
                "supports": [
                    {"name": "Tempest Bell", "level": 19, "quality": 20},
                    {"name": "Whirling Assault", "level": 19, "quality": 20},
                    {"name": "Rapid Attacks II", "level": 1, "quality": 0},
                ],
            }
        ],
    }
    imported = squire_skills_from_build(loaded_build)
    assert [(s["name"], s["kind"]) for s in imported] == [
        ("Tempest Bell", "skill"),
        ("Whirling Assault", "skill"),
        ("Rapid Attacks II", "support"),
    ]

    store = SessionStore(tmp_path / "sessions.db")
    monkeypatch.setattr(main_mod, "session_store", store)
    session = store.create_session(title="Knight Skills", env_key="knight-skills", env_title="Knight")
    client = TestClient(main_mod.app)

    skills_payload = [
        {"name": "Tempest Bell", "kind": "skill", "level": 19, "quality": 20},
        {"name": "Whirling Assault", "kind": "skill", "level": 19, "quality": 20},
        {"name": "Whispers of the Damned", "kind": "skill", "level": 18, "quality": 20},
        {"name": "Rapid Attacks II", "kind": "support", "level": 1, "quality": 0},
        {"name": "Ancestral Call II", "kind": "support", "level": 1, "quality": 0},
    ]
    res = client.post("/api/squire/skills", json={"session_id": session["id"], "skills": skills_payload})
    assert res.status_code == 200
    body = res.json()
    assert len(body["skills"]) == 5
    assert body["config"]["recent_skills"] == 3
    assert body["dps"]["breakdown"]["more_damage_pct"] == 60.0

    ctx = format_squire_context({}, None, None, body["skills"])
    assert "Active: Tempest Bell (Lv 19/20%), Whirling Assault (Lv 19/20%), Whispers of the Damned (Lv 18/20%)" in ctx
    assert "Supports: Rapid Attacks II (Lv 1), Ancestral Call II (Lv 1)" in ctx

    h1 = _compute_context_hash({}, {"ascendancy": "Knight"}, "wiki_only", squire_skills=skills_payload[:1])
    h2 = _compute_context_hash({}, {"ascendancy": "Knight"}, "wiki_only", squire_skills=skills_payload)
    assert h1 != h2

    # Clearing Squire items preserves saved socketed skills.
    cleared = client.delete("/api/squire/item", params={"session_id": session["id"]})
    assert cleared.status_code == 200
    assert len(cleared.json()["skills"]) == 5
