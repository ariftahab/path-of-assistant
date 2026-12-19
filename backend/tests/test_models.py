"""Tests for /api/models and the saved agy model."""

import subprocess

from fastapi.testclient import TestClient

from app import agent
from app import main as main_mod
from app.config import Settings


def test_parse_agy_models_output_dedupes_and_skips_noise():
    raw = (
        "header line without tab\n"
        "gemini-2.5-pro\tGemini 2.5 Pro\n"
        "gemini-2.5-pro\tDuplicate\n"
        "claude-sonnet-4\t\n"
    )
    assert agent._parse_agy_models_output(raw) == [
        {"id": "gemini-2.5-pro", "label": "Gemini 2.5 Pro"},
        {"id": "claude-sonnet-4", "label": "claude-sonnet-4"},
    ]


def test_list_agy_models_uses_cli_output(monkeypatch):
    agent._agy_models_cache = None
    monkeypatch.setattr(agent.shutil, "which", lambda _name: "agy")
    monkeypatch.setattr(
        agent.subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            ["agy", "models"], 0, stdout="model-a\tModel A\nmodel-b\tModel B\n", stderr=""
        ),
    )
    assert agent.list_agy_models() == [
        {"id": "model-a", "label": "Model A"},
        {"id": "model-b", "label": "Model B"},
    ]
    agent._agy_models_cache = None


def test_selected_model_applies_to_agy_only_as_main_or_fallback(monkeypatch):
    monkeypatch.setattr(agent.shutil, "which", lambda name: name)
    for main, fallback in (("agy", "claude"), ("claude", "agy")):
        chosen = Settings(
            _env_file=None, cli_provider=main, cli_fallback_provider=fallback, agy_selected_model="custom-model"
        )
        monkeypatch.setattr(agent, "get_settings", lambda chosen=chosen: chosen)
        attempts, _ = agent._plan_cli_attempts("hello", "auto", "full")
        by_cli = {a["provider"]: a for a in attempts}
        assert [a["provider"] for a in attempts] == [main, fallback]
        assert by_cli["agy"]["model"] == "custom-model" and by_cli["agy"]["route_reason"] == "Manual"
        assert by_cli["claude"]["model"] == "opus"


def test_models_endpoint_lists_models_only_while_agy_is_used(monkeypatch):
    models = [{"id": "model-a", "label": "Model A"}]
    monkeypatch.setattr(main_mod, "list_agy_models", lambda: models)
    client = TestClient(main_mod.app)
    for main, fallback, expected in (("agy", "", models), ("claude", "agy", models), ("claude", "", [])):
        monkeypatch.setattr(main_mod.settings, "cli_provider", main)
        monkeypatch.setattr(main_mod.settings, "cli_fallback_provider", fallback)
        assert client.get("/api/models").json() == {"models": expected}
