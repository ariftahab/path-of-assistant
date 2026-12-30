"""A build whose main skill deals no damage is calculated with one that does."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app import agent
from app import pob_parser as pp
from app.pob_engine import PobEngine, find_pob2_install, pob_engine


def _xml(main: int, dps: int, extra: str = "") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<PathOfBuilding2>'
        f'<Build level="20" className="Ranger" ascendClassName="None" targetVersion="0_1" mainSocketGroup="{main}">'
        f'<PlayerStat stat="CombinedDPS" value="{dps}"/><PlayerStat stat="Life" value="400"/>{extra}</Build><Items/>'
        '<Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill enabled="true"><Gem enabled="true" level="10" quality="0" nameSpec="Wind Dancer"/></Skill>'
        '<Skill enabled="true"><Gem enabled="true" level="10" quality="0" nameSpec="Spark"/></Skill>'
        '<Skill enabled="true"><Gem enabled="true" level="1" quality="0" nameSpec="Fireball"/></Skill>'
        "</SkillSet></Skills><Tree/><Config/></PathOfBuilding2>"
    )


@pytest.fixture
def picks(monkeypatch):
    """Every request for a damage skill; PoB2 answers with Spark."""
    asked: list[str] = []

    def pick(_xml_text, prefer=""):
        asked.append(prefer)
        return {"ok": True, "changed": True, "skill": "Spark", "selected": "Wind Dancer", "dps": 900, "xml": _xml(2, 900)}

    monkeypatch.setattr(pob_engine, "pick_damage_skill", pick)
    return asked


def test_a_main_skill_without_damage_is_replaced_and_named(picks):
    xml, build = pp._with_damage_skill(_xml(1, 0), "pob2-local://x", "Fireball")
    assert picks == ["Fireball"]
    assert xml == _xml(2, 900) and build["pob_stats"]["offence"]["dps"] == 900
    assert build["main_skill"] == "Spark"
    assert build["auto_main_skill"] == {"skill": "Spark", "selected": "Wind Dancer"}


def test_the_players_own_damage_skill_is_left_alone(picks):
    xml, build = pp._with_damage_skill(_xml(3, 120), "")
    assert picks == [] and xml == _xml(3, 120)
    assert build["main_skill"] == "Fireball" and "auto_main_skill" not in build


def test_an_average_hit_alone_is_no_dps(picks):
    pp._with_damage_skill(_xml(1, 0, '<PlayerStat stat="AverageDamage" value="3078"/>'), "")
    assert len(picks) == 1


@pytest.mark.parametrize("answer", [None, {"ok": True, "changed": False}, {"ok": True, "changed": True, "xml": "<broken"}])
def test_the_import_survives_when_pob2_cannot_choose(monkeypatch, answer):
    monkeypatch.setattr(pob_engine, "pick_damage_skill", lambda xml, prefer="": answer)
    xml, build = pp._with_damage_skill(_xml(1, 0), "")
    assert xml == _xml(1, 0) and build["main_skill"] == "Wind Dancer" and "auto_main_skill" not in build


def test_the_skill_used_so_far_is_read_from_older_builds_too(tmp_path):
    snapshot = tmp_path / "b.xml"
    snapshot.write_text(_xml(3, 120), encoding="utf-8")
    assert pp.main_skill_of({"pob_xml_path": str(snapshot)}) == "Fireball"
    assert pp.main_skill_of({"main_skill": "Spark"}) == "Spark"
    assert pp.main_skill_of(None) == pp.main_skill_of({"url": "https://mobalytics.gg/x"}) == ""


def test_the_model_is_told_which_skill_the_dps_is_for():
    auto = {"main_skill": "Spark", "auto_main_skill": {"skill": "Spark", "selected": "Wind Dancer"}}
    note = agent._main_skill_note(auto)[0]
    assert "Spark" in note and "Wind Dancer" in note and "no damage" in note
    assert "Fireball" in agent._main_skill_note({"main_skill": "Fireball"})[0]
    assert agent._main_skill_note({}) == []


def test_chat_takes_the_main_skill_from_the_session_not_the_tab():
    stored = {"url": "u", "pob_xml_path": "/x.xml", "main_skill": "Spark"}
    sent = {"url": "u", "main_skill": "Old", "auto_main_skill": {"skill": "Old", "selected": "Older"}}
    build = main_mod._chat_build_with_snapshot(sent, {"loaded_build": stored})
    assert build["main_skill"] == "Spark" and "auto_main_skill" not in build


def test_engine_keeps_the_loaded_build_when_the_skill_stays(monkeypatch):
    engine, sent = PobEngine(), []
    monkeypatch.setattr(engine, "available", lambda: True)
    monkeypatch.setattr(engine, "_ensure_started", lambda: None)

    def reply(payload, _timeout):
        sent.append(payload["op"])
        return {"ok": True, "changed": False}

    monkeypatch.setattr(engine, "_request", reply)
    assert engine.pick_damage_skill("<a/>")["changed"] is False
    engine.pick_damage_skill("<a/>")
    assert sent == ["load", "damage_skill", "damage_skill"]


@pytest.mark.skipif(find_pob2_install() is None, reason="Path of Building 2 is not installed")
def test_real_pob2_install_picks_a_skill_that_deals_damage():
    engine = PobEngine()
    try:
        best = engine.pick_damage_skill(_xml(1, 0))
        assert best and best["changed"], engine.last_error
        assert best["selected"] == "Wind Dancer" and best["skill"] in ("Spark", "Fireball") and best["dps"] > 0
        parsed = pp.parse_pob_xml(best["xml"])
        assert parsed["main_skill"] == best["skill"]
        assert parsed["pob_stats"]["offence"]["dps"] == pytest.approx(best["dps"], rel=0.01)
        other = "Fireball" if best["skill"] == "Spark" else "Spark"
        assert engine.pick_damage_skill(_xml(1, 0), other)["skill"] == other
        # A skill that deals damage is the player's own choice
        assert engine.pick_damage_skill(best["xml"], other)["changed"] is False
    finally:
        engine.shutdown()


def test_sync_passes_on_the_skill_used_so_far(monkeypatch):
    asked = {}

    async def importer(file_path=None, prefer_skill=""):
        asked["prefer"] = prefer_skill
        raise ValueError("stop here")

    monkeypatch.setattr(main_mod, "import_local_pob2_xml", importer)
    monkeypatch.setattr(
        main_mod.session_store, "get_session", lambda sid, **_: {"id": sid, "loaded_build": {"main_skill": "Permafrost Bolts"}}
    )
    response = TestClient(main_mod.app).post("/api/pob/sync-local", json={"session_id": "s"})
    assert response.status_code == 400 and asked == {"prefer": "Permafrost Bolts"}


def _curse_xml(active: int = 1, support: str = "Impending Doom", main: int = 1) -> str:
    """Despair whose support adds Doom Blast as the group's second skill, next to Power Siphon and Wind Dancer."""

    def gem(name: str, level: int = 15) -> str:
        return f'<Gem enabled="true" level="{level}" quality="0" nameSpec="{name}"/>'

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<PathOfBuilding2>'
        f'<Build level="80" className="Witch" ascendClassName="None" targetVersion="0_1" mainSocketGroup="{main}"/>'
        '<Items activeItemSet="1"><Item id="1">Rarity: NORMAL\nWithered Wand\n</Item>'
        '<ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet></Items>'
        '<Skills activeSkillSet="1"><SkillSet id="1">'
        f'<Skill enabled="true" mainActiveSkill="{active}" mainActiveSkillCalcs="{active}">{gem("Despair")}{gem(support, 1)}</Skill>'
        '<Skill enabled="true"><Gem enabled="true" level="15" quality="0" nameSpec="Power Siphon" skillId="PowerSiphonPlayer"/></Skill>'
        f'<Skill enabled="true">{gem("Wind Dancer")}</Skill>'
        "</SkillSet></Skills><Tree/><Config/></PathOfBuilding2>"
    )


