"""Waystones, tablets, trial keys, relics and boss keys judged for the loaded build, without PoB2 or the AI CLI."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app import main
from app.agent import _format_comparison_cards, _format_overlay_compare_block
from app.endgame_check import build_profile, check_endgame_item
from app.main import app


def _build(raw: dict | None = None, keystones=(), charms=(), skills=()) -> dict:
    stats = {
        "Life": 2000, "EnergyShield": 100, "Armour": 500, "PhysicalDamageReduction": 5, "EvadeChance": 5,
        "FireResist": 75, "FireResistOverCap": 60, "ColdResist": 75, "ColdResistOverCap": 60,
        "LightningResist": 75, "LightningResistOverCap": 60, "ChaosResist": 30, "ChaosResistOverCap": 0,
        "CritChance": 5, "CritMultiplier": 2, "Ward": 0,
        **(raw or {}),
    }
    return {
        "pob_stats": {"raw": stats},
        "variants": [{
            "items": [{"slot": f"charm{i + 1}", "name": name, "base_type": name} for i, name in enumerate(charms)],
            "skills": list(skills),
            "passives": {"keystones": [{"name": name, "stats": []} for name in keystones]},
        }],
    }


def _waystone(*mods: str, tier: int = 15, rarity: str = "Rare", status: str = "") -> str:
    parts = [
        f"Item Class: Waystones\nRarity: {rarity}\nDread Route\nWaystone (Tier {tier})",
        f"Waystone Tier: {tier}\nRevives Available: 0\nMonster Pack Size: +22% (augmented)\nWaystone Drop Chance: +110% (augmented)",
        "Item Level: 80",
    ]
    if mods:
        parts.append("\n".join(mods))
    if status:
        parts.append(status)
    parts.append("Can be used in a Map Device, allowing you to enter a Map. Waystones can only be used once.")
    return "\n--------\n".join(parts)


def _only(mod: str, build: dict | None) -> dict:
    report = check_endgame_item(_waystone(mod), build)["endgame"]
    assert len(report["mods"]) == 1, report["mods"]
    return report["mods"][0]


def test_gear_is_not_an_endgame_item():
    assert check_endgame_item("Item Class: Rings\nRarity: Rare\nViper Loop\nRuby Ring\n--------\nItem Level: 79", None) is None


def test_properties_and_description_are_not_mods():
    comparison = check_endgame_item(_waystone("Monsters have 50% increased Area of Effect"), _build())
    report = comparison["endgame"]
    assert report["kind"] == "waystone"
    assert report["area_level"] == 79
    assert [m["text"] for m in report["mods"]] == ["Monsters have 50% increased Area of Effect"]
    assert "Revives Available: 0" in report["facts"]
    assert comparison["candidate"]["mods"] == ["Monsters have 50% increased Area of Effect"]
    assert comparison["matched_slot"] is None


def test_advanced_copy_rolls_are_read_as_the_rolled_value():
    text = _waystone('{ Suffix Modifier "of Exposure" (Tier: 1) }', "-10(-10--8)% maximum Player Resistances")
    mods = check_endgame_item(text, _build())["endgame"]["mods"]
    assert [m["text"] for m in mods] == ["-10% maximum Player Resistances"]


@pytest.mark.parametrize("line", ["-8% maximum Player Resistances", "-8% to maximum Player Resistances"])
def test_lower_max_resistance_ignores_overcap(line):
    mod = _only(line, _build())
    assert mod["level"] == "danger"
    assert mod["reason"] == "res_counts"
    assert mod["vars"]["to"] == 67
    assert mod["vars"]["pct"] == 32  # 33% gets through instead of 25%


def test_lower_max_resistance_does_nothing_below_the_new_cap():
    low = {f"{e}Resist": 40 for e in ("Fire", "Cold", "Lightning", "Chaos")} | {f"{e}ResistOverCap": 0 for e in ("Fire", "Cold", "Lightning")}
    report = check_endgame_item(_waystone("-8% maximum Player Resistances"), _build(low))["endgame"]
    assert report["mods"][0]["level"] == "safe"
    # The build itself is still in danger
    assert report["issues"][0]["reason"] == "res_low"
    assert report["verdict"] == "danger"


def test_penetration_ignores_overcap_and_the_curse_does_not():
    assert _only("Monster Damage Penetrates 16% Elemental Resistances", _build())["level"] == "danger"
    assert _only("Players are periodically Cursed with Elemental Weakness", _build())["level"] == "safe"
    bare = _build({"ColdResistOverCap": 2})
    curse = _only("Players are periodically Cursed with Elemental Weakness", bare)
    assert (curse["level"], curse["vars"]["n"]) == ("danger", 2)


def test_extra_chaos_damage_depends_on_the_build():
    line = "Monsters deal 24% of Damage as Extra Chaos"
    assert _only(line, _build({"ChaosResist": -20}))["level"] == "danger"
    assert _only(line, _build({"ChaosResist": 75}))["level"] == "caution"
    immune = _only(line, _build({"ChaosResist": 0, "Life": 1}, keystones=["Chaos Inoculation"]))
    assert (immune["level"], immune["reason"]) == ("safe", "ci_immune")


def test_small_extra_damage_is_harmless_with_capped_resistance():
    assert _only("Monsters deal 5% of Damage as Extra Fire", _build())["level"] == "safe"


def test_armour_break_depends_on_armour():
    line = "Monsters Break Armour equal to 40% of Physical Damage dealt"
    assert _only(line, _build({"PhysicalDamageReduction": 55}))["level"] == "danger"
    assert _only(line, _build({"PhysicalDamageReduction": 3}))["level"] == "safe"


def test_critical_damage_mod_depends_on_crit():
    line = "Monsters take 30% reduced Extra Damage from Critical Hits"
    crit = _only(line, _build({"CritChance": 70, "CritMultiplier": 4}))
    assert (crit["level"], crit["vars"]["pct"]) == ("caution", 20)
    assert _only(line, _build())["level"] == "safe"


def test_accuracy_depends_on_evasion():
    line = "Monsters have 45% increased Accuracy Rating"
    assert _only(line, _build({"EvadeChance": 60}))["level"] == "caution"
    assert _only(line, _build())["level"] == "safe"


def test_weaker_curses_depend_on_a_curse_also_one_socketed_in_blasphemy():
    line = "45% less effect of Curses on Monsters"
    blasphemy = {"name": "Blasphemy", "level": 19, "supports": [{"name": "Despair", "level": 18}]}
    cursed = _only(line, _build(skills=[blasphemy]))
    assert (cursed["level"], cursed["vars"]["names"]) == ("caution", ["Despair"])
    assert _only(line, _build())["level"] == "safe"


@pytest.mark.parametrize("gem_level, warned", [(17, True), (18, False)])
def test_low_curse_gem_cannot_curse_the_monsters_of_the_map(gem_level, warned):
    build = _build(skills=[{"name": "Enfeeble", "level": gem_level, "supports": []}])
    issues = check_endgame_item(_waystone(), build)["endgame"]["issues"]
    assert ([i["vars"]["max"] for i in issues if i["reason"] == "curse_level"] == [78]) is warned


def test_charms_cover_ailments():
    line = "Monster have 120% increased Elemental Ailment Application"
    covered = _build(charms=["Thawing Charm", "Dousing Charm", "Grounding Charm"])
    assert _only(line, covered)["level"] == "safe"
    partly = _only(line, _build(charms=["Thawing Charm"]))
    assert (partly["level"], partly["vars"]["ailments"]) == ("caution", ["ignite", "shock"])


def test_reward_lines_are_no_danger():
    report = check_endgame_item(
        _waystone("16% more Rarity of Items found in this Area", "20% more Waystones found in Area", "10% more Pack size"), _build()
    )["endgame"]
    assert {m["level"] for m in report["mods"]} == {"reward"}
    assert report["verdict"] == "safe"


def test_unknown_mod_is_never_called_safe():
    report = check_endgame_item(_waystone("Monsters sing 3 sad songs"), _build())["endgame"]
    assert report["mods"][0]["level"] == "unknown"
    assert report["verdict"] == "unknown"


def test_unidentified_is_never_safe_and_a_normal_waystone_is():
    assert check_endgame_item(_waystone(status="Unidentified"), _build())["endgame"]["verdict"] == "unidentified"
    assert check_endgame_item(_waystone(rarity="Normal"), _build())["endgame"]["verdict"] == "safe"


def test_mod_of_two_lines_is_one_mod():
    report = check_endgame_item(
        _waystone("Players are Marked for Death for 10 seconds", "after killing a Rare or Unique monster"), _build()
    )["endgame"]
    assert [m["level"] for m in report["mods"]] == ["caution"]


def test_no_build_still_judges_and_never_says_safe():
    report = check_endgame_item(_waystone("Monsters take 30% reduced Extra Damage from Critical Hits"), None)["endgame"]
    assert report["has_build"] is False
    assert report["mods"][0]["reason"] == "depends"
    assert report["verdict"] == "caution"
    assert check_endgame_item(_waystone("-8% maximum Player Resistances"), {"variants": []})["endgame"]["verdict"] == "danger"


def test_no_build_and_nothing_found_is_not_called_safe():
    assert check_endgame_item(_waystone(rarity="Normal"), None)["endgame"]["verdict"] == "info"


REAL_MODS = """Monsters deal 22% of Damage as Extra Lightning
24% increased Monster Damage
Monsters have 15% increased Attack, Cast and Movement Speed
Monsters have 280% increased Critical Hit Chance
Monsters have +28% Critical Damage Bonus
28% more Monster Life
+38% Monster Elemental Resistances
Monsters are Armoured
Monsters are Evasive
Monsters gain 20% of maximum Life as Extra maximum Energy Shield
Monsters have 38% chance to Poison on Hit
Monsters have 22% chance to inflict Bleeding on Hit
Monsters have 75% increased Ailment Threshold
Monsters have 75% increased Stun Threshold
Monsters have 105% increased Stun Buildup
Monsters fire 3 additional Projectiles
Monsters have 50% increased Area of Effect
Players are periodically Cursed with Enfeeble
Players are periodically Cursed with Temporal Chains
Area has patches of Mana Siphoning Ground
Players gain 32% reduced Flask Charges
Players have 38% less Recovery Rate of Life and Energy Shield
Players have 28% less Cooldown Recovery Rate
Players and their Minions deal no damage for 3 out of every 10 seconds
Players have 3% less Movement and Skill Speed for each time they've used a Skill Recently
Monsters inflict 1 Grasping Vine on Hit
Natural Rare Monsters in Area Eat the Souls of slain Monsters in their Presence
Area is overrun by the Abyssal
Rare Monsters have 1 additional Modifier
Players in Area are 30% Delirious
25% more Magic and Rare Monsters
Rare Monsters have 25% more chance of Monster Modifiers""".splitlines()


@pytest.mark.parametrize("line", REAL_MODS)
def test_every_real_mod_is_recognised(line):
    assert _only(line, _build())["level"] != "unknown"


def _turkish_waystone(*mods: str) -> str:
    return "\n--------\n".join([
        "Eşya Sınıfı: Yoltaşı\nNadirlik: Nadir\nKorku Rotası\nYoltaşı (Kademe 15)",
        "Yoltaşı Kademesi: 15\nBilinmeyen Etiket: 0",
        "Eşya Seviyesi: 80",
        "\n".join(mods),
        "Bir harita cihazında kullanılır.",
    ])


def test_turkish_lines_use_the_game_text_and_english_lines_stay_english():
    text = _turkish_waystone(
        "Oyuncular Elemental Zayıflık ile lanetlenir", "%-8 maksimum oyuncu dirençleri", "Monsters fire 2 additional Projectiles",
        "Tablonun bilmediği 7 satır",
    )
    report = check_endgame_item(text, _build())["endgame"]
    assert [m["text"] for m in report["mods"]] == [
        "Players are Cursed with Elemental Weakness", "-8% maximum Player Resistances",
        "Monsters fire 2 additional Projectiles", "Tablonun bilmediği 7 satır",
    ]
    assert [m["level"] for m in report["mods"]] == ["safe", "danger", "caution", "unknown"]
    assert "Bilinmeyen Etiket: 0" in report["facts"]


def test_tablet_mods():
    text = (
        "Item Class: Tablet\nRarity: Magic\nBreach Tablet of Swarms\n--------\nItem Level: 80\n--------\n"
        "Adds an Otherworldy Breach to a Map\n10 uses remaining\n--------\n"
        "7% increased Pack Size in Map\nUnique Monsters have 1 additional Rare Modifier\n"
        "Delirium Fog in Map applies 20% increased Deliriousness to Players"
    )
    report = check_endgame_item(text, _build())["endgame"]
    assert report["kind"] == "tablet"
    assert [m["level"] for m in report["mods"]] == ["reward", "caution", "caution"]
    assert "Adds an Otherworldy Breach to a Map" in report["facts"]


def test_relic_that_breaks_the_build():
    text = (
        "Item Class: Relics\nRarity: Unique\nThe Peacemaker's Draught\nAmphora Relic\n--------\nItem Level: 80\n--------\n"
        "Zarokh, the Temporal drops 1 additional Barya\nYour Armour, Evasion and Energy Shield are zero\n"
        "This item is destroyed when applied to a Trial"
    )
    report = check_endgame_item(text, _build())["endgame"]
    assert (report["kind"], [m["level"] for m in report["mods"]]) == ("relic", ["reward", "danger", "caution"])


def test_trial_keys_warn_about_the_build():
    barya = "Item Class: Trial Coins\nRarity: Currency\nDjinn Barya\n--------\nArea Level: 75\nNumber of Trials: 3\n--------\nItem Level: 75"
    report = check_endgame_item(barya, _build({"Ward": 400}))["endgame"]
    assert (report["kind"], report["area_level"]) == ("sekhemas", 75)
    assert [i["reason"] for i in report["issues"]] == ["ward_honour"]
    chaos = "Item Class: Inscribed Ultimatum\nRarity: Currency\nInscribed Ultimatum\n--------\nArea Level: 80\nNumber of Trials: 10"
    report = check_endgame_item(chaos, _build())["endgame"]
    assert (report["kind"], report["verdict"]) == ("chaos_trial", "info")


@pytest.mark.parametrize("item_class, name, boss", [
    ("Pinnacle Keys", "Ancient Crisis Fragment", "The Arbiter of Ash"),
    ("Pinnacle Keys", "Origin Core", "The Arbiter of Divinity"),
    ("Map Fragments", "Kulemak's Invitation", "Vessel of Kulemak"),
    ("Pinnacle Keys", "Primary Calamity Fragment", None),
])
def test_boss_keys_name_the_boss_only_when_known(item_class, name, boss):
    text = f"Item Class: {item_class}\nRarity: Currency\n{name}\n--------\nStack Size: 1/10\n--------\nBring to the gate."
    report = check_endgame_item(text, _build({"FireResist": 60, "FireResistOverCap": 0}))["endgame"]
    assert (report["kind"], report.get("boss")) == ("key", boss)
    assert report["issues"][0]["reason"] == "res_low"
    assert report["mods"] == []


def test_logbook():
    text = "Item Class: Expedition Logbook\nRarity: Currency\nExpedition Logbook\n--------\nStack Size: 1/10\n--------\nReveals an Ocean Biome on the Atlas"
    assert check_endgame_item(text, _build())["endgame"]["kind"] == "logbook"


def test_profile_of_a_web_build_is_none():
    assert build_profile(None) is None
    assert build_profile({"variants": [{"items": []}]}) is None


# -- the server --------------------------------------------------------------------------------


@pytest.fixture
def no_engine_no_ai(monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("an endgame item must not reach PoB2 or the AI CLI")

    monkeypatch.setattr(main.pob_engine, "compare_item", fail)
    monkeypatch.setattr(main.pob_engine, "item_mods", fail)
    monkeypatch.setattr(main, "_translate_item_shared", fail)


def test_ctrl_c_answers_without_pob2_or_ai(no_engine_no_ai):
    res = TestClient(app).post(
        "/api/overlay/compare-item", json={"raw_text": _turkish_waystone("Tablonun bilmediği 7 satır"), "without_build": True}
    )
    assert res.status_code == 200
    comparison = res.json()["comparison"]
    assert comparison["endgame"]["verdict"] == "unknown"
    assert "character_pending" not in comparison


def test_pasted_waystone_gets_a_chat_card_and_reaches_the_prompt(no_engine_no_ai):
    cards = asyncio.run(main._judge_items_for_chat([_turkish_waystone("%-8 maksimum oyuncu dirençleri")]))
    assert len(cards) == 1
    block = _format_comparison_cards(cards)
    assert "ENDGAME" in block and "-8% maximum Player Resistances" in block


def test_overlay_ask_ai_uses_the_endgame_block():
    comparison = check_endgame_item(_waystone("-8% maximum Player Resistances"), _build())
    block = _format_overlay_compare_block([{"data": {"source": "overlay_compare", **comparison}}])
    assert "ENDGAME" in block and "SWAP" not in block


@pytest.mark.parametrize(("name", "branch"), [
    ("Ornate Wombgift", "amulet"), ("Signet Wombgift", "ring"), ("Banded Wombgift", "belt"),
    ("Lavish Wombgift", "currency"), ("Revelatory Wombgift", "breachstone"),
])
def test_a_wombgift_says_what_it_grows_into(name, branch):
    text = f"Item Class: Stackable Currency\nRarity: Currency\n{name}\n--------\nStack Size: 1/10\n--------\nSome text"
    report = check_endgame_item(text, _build())["endgame"]
    assert (report["kind"], report["verdict"]) == ("wombgift", "info")
    assert report["note"] == {"reason": f"grows_{branch}", "vars": {}} and not report["issues"]


@pytest.mark.parametrize("name", ["Diluted Liquid Ire", "Liquid Paranoia", "Concentrated Liquid Isolation"])
def test_a_liquid_emotion_points_to_the_amulet(name):
    text = f"Item Class: Stackable Currency\nRarity: Currency\n{name}\n--------\nStack Size: 3/10\n--------\nSome text"
    report = check_endgame_item(text, None)["endgame"]
    assert report["kind"] == "emotion" and report["note"]["reason"] == "instils"


def test_ancient_emotions_and_other_currency_are_not_for_amulets():
    for name in ("Ancient Liquid Paranoia", "Liquid Verisium", "Chaos Orb"):
        assert check_endgame_item(f"Item Class: Stackable Currency\nRarity: Currency\n{name}\n--------\nStack Size: 3/10", None) is None


@pytest.mark.parametrize(("name", "kind"), [("Sıvı Paranoya", "emotion"), ("Bezemeli Rahim Armağanı", "wombgift")])
def test_turkish_copies_of_things_to_use_are_known(name, kind):
    text = f"Eşya Sınıfı: Biriktirilebilir Para\nNadirlik: Para Birimi\n{name}\n--------\nİstif Boyutu: 1/10\n--------\nBir metin"
    assert check_endgame_item(text, None)["endgame"]["kind"] == kind


def test_a_waystone_comes_with_the_stash_search_in_the_language_of_the_copy():
    from app.waystone_search import waystone_search

    turkish = "Eşya Sınıfı: Yoltaşı\nNadirlik: Büyülü\nYoltaşı (Kademe 15)\n--------\nYoltaşı Kademesi: 15"
    english = "Item Class: Waystones\nRarity: Magic\nWaystone (Tier 15)\n--------\nItem Level: 80\n--------\nMonsters are Armoured"
    build = _build()
    report = check_endgame_item(english, build)["endgame"]
    assert report["stash_search"]["danger"] == waystone_search(build_profile(build))["danger"]["search"]
    assert "stash_search" not in check_endgame_item(english, None)["endgame"]
    assert check_endgame_item(turkish, build)["endgame"]["stash_search"]["danger"] == waystone_search(build_profile(build), "tr")["danger"]["search"]


HITS = {f"{t}MaximumHitTaken": n for t, n in [("Physical", 1800), ("Fire", 6000), ("Cold", 6000), ("Lightning", 6000), ("Chaos", 2800)]}


def _combined(*mods: str, build: dict | None = None) -> dict | None:
    report = check_endgame_item(_waystone(*mods), build or _build(HITS))["endgame"]
    return report.get("combined")


def _hits(combined: dict) -> dict[str, tuple[int, int]]:
    return {h["type"]: (h["before"], h["after"]) for h in combined["hits"]}


def test_two_mods_that_are_fine_alone_add_up():
    # 60 spare: the curse takes 40 of it and leaves the resistance at its cap
    hits = _hits(_combined("24% increased Monster Damage", "Players are periodically Cursed with Elemental Weakness", "20% increased Monster Damage"))
    assert hits["fire"] == (6000, round(6000 / 1.44))
    assert hits["physical"] == (1800, 1250)


def test_lower_cap_and_penetration_multiply_with_more_damage():
    combined = _combined(
        "-10% maximum Player Resistances", "Monster Damage Penetrates 16% Elemental Resistances", "25% increased Monster Damage"
    )
    # 75 -> 65 -> 49: 51 gets through instead of 25
    assert _hits(combined)["fire"] == (6000, round(6000 / (51 / 25 * 1.25)))
    assert _hits(combined)["physical"] == (1800, 1440)
    assert combined["mods"] == 3


def test_extra_damage_goes_through_its_own_lowered_resistance():
    hits = _hits(_combined("Monsters deal 20% of Damage as Extra Fire", "-10% maximum Player Resistances"))
    # 5% armour: 95 of a physical hit gets through, plus 20% of it as fire at 65%
    assert hits["physical"] == (1800, round(1800 / ((95 + 20 * 0.35) / 95)))


def test_the_curse_uses_up_the_spare_resistance_first():
    build = _build({**HITS, "FireResistOverCap": 10})
    hits = _hits(_combined("Players are periodically Cursed with Elemental Weakness", "10% increased Monster Damage", build=build))
    assert hits["fire"] == (6000, round(6000 / (55 / 25 * 1.1)))
    assert hits["cold"] == (6000, round(6000 / 1.1))


def test_mods_that_only_need_care_can_be_deadly_together():
    mods = ("24% increased Monster Damage", "Monsters deal 24% of Damage as Extra Fire", "Monsters deal 24% of Damage as Extra Cold",
            "Monsters deal 15% of Damage as Extra Chaos")
    report = check_endgame_item(_waystone(*mods), _build(HITS))["endgame"]
    assert "danger" not in {m["level"] for m in report["mods"]}
    assert report["combined"]["level"] == "danger" and report["verdict"] == "danger"


def test_one_mod_or_no_effect_has_nothing_to_add_up():
    assert _combined("24% increased Monster Damage", "Monsters are Evasive") is None
    immune = _build(HITS, keystones=["Chaos Inoculation"])
    assert _combined("24% increased Monster Damage", "Monsters deal 24% of Damage as Extra Chaos", build=immune) is None
    assert "chaos" not in _hits(_combined("24% increased Monster Damage", "-10% maximum Player Resistances", build=immune))


def test_without_hit_numbers_nothing_is_added_up():
    mods = ("24% increased Monster Damage", "-10% maximum Player Resistances")
    assert "combined" not in check_endgame_item(_waystone(*mods), None)["endgame"]
    assert _combined(*mods, build=_build()) is None


def test_the_type_that_loses_the_most_is_named_even_when_physical_does_not_change():
    build = _build({**HITS, "ColdResistOverCap": 0})
    combined = _combined(
        "Players are periodically Cursed with Elemental Weakness", "Monster Damage Penetrates 16% Elemental Resistances", build=build
    )
    assert _hits(combined)["physical"] == (1800, 1800)
    # 75 -> 35 -> 19: 81 gets through instead of 25
    assert (combined["type"], combined["pct"], combined["level"]) == ("cold", 69, "danger")


def test_the_monster_level_the_item_prints_is_not_shown_twice():
    # Waystones print "Monster Level: 78" themselves; the card writes the level on its own line
    text = "\n--------\n".join([
        "Item Class: Waystones\nRarity: Rare\nDesolate Crosscut\nWaystone (Tier 14)",
        "Monster Level: 78\nRevives Available: 0",
        "Item Level: 82",
        "Monsters are Evasive",
    ])
    report = check_endgame_item(text, None)["endgame"]
    assert report["area_level"] == 78
    assert report["facts"] == ["Revives Available: 0"]
