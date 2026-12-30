"""The game's internal item and stat ids, put into words with PoB2's data files."""
from __future__ import annotations

import copy

import pytest

from app import pob_data, pob_item_text
from app.build_guide import format_guide_context
from app.maxroll_parser import parse_maxroll_planner_profile, stage_for_level

BASES = '''
itemBases["Metadata/Items/Amulets/FourAmulet4"] = {
	name = "Jade Amulet",
	type = "Amulet",
}
itemBases["Metadata/Items/Armours/BodyArmours/FourBodyStr15"] = {
	name = "Abyssal Cuirass",
	type = "Body Armour",
}
'''
UNIQUES = '''return {
[[
Defiance of Destiny
Jade Amulet
Implicits: 1
{tags:attribute}+(10-15) to Dexterity
{tags:resource,life}(6-10)% increased maximum Life
{tags:resource}Gain (20-30)% of Missing Unreserved Life before being Hit by an Enemy
]],[[
Other Jade
Jade Amulet
Implicits: 1
{tags:attribute}+(10-15) to Dexterity
{tags:resource,life}(6-10)% increased maximum Life
Something else entirely
]],
}'''


def _entry(number, stats, *variants):
    texts = ",".join(
        f'[{i}]={{{special}limit={{{",".join(f"[{j}]={{[1]={lo},[2]={hi}}}" for j, (lo, hi) in enumerate(limits, 1))}}},text="{text}"}}'
        for i, (text, limits, special) in enumerate(variants, 1)
    )
    names = ",".join(f'[{i}]="{s}"' for i, s in enumerate(stats, 1))
    return f"[{number}]={{[1]={{{texts}}},stats={{{names}}}}}," + "".join(f'["{s}"]={number},' for s in stats)


ANY = ('"#"', '"#"')
NEGATE = '[1]={k="negate",v=1},'
STATS = "return {" + "".join([
    _entry(1, ["base_maximum_life"], ("{0:+d} to maximum Life", [ANY], "")),
    _entry(2, ["attack_minimum_added_physical_damage", "attack_maximum_added_physical_damage"],
           ("Adds {0} to {1} Physical Damage to Attacks", [ANY, ANY], "")),
    _entry(3, ["maximum_life_+%"], ("{0}% increased maximum Life", [(1, '"#"')], ""),
           ("{0}% reduced maximum Life", [('"#"', -1)], NEGATE)),
    _entry(4, ["missing_life"], ("Gain {0}% of Missing Unreserved Life before being Hit by an Enemy", [ANY], "")),
    _entry(5, ["life_regen_per_minute"], ("{0} Life Regeneration per second", [ANY], '[1]={k="per_minute_to_per_second",v=1},')),
    # The second stat of this mod switches the damage off
    _entry(6, ["local_physical_damage_+%", "no_physical_damage"], ("No Physical Damage", [ANY, (1, '"#"')], ""),
           ("{0}% increased Physical Damage", [(1, '"#"'), (0, 0)], "")),
    _entry(9, ["granted_passive"], ("Allocates {0}", [ANY], '[1]={k="passive_hash",v=1},')),
    _entry(7, ["cold_res"], ("{0:+d}% to Cold Resistance", [ANY], "")),
    _entry(8, ["unknown_rule"], ("Does {0} things", [ANY], '[1]={k="brand_new_rule",v=1},')),
]) + "}"


@pytest.fixture
def pob2(tmp_path, monkeypatch):
    for name, text in (("Bases/a.lua", BASES), ("Uniques/amulet.lua", UNIQUES), ("StatDescriptions/stat_descriptions.lua", STATS)):
        file = tmp_path / "Data" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(pob_data, "find_pob2_install", lambda: tmp_path)
    monkeypatch.setattr(pob_data, "installed_pob2_stamp", lambda: str(tmp_path))
    pob_item_text.cache_clear()
    yield
    pob_item_text.cache_clear()


def test_base_name_is_the_name_shown_in_game(pob2):
    assert pob_item_text.base_name("Metadata/Items/Armours/BodyArmours/FourBodyStr15") == "Abyssal Cuirass"
    assert pob_item_text.base_name("Metadata/Items/Nope") == ""


def test_stats_read_like_the_lines_on_an_item(pob2):
    lines = pob_item_text.stat_lines({
        "attack_minimum_added_physical_damage": 5, "attack_maximum_added_physical_damage": 9,
        "base_maximum_life": 40, "maximum_life_+%": -10, "life_regen_per_minute": 1092,
    })
    assert list(lines.values()) == [
        "Adds 5 to 9 Physical Damage to Attacks", "+40 to maximum Life", "10% reduced maximum Life",
        "18.2 Life Regeneration per second",
    ]


