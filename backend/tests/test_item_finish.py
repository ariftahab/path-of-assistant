"""A pasted item is also measured with full quality and filled sockets, and extra projectiles are explained, not guessed."""

import asyncio

import pytest

from app import agent
from app import main as main_mod
from app.item_finish import finish_item
from app.item_trial import try_item
from app.pob_engine import PobEngine, find_pob2_install
from app.sessions import SessionStore

GAIN = {"Storm Rune": 50, "Greater Storm Rune": 80, "Iron Rune": 40, "Body Rune": 0, "Hunt Rune": 500, "High Rune": 500, "One Rune": 500}
PROJECTILE_MOD = "Bow Attacks have +82% Surpassing chance to fire an additional Projectile"


def _option(name, **extra):
    return {"name": name, "type": "Rune", "lines": [f"{GAIN[name]} more"], "level": 1, **extra}


class FakeEngine:
    def __init__(self, **info):
        self.info = {
            "quality": 0, "max_quality": 20, "runes": [], "sockets": 2, "sockets_now": 2, "level": 60, "dps_stat": "CombinedDPS",
            "base": {"CombinedDPS": 1000, "TotalEHP": 500},
            "options": [
                _option("Storm Rune"), _option("Greater Storm Rune"), _option("Iron Rune"), _option("Body Rune"),
                {**_option("Hunt Rune"), "lines": ["500% more against Rare Enemies"]}, _option("High Rune", level=90), _option("One Rune", limit=1),
            ], **info,
        }
        self.tried = []

    def finish_info(self, _xml, _text, _slot):
        return self.info

    def try_finished(self, _xml, _text, _slot, variants, _budget, barrage=False):
        self.tried += variants
        out = []
        for v in variants:
            dps = 800 + 5 * v["quality"] + sum(GAIN.get(r, 0) for r in v["runes"])
            out.append({"CombinedDPS": dps, "TotalEHP": 500 + 20 * v["runes"].count("Body Rune"), **({"without_barrage": dps / 2} if barrage else {})})
        return out


def test_quality_and_runes_are_measured_against_the_worn_item():
    out = finish_item("<x/>", FakeEngine(), "bow", "Weapon 1")
    assert out["missing"] == {"quality": "0 of 20", "empty_sockets": 2}
    rows = {r["with"]: r for r in out["results"]}
    assert rows["20% quality"]["dps_after"] == 900 and rows["20% quality"]["dps_pct"] == -10.0
    assert rows["20% quality"]["dps_after_without_barrage"] == 450
    assert rows["20% quality + common runes for damage"]["runes"] == ["Storm Rune", "Storm Rune"]
    best = rows["20% quality + best runes for damage"]
    assert best["runes"] == ["Greater Storm Rune", "Greater Storm Rune"] and best["dps_pct"] == 6.0
    assert rows["20% quality + common runes for survival"]["runes"] == ["Body Rune", "Body Rune"]


def test_sockets_an_orb_could_add_are_not_called_empty_sockets():
    assert finish_item("<x/>", FakeEngine(sockets_now=0), "bow", "Weapon 1")["missing"] == {"quality": "0 of 20", "sockets_it_does_not_have_yet": 2}
    one = finish_item("<x/>", FakeEngine(sockets_now=1, runes=["Iron Rune"]), "bow", "Weapon 1")
    assert one["missing"] == {"quality": "0 of 20", "sockets_it_does_not_have_yet": 1}


def test_runes_already_in_the_item_stay():
    out = finish_item("<x/>", FakeEngine(quality=20, runes=["Iron Rune", "None"]), "bow", "Weapon 1")
    assert out["missing"] == {"empty_sockets": 1}
    assert all(r["runes"][0] == "Iron Rune" for r in out["results"])


@pytest.mark.parametrize("info", [{"locked": True}, {"quality": 20, "sockets": 0}, {"max_quality": 0, "sockets": 0}])
def test_nothing_to_finish(info):
    engine = FakeEngine(**info)
    assert finish_item("<x/>", engine, "bow", "Weapon 1") is None and not engine.tried


def test_the_chat_gets_the_finished_item(monkeypatch):
    comparison = {"matched_slot": "mainHand", "matched_slot_label": "Main Hand", "candidate": {"name": "B"}, "equipped": {},
                  "deltas": {"character": {"dps_after": 1, "unsupported": [PROJECTILE_MOD]}}, "finished": {"results": [{"with": "20% quality"}]}}
    block = agent._format_comparison_cards([{"raw_text": "x", "comparison": comparison}])
    assert '"finished"' in block and "never estimate quality or runes" in block
    assert agent._PROJECTILE_NOTE in block
    plain = {**comparison, "deltas": {"character": {"dps_after": 1, "unsupported": []}}}
    assert agent._PROJECTILE_NOTE not in agent._format_comparison_cards([{"raw_text": "x", "comparison": plain}])


