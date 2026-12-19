import pytest


@pytest.fixture(autouse=True)
def _no_real_pob2_engine(monkeypatch):
    """Keep unit tests from booting the user's real Path of Building 2 install.

    The integration test in test_pob_engine.py builds its own PobEngine instance.
    """
    from app.pob_engine import pob_engine

    monkeypatch.setattr(pob_engine, "warm_up", lambda: None)
    monkeypatch.setattr(pob_engine, "available", lambda: True)
    monkeypatch.setattr(pob_engine, "compare_item", lambda build_xml, item_text: None)
    monkeypatch.setattr(pob_engine, "audit_items", lambda build_xml: None)
    monkeypatch.setattr(pob_engine, "try_mods", lambda build_xml, slot, variants: None)
    monkeypatch.setattr(pob_engine, "equip_item", lambda build_xml, item_text, slot: None)
