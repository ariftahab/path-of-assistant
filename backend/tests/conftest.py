import pytest


@pytest.fixture(autouse=True)
def _no_usage_in_real_db(monkeypatch):
    """Fake CLI turns must not count as requests in the user's own sessions.db."""
    from app.sessions import session_store

    monkeypatch.setattr(session_store, "record_cli_request", lambda provider, model: None)


@pytest.fixture(autouse=True)
def _no_real_shells(monkeypatch):
    """A test that starts the server must not run the user's own shell profile."""
    from app import main

    monkeypatch.setattr(main, "load_shell_dirs", lambda: None)


@pytest.fixture(autouse=True)
def _no_real_pob2_engine(monkeypatch):
    """Keep unit tests from booting the user's real Path of Building 2 install.

    The integration test in test_pob_engine.py builds its own PobEngine instance.
    """
    from app.pob_engine import pob_engine

    monkeypatch.setattr(pob_engine, "warm_up", lambda: None)
    monkeypatch.setattr(pob_engine, "available", lambda: True)
    monkeypatch.setattr(pob_engine, "compare_item", lambda build_xml, item_text: None)
    monkeypatch.setattr(pob_engine, "skill_details", lambda build_xml: None)
    monkeypatch.setattr(pob_engine, "all_gems", lambda: None)
    monkeypatch.setattr(pob_engine, "rune_slots", lambda build_xml: None)
    monkeypatch.setattr(pob_engine, "try_runes", lambda build_xml, variants, budget_s: None)
    monkeypatch.setattr(pob_engine, "try_supports", lambda build_xml, group, variants, budget_s: None)
    monkeypatch.setattr(pob_engine, "item_mods", lambda item_text: None)
    monkeypatch.setattr(pob_engine, "audit_items", lambda build_xml: None)
    monkeypatch.setattr(pob_engine, "try_mods", lambda build_xml, slot, variants: None)
    monkeypatch.setattr(pob_engine, "trade_weights", lambda build_xml, slot, stat_weights, max_level=None: None)
    monkeypatch.setattr(pob_engine, "tree_state", lambda build_xml, depth: None)
    monkeypatch.setattr(pob_engine, "try_tree", lambda build_xml, variants, budget_s, weapon_set=None: None)
    monkeypatch.setattr(pob_engine, "apply_tree", lambda build_xml, add, remove, other_sets: None)
    monkeypatch.setattr(pob_engine, "equip_item", lambda build_xml, item_text, slot: None)
    monkeypatch.setattr(pob_engine, "pick_damage_skill", lambda build_xml, prefer="": None)
    monkeypatch.setattr(pob_engine, "dps_without_barrage", lambda build_xml: None)
    monkeypatch.setattr(pob_engine, "main_skill", lambda build_xml: None)


@pytest.fixture(autouse=True)
def _no_real_league_info(monkeypatch, tmp_path):
    """Neither the league dates on this PC nor a download of them."""
    from app import league_info

    async def offline():
        raise OSError("no network in tests")

    monkeypatch.setattr(league_info, "INFO_PATH", tmp_path / "league_info.json")
    monkeypatch.setattr(league_info, "_download", offline)


@pytest.fixture(autouse=True)
def _shipped_game_data(monkeypatch):
    """Tests read the tree and weapon bases in data/, not those of the PoB2 on this PC."""
    from app import pob_data

    monkeypatch.setattr(pob_data, "find_pob2_install", lambda: None)
    monkeypatch.setattr(pob_data, "installed_pob2_stamp", lambda: "")