def test_a_second_skill_of_the_group_is_named_by_pob2(monkeypatch):
    monkeypatch.setattr(pob_engine, "main_skill", lambda xml: "Doom Blast")
    _, build = pp._parse_import(_curse_xml(2), "pob2-local://x")
    assert build["main_skill"] == "Doom Blast"


def test_the_first_skill_of_a_group_needs_no_pob2_for_its_name(monkeypatch):
    asked = []
    monkeypatch.setattr(pob_engine, "main_skill", lambda xml: asked.append(xml))
    _, build = pp._parse_import(_curse_xml(1), "pob2-local://x")
    assert build["main_skill"] == "Despair" and asked == []


def test_the_gem_name_stays_when_pob2_cannot_name_the_skill(monkeypatch):
    monkeypatch.setattr(pob_engine, "main_skill", lambda xml: None)
    assert pp._parse_import(_curse_xml(2), "pob2-local://x")[1]["main_skill"] == "Despair"


def test_the_name_survives_a_change_made_in_the_app(monkeypatch):
    monkeypatch.setattr(pob_engine, "main_skill", lambda xml: "Doom Blast")

    async def no_icons(*_args, **_kwargs):
        return None

    monkeypatch.setattr(pp, "_enrich_pob_icons", no_icons)
    build = asyncio.run(pp.rebuild_build_from_xml(_curse_xml(2), {"url": "pob2-local://x"}))
    assert build["main_skill"] == "Doom Blast"


@pytest.mark.skipif(find_pob2_install() is None, reason="Path of Building 2 is not installed")
def test_real_pob2_install_finds_the_skill_a_support_adds():
    engine = PobEngine()
    try:
        for support in ("Impending Doom", "Imminent Doom"):
            best = engine.pick_damage_skill(_curse_xml(1, support))
            assert best and best["changed"], engine.last_error
            assert (best["skill"], best["selected"]) == ("Doom Blast", "Despair") and best["dps"] > 0
            assert engine.main_skill(best["xml"]) == "Doom Blast"
            # The new selection is in the build: it deals damage and is left alone from now on
            assert engine.pick_damage_skill(best["xml"])["changed"] is False
        # Power Siphon was the app's own choice before it knew Doom Blast: it must not stick
        assert engine.pick_damage_skill(_curse_xml(1), "Power Siphon")["skill"] == "Doom Blast"
        # With another skill selected, the one used before still wins
        assert engine.pick_damage_skill(_curse_xml(1, main=3), "Power Siphon")["skill"] == "Power Siphon"
        assert engine.pick_damage_skill(_curse_xml(1, main=3), "Doom Blast")["skill"] == "Doom Blast"
        assert engine.main_skill(_curse_xml(1)) == "Despair"
    finally:
        engine.shutdown()