def test_a_stat_we_cannot_word_correctly_is_left_out(pob2):
    assert pob_item_text.stat_lines({"unknown_rule": 3, "not_in_pob2": 1}) == {}


def test_goal_is_the_stat_without_its_number(pob2):
    goal = lambda stat: (pob_item_text.stat_goal(stat) or ("", ""))[1]  # noqa: E731
    assert goal("base_maximum_life") == "maximum Life"
    assert goal("cold_res") == "Cold Resistance"
    assert goal("local_physical_damage_+%") == "% increased Physical Damage"
    assert goal("pseudo.pseudo_total_elemental_resistance") == "Elemental Resistances"
    assert goal("not_in_pob2") == ""
    assert goal("granted_passive") == ""  # "Allocates" says nothing without the passive
    # The lowest and the highest roll of one mod are one goal
    assert pob_item_text.stat_goal("attack_minimum_added_physical_damage") == pob_item_text.stat_goal(
        "attack_maximum_added_physical_damage"
    )


def test_unique_is_found_by_its_base_and_mods(pob2):
    lines = ["10% increased maximum Life", "Gain 30% of Missing Unreserved Life before being Hit by an Enemy"]
    assert pob_item_text.unique_name("Jade Amulet", lines) == "Defiance of Destiny"
    assert pob_item_text.unique_name("Jade Amulet", lines[:1]) == ""  # both have it


def _planner(profiles, items=None, **more):
    return {"data": {"items": items or {}, "profiles": profiles, **more}}


def _profile(name, helm=1, **more):
    variant = {"items": {"BodyArmour": helm} if helm else {}, "priority": more.pop("priority", {})}
    return {"name": name, "equipment": {"variants": [variant]}, **more}


ITEMS = {"1": {"base": "Metadata/Items/Armours/BodyArmours/FourBodyStr15", "rarity": "rare", "name": "Budget",
               "sockets": ["Metadata/Items/SoulCores/RuneEnhance"],
               "stats": {"explicit": {"base_maximum_life": 40}, "rune": {"local_physical_damage_+%": 28}}}}


def test_maxroll_items_are_in_the_games_words(pob2):
    prio = {"BodyArmour": {"required": [{"id": "attack_minimum_added_physical_damage"}, {"id": "attack_maximum_added_physical_damage"}],
                           "optional": [{"id": "dummy_stat_display_nothing"}]}}
    guide = parse_maxroll_planner_profile(_planner([_profile("Endgame", priority=prio)], ITEMS), "u")
    entry = guide["stages"][0]["slots"]["body"][0]
    assert entry["base"] == "Abyssal Cuirass"
    assert entry["wants"] == ["Adds Physical Damage to Attacks", "+40 to maximum Life"]
    assert entry["notes"] == ["Runes: 28% increased Physical Damage"]


def test_without_pob2_codes_are_not_shown_as_names():
    pob_item_text.cache_clear()
    prio = {"BodyArmour": {"required": [{"id": "base_maximum_life"}]}}
    guide = parse_maxroll_planner_profile(_planner([_profile("Endgame", priority=prio)], ITEMS), "u")
    entry = guide["stages"][0]["slots"]["body"][0]
    assert entry["base"] == ""
    assert entry["wants"] == ["Maximum Life"]


def test_unique_without_a_name_gets_it_from_the_page_or_pob2(pob2):
    unique = {"base": "Metadata/Items/Amulets/FourAmulet4", "rarity": "unique", "unique": "FourUniqueAmulet8",
              "stats": {"explicit": {"maximum_life_+%": 10, "missing_life": 30}}}
    profile = {"name": "Endgame", "equipment": {"variants": [{"items": {"Amulet": 1}}]}}
    name = lambda planner: parse_maxroll_planner_profile(planner, "u")["stages"][0]["slots"]["amulet"][0]["unique"]  # noqa: E731
    assert name(_planner([profile], {"1": unique})) == "Defiance of Destiny"
    unknown = {**unique, "stats": {}}
    assert name(_planner([profile], {"1": unknown})) == ""
    embed = {"root": {"children": [{"type": "embed", "embedType": "poe2-unique-item", "id": "FourUniqueAmulet8", "text": "From Page"}]}}
    assert name(_planner([profile], {"1": unknown}, globalNotes={"intro": embed})) == "From Page"


