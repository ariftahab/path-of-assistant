"""Tests for the CLI model lists, /api/models and the model picked in Settings."""

import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from app import agent, cli_models
from app import main as main_mod
from app.config import Settings


@pytest.fixture
def cli(monkeypatch):
    """Make every CLI installed and answer its list command with the given text; returns the commands run."""
    ran = []

    def answer(stdout, returncode=0, **settings):
        monkeypatch.setattr(cli_models, "get_settings", lambda: Settings(_env_file=None, **settings))

        def run(cmd, **_kw):
            ran.append(cmd)
            return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

        monkeypatch.setattr(cli_models.subprocess, "run", run)
        return ran

    monkeypatch.setattr(cli_models, "_cache", {})
    monkeypatch.setattr("shutil.which", lambda name: name)
    return answer


CODEX = json.dumps(
    {
        "models": [
            {"slug": "gpt-a", "display_name": "GPT A", "visibility": "list"},
            {"slug": "gpt-internal", "display_name": "Internal", "visibility": "hide"},
        ]
    }
)


@pytest.mark.parametrize(
    "provider, command, output, expected",
    [
        ("agy", ["agy", "models"], "no tab here\nm-a\tModel A\nm-a\tAgain\nm-b\t\n", [("m-a", "Model A"), ("m-b", "m-b")]),
        ("codex", ["codex", "debug", "models"], CODEX, [("gpt-a", "GPT A")]),
        ("opencode", ["opencode", "models"], "Loading plugins\nopenai/gpt-a\nollama/q:7b\n",
         [("openai/gpt-a", "openai/gpt-a"), ("ollama/q:7b", "ollama/q:7b")]),
        ("cursor", ["agent", "models"], "\x1b[2KAvailable models\n\nauto - Auto (current)\ngpt-a - GPT A\n",
         [("auto", "Auto"), ("gpt-a", "GPT A")]),
    ],
)
def test_models_come_from_the_cli_and_are_cached(cli, provider, command, output, expected):
    ran = cli(output)
    models = [{"id": i, "label": label} for i, label in expected]
    assert cli_models.list_cli_models(provider) == models
    assert cli_models.list_cli_models(provider) == models
    assert ran == [command]


def test_models_fall_back_to_the_env_file_and_the_failure_is_not_cached(cli):
    ran = cli("not json", codex_fast_model="x", codex_auto_model="x")
    assert cli_models.list_cli_models("codex") == [{"id": "x", "label": "x"}]
    cli("", returncode=1)
    assert cli_models.list_cli_models("codex") == []
    assert len(ran) == 2


def test_clis_without_a_list_command_are_not_started(cli):
    ran = cli("")
    assert [m["id"] for m in cli_models.list_cli_models("claude")] == ["haiku", "sonnet", "opus", "fable"]
    assert cli_models.list_cli_models("goose") == []
    assert ran == []


def test_selected_models_apply_to_their_own_cli_as_main_or_fallback(monkeypatch):
    monkeypatch.setattr(agent.shutil, "which", lambda name: name)
    for main, fallback in (("agy", "claude"), ("claude", "agy")):
        chosen = Settings(
            _env_file=None, cli_provider=main, cli_fallback_provider=fallback, selected_models={"agy": "custom-model"}
        )
        monkeypatch.setattr(agent, "get_settings", lambda chosen=chosen: chosen)
        attempts, _ = agent._plan_cli_attempts("hello", "auto", "full")
        by_cli = {a["provider"]: a for a in attempts}
        assert [a["provider"] for a in attempts] == [main, fallback]
        assert by_cli["agy"]["model"] == "custom-model" and by_cli["agy"]["route_reason"] == "Manual"
        assert by_cli["claude"]["model"] == "opus"
        chosen.selected_models = {"claude": "haiku"}
        attempts, _ = agent._plan_cli_attempts("hello", "auto", "full")
        assert {a["provider"]: a["model"] for a in attempts} == {"agy": chosen.agy_deep_model, "claude": "haiku"}


def test_models_endpoint_answers_for_the_asked_cli(monkeypatch):
    monkeypatch.setattr(main_mod, "list_cli_models", lambda cli: [{"id": cli, "label": cli}])
    client = TestClient(main_mod.app)
    assert client.get("/api/models", params={"cli": "codex"}).json() == {"models": [{"id": "codex", "label": "codex"}]}
    assert client.get("/api/models", params={"cli": "gemini"}).status_code == 422
