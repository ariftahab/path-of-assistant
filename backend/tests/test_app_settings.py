"""The Settings dialog's saved choices, and how the price-check switch reads them."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import app_settings
from app.config import Settings
from app.tools import trade_price


@pytest.fixture
def client(monkeypatch, tmp_path):
    """An app with only the settings routes, pointed at a throwaway settings file and no .env."""
    monkeypatch.delenv(trade_price.ENABLE_ENV, raising=False)
    monkeypatch.setattr(trade_price, "ENV_FILE", tmp_path / "no.env")
    monkeypatch.setattr(trade_price, "SETTINGS_FILE", tmp_path / "data" / "app_settings.json")
    # Its own Settings, so a test's CLI choice does not leak into the other tests
    cli = Settings(_env_file=None, cli_provider="agy", cli_fallback_provider="claude")
    monkeypatch.setattr(app_settings, "get_settings", lambda: cli)
    monkeypatch.setattr("shutil.which", lambda name: None if name == "goose" else name)
    app = FastAPI()
    app.include_router(app_settings.router)
    return TestClient(app)


def test_price_check_is_off_until_switched_on_and_the_choice_is_saved(client):
    first = client.get("/api/settings").json()["trade_price_check"]
    assert first["enabled"] is False and first["source"] == "default" and first["locked"] is False
    assert "undocumented" in first["risk_note"] and "risk is yours" in first["risk_note"]

    on = client.put("/api/settings", json={"trade_price_check_enabled": True}).json()["trade_price_check"]
    assert on["enabled"] is True and on["source"] == "settings"
    # Saved to disk, so a separate process (the CLI tool, the MCP server) sees it too.
    assert json.loads(trade_price.SETTINGS_FILE.read_text(encoding="utf-8")) == {"trade_price_check_enabled": True}
    assert trade_price.price_check_enabled() is True

    off = client.put("/api/settings", json={"trade_price_check_enabled": False}).json()["trade_price_check"]
    assert off["enabled"] is False and off["source"] == "settings"
    assert trade_price.price_check_enabled() is False


def test_saved_choice_wins_over_the_env_file(client, tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("TRADE_PRICE_CHECK_ENABLED=true\n", encoding="utf-8")
    monkeypatch.setattr(trade_price, "ENV_FILE", env_file)
    assert trade_price.price_check_status() == {"enabled": True, "source": "env_file"}

    client.put("/api/settings", json={"trade_price_check_enabled": False})
    assert trade_price.price_check_status() == {"enabled": False, "source": "settings"}


def test_environment_variable_locks_the_switch(client, monkeypatch):
    monkeypatch.setenv(trade_price.ENABLE_ENV, "false")
    state = client.get("/api/settings").json()["trade_price_check"]
    assert state == {**state, "enabled": False, "source": "environment", "locked": True}

    res = client.put("/api/settings", json={"trade_price_check_enabled": True})
    assert res.status_code == 409 and trade_price.ENABLE_ENV in res.json()["detail"]
    assert not trade_price.SETTINGS_FILE.exists()


def test_saving_keeps_other_keys_and_survives_a_corrupt_file(client):
    trade_price.SETTINGS_FILE.parent.mkdir(parents=True)
    trade_price.SETTINGS_FILE.write_text('{"something_else": 1}', encoding="utf-8")
    client.put("/api/settings", json={"trade_price_check_enabled": True})
    assert json.loads(trade_price.SETTINGS_FILE.read_text(encoding="utf-8")) == {
        "something_else": 1,
        "trade_price_check_enabled": True,
    }

    trade_price.SETTINGS_FILE.write_text("{not json", encoding="utf-8")
    assert trade_price.price_check_enabled() is False
    client.put("/api/settings", json={"trade_price_check_enabled": True})
    assert trade_price.price_check_enabled() is True


def test_an_empty_patch_changes_nothing(client):
    assert client.put("/api/settings", json={}).json()["trade_price_check"]["source"] == "default"
    assert not trade_price.SETTINGS_FILE.exists()


def test_open_in_app_window_defaults_true_and_persists(client):
    assert client.get("/api/settings").json()["open_in_app_window"] is True

    off = client.put("/api/settings", json={"open_in_app_window": False}).json()
    assert off["open_in_app_window"] is False
    assert json.loads(trade_price.SETTINGS_FILE.read_text(encoding="utf-8")) == {
        "open_in_app_window": False
    }

    on = client.put("/api/settings", json={"open_in_app_window": True}).json()
    assert on["open_in_app_window"] is True


def test_cli_choice_applies_at_once_and_after_a_restart(client, monkeypatch):
    cli = client.put("/api/settings", json={"cli_provider": "codex", "cli_fallback_provider": "agy"}).json()["cli"]
    assert (cli["provider"], cli["fallback"]) == ("codex", "agy")
    assert app_settings.get_settings().cli_provider == "codex"

    restarted = Settings(_env_file=None, cli_provider="agy", cli_fallback_provider="claude")
    monkeypatch.setattr(app_settings, "get_settings", lambda: restarted)
    app_settings.apply_saved_cli_choices()
    assert (restarted.cli_provider, restarted.fallback_cli_provider()) == ("codex", "agy")


def test_choosing_the_fallback_as_main_swaps_them(client):
    cli = client.put("/api/settings", json={"cli_provider": "claude"}).json()["cli"]
    assert (cli["provider"], cli["fallback"]) == ("claude", "agy")


def test_fallback_can_be_switched_off(client):
    assert client.put("/api/settings", json={"cli_fallback_provider": ""}).json()["cli"]["fallback"] == ""


def test_bad_cli_choices_are_refused_and_not_saved(client):
    assert client.put("/api/settings", json={"cli_provider": "goose"}).status_code == 409  # not installed
    assert client.put("/api/settings", json={"cli_fallback_provider": "agy"}).status_code == 409  # same as main
    assert client.put("/api/settings", json={"cli_provider": "nope"}).status_code == 422
    assert client.put("/api/settings", json={"cli_model": {"cli": "agy", "model": "--flag"}}).status_code == 422
    assert not trade_price.SETTINGS_FILE.exists()


def _pick(client, cli, model):
    return client.put("/api/settings", json={"cli_model": {"cli": cli, "model": model}}).json()["cli"]["models"]


def test_each_cli_keeps_its_own_model_and_can_go_back_to_automatic(client):
    assert _pick(client, "agy", "m-1") == {"agy": "m-1"}
    assert _pick(client, "claude", "opus") == {"agy": "m-1", "claude": "opus"}
    assert _pick(client, "agy", "") == {"claude": "opus"}


def test_agy_model_saved_by_v1_7_is_kept_until_changed(client):
    trade_price.SETTINGS_FILE.parent.mkdir(parents=True)
    trade_price.SETTINGS_FILE.write_text('{"agy_selected_model": "old", "cli_provider": "gemini"}', encoding="utf-8")
    app_settings.apply_saved_cli_choices()
    assert app_settings.get_settings().selected_models == {"agy": "old"}
    assert app_settings.get_settings().cli_provider == "agy"  # the removed Gemini CLI is ignored
    assert _pick(client, "claude", "opus") == {"agy": "old", "claude": "opus"}
    assert _pick(client, "agy", "") == {"claude": "opus"}