def test_a_question_from_the_overlay_gets_it_too(monkeypatch):
    candidate = {"name": "B"}
    monkeypatch.setattr(main_mod.overlay_hub, "latest_comparison", {"candidate": candidate, "deltas": {"character": {"pob_slot": "Weapon 1"}}})
    monkeypatch.setattr(main_mod.overlay_hub, "latest_comparison_meta", {"session_id": "s", "pob_text": "bow"})
    monkeypatch.setattr(main_mod, "read_build_xml", lambda _b: "<x/>")
    monkeypatch.setattr(main_mod, "finish_item", lambda *a: {"results": [a[2:]]})
    element = {"kind": "item", "name": "B", "data": {"source": "overlay_compare", "candidate": candidate}}
    out = asyncio.run(main_mod._with_finished_overlay_item([element], "s", {"x": 1}))
    assert out[0]["data"]["finished"] == {"results": [("bow", "Weapon 1")]} and "finished" not in element["data"]
    # Another chat's item, or an older card: nothing is mixed up
    assert asyncio.run(main_mod._with_finished_overlay_item([element], "other", {"x": 1})) == [element]
    older = {**element, "data": {**element["data"], "candidate": {"name": "C"}}}
    assert asyncio.run(main_mod._with_finished_overlay_item([older], "s", {"x": 1})) == [older]


def test_the_chat_learns_what_fractured_means(tmp_path, monkeypatch):
    """It warned against using a Whetstone twice "because the item is fractured"."""
    store = SessionStore(db_path=tmp_path / "s.db")
    monkeypatch.setattr(main_mod, "session_store", store)
    monkeypatch.setattr(main_mod, "read_build_xml", lambda _b: "<x/>")
    monkeypatch.setattr(main_mod.pob_engine, "available", lambda: True)
    monkeypatch.setattr(main_mod.pob_engine, "compare_item", lambda _xml, _text: {
        "ok": True, "dps_stat": "CombinedDPS", "base": {"CombinedDPS": 100}, "slots": [{"slot": "Weapon 1", "stats": {"CombinedDPS": 90}}]})
    monkeypatch.setattr(main_mod, "finish_item", lambda *_a: None)
    build = {"title": "D", "url": "pob2-local://x", "variants": [{"items": [{"slot": "mainHand", "name": "Old Bow"}]}]}
    sid = store.create_session(loaded_build=build)["id"]
    plain = "Item Class: Bows\nRarity: Rare\nMisery Thirst\nHeavy Bow\n--------\nItem Level: 64\n--------\n63% increased Physical Damage"
    locked = plain.replace("63%", '{ Fractured Prefix Modifier "Serrated" (Tier: 7) }\n63(50-64)%') + '\n{ Suffix Modifier "of the Panther" (Tier: 9) }\n+5 to Dexterity'
    for text, fractured in ((plain, False), (locked + "\n--------\nFractured Item", True)):
        block = agent._format_comparison_cards(asyncio.run(main_mod._compare_items_for_chat(sid, [text])))
        assert (agent._FRACTURED_NOTE in block) is fractured and ('"fractured": [\n      "63% increased Physical Damage"\n' in block) is fractured


def test_extra_projectiles_are_explained_not_estimated():
    assert "only one of them can hit the same target" in agent._PROJECTILE_NOTE
    assert "only one of them can hit the same target" in agent.BASE_SYSTEM_PROMPT


XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<PathOfBuilding2>'
    '<Build level="65" className="Ranger" ascendClassName="None" targetVersion="0_1" mainSocketGroup="1"/>'
    '<Items activeItemSet="1"><Item id="1">Rarity: RARE\nTest Bow\nShortbow\nImplicits: 0\nAdds 10 to 20 Physical Damage</Item>'
    '<ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet></Items><Skills activeSkillSet="1"><SkillSet id="1">'
    '<Skill enabled="true" mainActiveSkill="1"><Gem enabled="true" level="5" quality="0" nameSpec="Lightning Arrow"/></Skill>'
    "</SkillSet></Skills><Tree/><Config/></PathOfBuilding2>"
)
BOW = "Rarity: RARE\nMisery Thirst\nHeavy Bow\nImplicits: 0\n63% increased Physical Damage\n" + PROJECTILE_MOD


@pytest.mark.skipif(find_pob2_install() is None, reason="Path of Building 2 is not installed")
def test_real_pob2_finishes_a_bow():
    engine = PobEngine()
    try:
        out = finish_item(XML, engine, BOW, "Weapon 1")
        # The pasted bow has no "Sockets:" line: both would have to be added first
        assert out["missing"] == {"quality": "0 of 20", "sockets_it_does_not_have_yet": 2}
        rows = {r["with"]: r for r in out["results"]}
        # The same numbers as naming quality and rune mods by hand
        by_hand = try_item(XML, engine, base="Heavy Bow", mods=["63% increased Physical Damage"], slot="Weapon 1", quality=20)
        assert rows["20% quality"]["dps_after"] == pytest.approx(by_hand["results"][0]["dps_after"], abs=0.2)
        common = rows["20% quality + common runes for damage"]
        assert len(common["runes"]) == 2 and common["dps_after"] > rows["20% quality"]["dps_after"]
        corrupted = finish_item(XML, engine, BOW + "\nCorrupted", "Weapon 1")
        assert corrupted is None
        ring = finish_item(XML, engine, "Rarity: RARE\nTest Loop\nIron Ring\nImplicits: 0\n+50 to maximum Life", "Ring 1")
        assert ring is None
    finally:
        engine.shutdown()
