"""Is a copied item worth keeping for some other build? (app/item_value.py)"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import agent, main
from app.item_value import assess_item, price_arguments, price_spec
from app.pob_engine import PobEngine, find_pob2_install, pob_engine


def _family(kind: str, group: str, *templates: str) -> list[dict]:
    """Tiers of one mod, best first."""
    return [
        {"id": f"{group}{i}", "type": kind, "affix": "", "group": group, "level": 90 - i * 10, "lines": t.split("|")}
        for i, t in enumerate(templates)
    ]


STAFF_MODS = [
    *_family("Prefix", "More", "(60-69)% more Spell Damage", "(50-59)% more Spell Damage", "(40-49)% more Spell Damage"),
    *_family("Prefix", "Mana", "+(300-328) to maximum Mana", "+(250-299) to maximum Mana", "+(200-249) to maximum Mana"),
    *_family("Suffix", "Level", "+(5-6) to Level of all Spell Skills", "+4 to Level of all Spell Skills", "+3 to Level of all Spell Skills"),
    *_family("Suffix", "Cast", "(50-60)% increased Cast Speed", "(40-49)% increased Cast Speed", "(30-39)% increased Cast Speed"),
    *_family("Suffix", "Regen", "(60-69)% increased Mana Regeneration Rate", "(50-59)% increased Mana Regeneration Rate"),
    *_family("Suffix", "Int", "+(31-33) to Intelligence", "+(28-30) to Intelligence"),
]


def _item(explicits: list[str], mods=STAFF_MODS, **extra) -> dict:
    return {"ok": True, "name": "Doom Call", "rarity": "RARE", "type": "Staff", "weapon": True,
            "tags": ["staff", "twohand"], "explicits": explicits, "mods": mods, **extra}


def test_staff_with_matching_top_mods_is_kept_for_spell_builds():
    value = assess_item(_item(["65% more Spell Damage", "+5 to Level of all Spell Skills", "45% increased Cast Speed"]))
    assert value["verdict"] == "keep"
    assert value["fits"] == ["spell"]
    assert [m["tier"] for m in value["mods"]] == [1, 1, 2]


def test_mana_staff_with_top_tiers_is_not_kept():
    """The example of the request: every mod is T1, but they are about mana on a damage weapon."""
    value = assess_item(_item(["+310 to maximum Mana", "65% increased Mana Regeneration Rate", "+32 to Intelligence"]))
    assert value["verdict"] == "sell"
    assert value["reason"] == "scattered"
    assert value["fits"] == ["mana"]


def test_low_tiers_do_not_count():
    ladder = [f"+({90 - i * 10}-{99 - i * 10}) to maximum Life" for i in range(9)]
    ring = _item(["+12 to maximum Life"], mods=_family("Prefix", "Life", *ladder), type="Ring", weapon=False, tags=["ring"])
    value = assess_item(ring)
    assert (value["mods"][0]["tier"], value["mods"][0]["good"]) == (9, False)
    assert (value["verdict"], value["reason"]) == ("sell", "few_good")


def test_quarterstaff_is_an_attack_weapon_although_pob2_calls_it_a_staff():
    mods = [
        *_family("Prefix", "Phys", "(170-179)% increased Physical Damage"),
        *_family("Prefix", "Flat", "Adds (40-50) to (80-90) Physical Damage"),
        *_family("Suffix", "AS", "(26-28)% increased Attack Speed"),
    ]
    lines = ["175% increased Physical Damage", "Adds 45 to 85 Physical Damage", "27% increased Attack Speed"]
    value = assess_item(_item(lines, mods=mods, tags=["staff", "warstaff"]))
    assert (value["verdict"], value["fits"]) == ("keep", ["physical_attack"])


def test_attack_weapon_without_damage_is_never_a_clear_keep():
    mods = [
        *_family("Suffix", "AS", "(26-28)% increased Attack Speed"),
        *_family("Suffix", "Crit", "+(4-5)% to Critical Hit Chance"),
        *_family("Suffix", "Multi", "+(35-39)% to Critical Damage Bonus"),
    ]
    lines = ["27% increased Attack Speed", "+4% to Critical Hit Chance", "+36% to Critical Damage Bonus"]
    value = assess_item(_item(lines, mods=mods, type="Bow", tags=["bow"]))
    assert (value["verdict"], value["reason"]) == ("check", "no_damage")


def test_ring_with_life_and_resistances_fits_any_build():
    mods = [
        *_family("Prefix", "Life", "+(100-119) to maximum Life"),
        *_family("Suffix", "Fire", "+(41-45)% to Fire Resistance"),
        *_family("Suffix", "Cold", "+(41-45)% to Cold Resistance"),
        *_family("Suffix", "Chaos", "+(24-27)% to Chaos Resistance"),
    ]
    lines = ["+110 to maximum Life", "+42% to Fire Resistance", "+43% to Cold Resistance", "+25% to Chaos Resistance"]
    value = assess_item(_item(lines, mods=mods, type="Ring", weapon=False, tags=["ring"]))
    assert (value["verdict"], value["fits"]) == ("keep", ["any"])


def test_unknown_tier_is_said_and_counts_half():
    value = assess_item(_item(["999% more Spell Damage", "+5 to Level of all Spell Skills", "45% increased Cast Speed"]))
    assert value["mods"][0]["tier"] is None
    assert value["verdict"] == "check"


def test_one_top_skill_level_mod_is_worth_a_look():
    value = assess_item(_item(["+6 to Level of all Spell Skills"]))
    assert value["verdict"] == "check"


def test_unique_has_no_tiers_but_is_worth_a_price_check():
    item = _item(["Some fixed mod"], rarity="UNIQUE", name="Greentusk, Runeforged Arced Blade")
    value = assess_item(item)
    assert (value["verdict"], value["reason"], value["mods"]) == ("check", "unique", [])


@pytest.mark.parametrize("item", [None, {"ok": False}, _item([]), _item(["x"], type="Flask"), _item(["x"], type="Jewel")])
def test_nothing_is_said_about_items_without_mods_to_judge(item):
    assert assess_item(item) is None


def test_price_search_asks_for_the_mods_that_fit_a_bit_below_their_rolls():
    item = _item(["65% more Spell Damage", "+5 to Level of all Spell Skills", "+310 to maximum Mana", "+32 to Intelligence"])
    spec = price_spec(item, {"item_class": "Staves", "dps": {}})
    assert spec["category"] == "Staves"
    assert spec["rarity"] == "nonunique"
    # The skill level stays: +4 is another item
    assert set(spec["stats"][:2]) == {"58% more Spell Damage", "+5 to Level of all Spell Skills"}
    assert spec["corrupted"] is False


AMULET_MODS = [
    *_family("Suffix", "Minion", *(f"+{n} to Level of all Minion Skills" for n in (3, 2, 1))),
    *_family("Prefix", "Spirit", "+(47-50) to Spirit", "+(43-46) to Spirit", "+(38-42) to Spirit", "+(34-37) to Spirit", "+(30-33) to Spirit"),
    *_family("Suffix", "Lightning", "+(41-45)% to Lightning Resistance", "+(36-40)% to Lightning Resistance"),
    *_family("Prefix", "Mana", *(f"+({n}-{n + 9}) to maximum Mana" for n in range(150, 0, -10))),
]


def test_price_search_keeps_middling_tiers_of_mods_buyers_pay_for():
    # +35 Spirit and +1 Minion Skills are not top tiers, yet they are the price of this amulet; +13 Mana is not
    item = _item(["+35 to Spirit", "+1 to Level of all Minion Skills", "+40% to Lightning Resistance", "+13 to maximum Mana"],
                 mods=AMULET_MODS, type="Amulet", weapon=False, tags=["amulet"])
    spec = price_spec(item, {"item_class": "Amulets", "base_type": "Solar Amulet", "properties": {"corrupted": True}})
    assert spec["stats"] == ["+1 to Level of all Minion Skills", "+31 to Spirit", "+36% to Lightning Resistance"]
    assert spec["base_type"] == "Solar Amulet" and spec["corrupted"] is True
    assert price_arguments(spec) == (
        '--similar --status "securable" --corrupted yes --category "Amulets" --rarity "nonunique" --base "Solar Amulet" '
        '--stat "+1 to Level of all Minion Skills" --stat "+31 to Spirit" --stat "+36% to Lightning Resistance"'
    )


@pytest.mark.parametrize("bad", ['+5 to Strength" ; calc "', "+5 to $(calc)", "+5 to `calc`", "+5 to Strength\\", "+5 to\nStrength", "+5 to \u201dx"])
def test_item_text_cannot_leave_its_argument_in_the_shell(bad):
    # The model runs these arguments as they are, and the item text may come from someone else
    spec = {"category": "Rings", "stats": [bad, "+60 to maximum Life"]}
    assert price_arguments(spec) == '--similar --category "Rings" --stat "+60 to maximum Life"'
    assert price_arguments({"item_name": bad, "rarity": "unique"}) == ""


def test_price_search_of_armour_asks_for_its_defences_as_totals():
    item = _item(["+44 to maximum Energy Shield", "141% increased Evasion and Energy Shield", "+90 to maximum Life",
                  "35% reduced Attribute Requirements"], mods=[], type="Gloves", weapon=False, tags=["gloves"], rarity="RARE")
    spec = price_spec(item, {"item_class": "Gloves", "base_type": "Silk Gloves", "defences": {"evasion_rating": 210.0, "energy_shield": 72.0}})
    assert (spec["min_evasion"], spec["min_energy_shield"]) == (189, 64)
    # Another base with the same defences is as good, and the defence mods are in the totals
    assert "base_type" not in spec and spec["stats"] == ["+81 to maximum Life"]


def test_price_search_of_an_attack_weapon_uses_its_dps():
    mods = _family("Prefix", "Phys", "(170-179)% increased Physical Damage")
    item = _item(["175% increased Physical Damage"], mods=mods, type="Bow", tags=["bow"])
    spec = price_spec(item, {"item_class": "Bows", "dps": {"physical_dps": 400.0, "elemental_dps": 30.0, "total_dps": 430.0}})
    assert spec["min_pdps"] == 360
    assert "stats" not in spec


def test_price_search_of_a_unique_uses_its_name_and_rolls():
    item = _item(["280% increased Amount Recovered", "51% reduced maximum Charges", "Feral"], rarity="UNIQUE")
    spec = price_spec(item, {"name": "Greentusk", "base_type": "Arced Blade", "item_class": "Bows"})
    assert (spec["item_name"], spec["base_type"], spec["rarity"]) == ("Greentusk", "Arced Blade", "unique")
    # The roll itself: 280% can cost several times what 252% does. Fewer charges are worse, so that is no minimum
    assert spec["stats"] == ["280% increased Amount Recovered"]


STAFF_TEXT = """Item Class: Staves
Rarity: Rare
Doom Call
Ashen Staff
--------
Item Level: 82
--------
65% more Spell Damage
+5 to Level of all Spell Skills
45% increased Cast Speed
"""


def test_card_gets_the_item_value_without_a_build(monkeypatch):
    monkeypatch.setattr(main, "_resolve_active_overlay_session", lambda session_id: None)
    monkeypatch.setattr(pob_engine, "item_mods", lambda text: _item(
        ["65% more Spell Damage", "+5 to Level of all Spell Skills", "45% increased Cast Speed"]))
    monkeypatch.setattr(main, "price_check_enabled", lambda: False)
    res = TestClient(main.app).post("/api/overlay/compare-item", json={"raw_text": STAFF_TEXT})
    value = res.json()["comparison"]["item_value"]
    assert value["verdict"] == "keep"
    assert value["price_check"] is False


def test_price_endpoint_sends_nothing_while_the_price_check_is_off(monkeypatch):
    monkeypatch.setattr(main, "price_check_enabled", lambda: False)

    async def never(spec):
        raise AssertionError("no price check while it is off")

    monkeypatch.setattr(main, "price_similar", never)
    res = TestClient(main.app).post("/api/overlay/item-price", json={"raw_text": STAFF_TEXT})
    assert res.json()["error"] == "price_check_disabled"


def test_price_endpoint_prices_the_copied_item(monkeypatch):
    asked = []

    async def fake(spec):
        asked.append(spec)
        return {"url": "https://t", "total": 3, "price": {"median": 5, "currency": "divine"}, "disclosure": "d"}

    monkeypatch.setattr(main, "price_check_enabled", lambda: True)
    monkeypatch.setattr(main, "price_similar", fake)
    monkeypatch.setattr(pob_engine, "item_mods", lambda text: _item(["65% more Spell Damage"]))
    res = TestClient(main.app).post("/api/overlay/item-price", json={"raw_text": STAFF_TEXT})
    assert res.json()["price"]["median"] == 5
    assert asked[0]["stats"] == ["58% more Spell Damage"]


def test_chat_gets_the_price_search_ready_to_run(monkeypatch):
    monkeypatch.setattr(pob_engine, "item_mods", lambda text: _item(["65% more Spell Damage", "45% increased Cast Speed"]))
    block = agent._format_price_block([STAFF_TEXT])
    assert '- Doom Call: `trade-price --similar --status "securable" --corrupted no --category "Staves"' in block
    assert '--base "Ashen Staff" --stat "58% more Spell Damage" --stat "40% increased Cast Speed"`' in block
    monkeypatch.setattr(pob_engine, "item_mods", lambda text: None)
    assert agent._format_price_block([STAFF_TEXT]) == ""


def test_price_endpoint_shows_worse_items_as_unsure_when_nothing_as_good_is_for_sale(monkeypatch):
    async def fake(spec):
        return {"total": 0, "price": None, "url": "https://strict", "with_fewer_mods": {
            "total": 9, "price": {"median": 5, "currency": "divine"}, "url": "https://wider", "reliability": {"low_confidence": False}}}

    monkeypatch.setattr(main, "price_check_enabled", lambda: True)
    monkeypatch.setattr(main, "price_similar", fake)
    monkeypatch.setattr(pob_engine, "item_mods", lambda text: _item(["65% more Spell Damage"]))
    out = TestClient(main.app).post("/api/overlay/item-price", json={"raw_text": STAFF_TEXT}).json()
    assert out["url"] == "https://wider" and out["reliability"]["low_confidence"] is True


@pytest.mark.skipif(find_pob2_install() is None, reason="Path of Building 2 is not installed")
def test_real_pob2_install_lists_the_mods_of_an_item_without_a_build():
    engine = PobEngine()
    try:
        item = engine.item_mods(STAFF_TEXT)
    finally:
        engine.shutdown()
    assert item["type"] == "Staff"
    assert "65% more Spell Damage" in item["explicits"]
    assert any("more Spell Damage" in line for mod in item["mods"] for line in mod["lines"])
    assert assess_item(item)["fits"] == ["spell"]


@pytest.mark.parametrize("closest", [{"median": 4, "currency": "chaos"}, None])
def test_price_endpoint_shows_far_better_items_only_as_a_ceiling(monkeypatch, closest):
    async def fake(spec):
        return {
            "price": {"median": 60, "currency": "divine"}, "cheapest_price": {"amount": 15, "currency": "divine"},
            "much_better_mods": ["+1 to Level of all Minion Skills"], "reliability": {"low_confidence": False},
            "with_fewer_mods": {"price": closest, "cheapest_price": None, "reliability": {"low_confidence": False}},
        }

    monkeypatch.setattr(main, "price_check_enabled", lambda: True)
    monkeypatch.setattr(main, "price_similar", fake)
    monkeypatch.setattr(pob_engine, "item_mods", lambda text: _item(["65% more Spell Damage"]))
    out = TestClient(main.app).post("/api/overlay/item-price", json={"raw_text": STAFF_TEXT}).json()
    assert out["price"] == closest and out["better_from"] == {"amount": 15, "currency": "divine"}
    assert closest is None or out["reliability"]["low_confidence"] is True
