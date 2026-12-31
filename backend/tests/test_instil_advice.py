"""Which notable to instil into the amulet, measured in PoB2."""

import pytest

from app.instil_advice import instil_advice
from app.pob_engine import PobEngine, find_pob2_install


def _node(name, dps, ehp=500, recipe=("Ire", "Guilt", "Greed"), lines=("x",), **extra):
    return {"name": name, "recipe": list(recipe), "lines": list(lines), "stats": {"DPS": dps, "TotalEHP": ehp, "Str": 10, "ReqStr": 5}, **extra}


class FakeEngine:
    def __init__(self, nodes=None, **amulet):
        self.nodes = nodes if nodes is not None else [
            _node("Big", 1300, recipe=("Isolation", "Fear", "Ire")), _node("Cheap", 1200), _node("Wall", 1000, 700),
            _node("Rare Only", 1500, lines=("40% increased Damage against Rare or Unique Enemies",)),
            _node("Nothing", 1000), _node("Odd", 1000, not_calculated=["Does something new"]),
        ]
        self.amulet = {"item": "Gold Amulet", "instilled": ["Old One"], **amulet}

    def try_instils(self, _xml, _budget):
        base = {"DPS": 1100, "TotalEHP": 500, "Str": 10, "ReqStr": 5}
        return {"amulet": self.amulet, "base": base, "bare": {**base, "DPS": 1000}, "nodes": self.nodes}


def test_best_notables_are_compared_with_what_is_instilled_now():
    out = instil_advice("<x/>", FakeEngine())
    assert out["now"]["instilled"] == ["Old One"] and out["now"]["dps_percent_of_it"] == 10.0
    best = out["for_damage"][0]
    assert (best["name"], best["dps_percent"]) == ("Big", 18.2)
    assert best["emotions"] == ["Concentrated Liquid Isolation", "Concentrated Liquid Fear", "Diluted Liquid Ire"]
    assert out["for_damage"][-1]["name"] == "Rare Only" and out["for_damage"][-1]["conditional"]
    assert out["for_survival"][0]["name"] == "Wall"


def test_a_notable_that_needs_a_marked_enemy_comes_after_the_steady_ones():
    nodes = [_node("Mark", 1400, lines=("Enemies you Mark take 10% increased Damage",)), _node("Steady", 1200)]
    rows = instil_advice("<x/>", FakeEngine(nodes))["for_damage"]
    assert [(r["name"], r.get("conditional")) for r in rows] == [("Steady", None), ("Mark", True)]


def test_the_best_one_without_expensive_emotions_is_named_too():
    assert instil_advice("<x/>", FakeEngine())["for_damage_with_common_emotions"][0]["name"] == "Cheap"


def test_only_what_the_owned_emotions_make():
    out = instil_advice("<x/>", FakeEngine(), have=["Diluted Liquid Ire", "guilt", "Liquid Greed"])
    names = {r["name"] for r in out["for_damage"]}
    assert "Cheap" in names and "Big" not in names
    assert instil_advice("<x/>", FakeEngine(), have=["fishing"])["error"] == "unknown_emotion"


def test_an_emotion_owned_once_is_not_used_twice():
    nodes = [_node("Twice", 1500, recipe=("Ire", "Ire", "Guilt"))]
    assert not instil_advice("<x/>", FakeEngine(nodes), have=["Ire", "Guilt"])["for_damage"]
    assert instil_advice("<x/>", FakeEngine(nodes), have=["Ire", "Ire", "Guilt"])["for_damage"]


def test_a_named_notable_is_answered_even_when_it_gains_nothing():
    out = instil_advice("<x/>", FakeEngine(), names=["nothing", "Odd", "Missing"])
    assert [r["name"] for r in out["asked"]] == ["Nothing", "Odd"] and out["asked"][1]["not_calculated"]
    assert out["not_found"] == ["Missing"]


def test_locked_or_missing_amulet_is_said():
    assert "Corrupted" in instil_advice("<x/>", FakeEngine(locked=True))["amulet_note"]
    assert instil_advice("<x/>", FakeEngine(item=None))["amulet_note"]


def _bow_build(amulet_line=""):
    enchant = f"{{enchant}}{amulet_line}\n" if amulet_line else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<PathOfBuilding2>'
        '<Build level="50" className="Ranger" ascendClassName="None" targetVersion="0_1" mainSocketGroup="1"/>'
        '<Items activeItemSet="1"><Item id="1">Rarity: RARE\nTest Bow\nShortbow\nImplicits: 0\nAdds 10 to 20 Physical Damage</Item>'
        f'<Item id="2">Rarity: RARE\nTest Charm\nGold Amulet\nImplicits: {1 if amulet_line else 0}\n{enchant}+50 to maximum Life</Item>'
        '<ItemSet id="1"><Slot name="Weapon 1" itemId="1"/><Slot name="Amulet" itemId="2"/></ItemSet></Items>'
        '<Skills activeSkillSet="1"><SkillSet id="1"><Skill enabled="true" mainActiveSkill="1">'
        '<Gem enabled="true" level="5" quality="0" nameSpec="Lightning Arrow"/></Skill></SkillSet></Skills><Tree/><Config/></PathOfBuilding2>'
    )


@pytest.mark.skipif(find_pob2_install() is None, reason="Path of Building 2 is not installed")
def test_real_pob2_gives_the_same_number_as_an_amulet_that_has_the_notable():
    engine = PobEngine()
    try:
        out = engine.try_instils(_bow_build(), 60)
        assert out["amulet"]["instilled"] == [] and len(out["nodes"]) > 500
        assert out["base"] == out["bare"]
        best = max((n for n in out["nodes"] if n["stats"]), key=lambda n: n["stats"]["DPS"])
        assert best["stats"]["DPS"] > out["bare"]["DPS"] > 0 and len(best["recipe"]) == 3

        worn = engine.try_instils(_bow_build(f"Allocates {best['name']}"), 60)
        assert worn["amulet"]["instilled"] == [best["name"]]
        assert worn["base"]["DPS"] == pytest.approx(best["stats"]["DPS"])
        assert worn["bare"]["DPS"] == pytest.approx(out["bare"]["DPS"])
    finally:
        engine.shutdown()