def test_the_gear_set_the_author_selected_is_used(pob2):
    profile = {"name": "Endgame", "equipment": {"active": 1, "variants": [{"items": {}}, {"items": {"BodyArmour": 1}}]}}
    guide = parse_maxroll_planner_profile(_planner([profile], ITEMS), "u")
    assert "body" in guide["stages"][0]["slots"]


def test_active_stage_survives_an_empty_one_before_it(pob2):
    guide = parse_maxroll_planner_profile(
        _planner([_profile("Empty", 0), _profile("Wanted"), _profile("Later")], ITEMS, activeProfile=1), "u"
    )
    assert guide["stages"][guide["stage"]]["name"] == "Wanted"


def test_class_of_the_guide_is_known():
    from app.maxroll_parser import _resolve_class

    assert _resolve_class("StrFourb", "Warrior2") == ("Warrior", "Warbringer")
    assert _resolve_class("DexIntFourb", "Monk3") == ("Monk", "Acolyte of Chayula")
    assert _resolve_class("StrDexFour", "") == ("Duelist", "")


@pytest.mark.parametrize("names, active, level, chosen", [
    (["Campaign", "Mapping", "Endgame"], 2, 20, "Campaign"),
    (["Campaign", "Mapping", "Endgame"], 0, 92, "Mapping"),
    (["Campaign", "Mapping", "Endgame"], 2, 92, "Endgame"),
    (["Act 1", "Act 2", "Act 3", "Act 4-6", "Mapping"], 0, 40, "Act 3"),
    (["Level 1-22", "Shield Wall Campaign", "Endgame"], 2, 40, "Shield Wall Campaign"),
    (["Mapping", "Endgame"], 1, 30, "Mapping"),
    (["Campaign"], 0, 95, "Campaign"),
    (["Campaign", "Mapping", "Endgame"], 1, None, "Mapping"),  # no character loaded: the author's choice
])
def test_stage_follows_the_characters_level(names, active, level, chosen):
    guide = {"stages": [{"name": n} for n in names], "stage": active}
    assert names[stage_for_level(guide, level)] == chosen


def test_goal_we_cannot_compare_is_not_called_missing():
    guide = {"name": "G", "stage": 0, "stages": [{"name": "S", "description": "", "skills": [], "slots": {"helmet": [
        {"unique": "", "base": "", "levels": [0, 100], "wants": ["Wobbly Sprocket", "maximum Life"], "notes": []}]}}]}
    build = {"level": 90, "items": [{"slot": "helmet", "name": "H", "stats": [], "modifiers": ["10% increased Armour"]}]}
    text = format_guide_context(copy.deepcopy(guide), build)
    assert "Wobbly Sprocket [not compared]" in text
    assert "maximum Life [missing]" in text


def _staged(*stages):
    return {"stage": 0, "stages": [{"name": name, "passives": {"total_selected": passives}} for name, passives in stages]}


@pytest.mark.parametrize("passives, chosen", [
    (116, 1),  # "Early" is a small tree of the campaign, whatever its name
    (60, 0),
    (0, 0),  # a character whose tree we don't know
])
def test_stage_with_far_fewer_passives_than_the_character_is_behind_them(passives, chosen):
    guide = _staged(("Early", 65), ("Hybrid", 107), ("Hybrid Endgame", 112), ("Aspirational", 145))
    assert stage_for_level(guide, 71, passives) == chosen


def test_stage_opened_by_the_author_stays_when_no_tree_is_large_enough():
    assert stage_for_level(_staged(("Mapping", 60), ("Endgame", 70)), 95, 123) == 0
    assert stage_for_level(_staged(("Mapping", 0), ("Endgame", 120)), 95, 123) == 0  # a stage without a tree


def test_bonded_rune_line_is_not_a_stat_the_character_has():
    from app.build_guide import guide_view

    guide = {"name": "G", "stage": 0, "stages": [{"name": "S", "description": "", "skills": [], "slots": {"boots": [
        {"unique": "", "base": "", "levels": [0, 100], "wants": ["maximum Life"], "notes": []}]}}]}
    boots = {"slot": "boots", "name": "B", "stats": [], "modifiers": ["Bonded: +20 to maximum Life", "+18% to Cold Resistance"]}
    view = guide_view(guide, {"level": 90, "variants": [{"items": [boots]}]})
    assert view["slots"]["boots"]["wants"] == [{"text": "maximum Life", "have": "no"}]


def test_missing_chaos_resistance_is_missing():
    from app.build_guide import check_want

    assert check_want("Chaos Resistance", ["+18% to Cold Resistance"]) == "no"
    assert check_want("Chaos Resistance", ["+18% to Chaos Resistance"]) == "yes"
