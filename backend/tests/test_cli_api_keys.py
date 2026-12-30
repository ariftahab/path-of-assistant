"""API keys saved in Settings, and what each CLI gets from them."""

import asyncio
import json
from typing import get_args

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import agent, app_settings, cli_models, cli_quota
from app.cli_api_keys import SUPPORT, api_key_args, api_key_env
from app.config import CliProvider
from app.tools import trade_price

KEY = "sk-secret-1234"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(trade_price, "SETTINGS_FILE", tmp_path / "data" / "app_settings.json")
    app = FastAPI()
    app.include_router(app_settings.router)
    return TestClient(app)


def _save(client, cli="claude", **fields):
    return client.put("/api/settings", json={"api_key": {"cli": cli, **fields}})


def test_every_cli_takes_a_key():
    assert set(SUPPORT) == set(get_args(CliProvider))


@pytest.mark.parametrize("cli", [c for c in get_args(CliProvider) if c != "ollama"])
def test_the_cli_is_started_with_its_key_only_while_one_is_saved(client, monkeypatch, cli):
    started = {}

    async def fake_exec(*cmd, env, **_kwargs):
        started.update(cmd=list(cmd), env=env)
        raise OSError("stop here")

    monkeypatch.setattr(agent.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.delenv(SUPPORT[cli].env, raising=False)

    async def run():
        async for _ in getattr(agent, f"_run_{cli}_turn")(cli, "m", "hi", 5):
            pass

    asyncio.run(run())
    plain = started["cmd"]
    assert SUPPORT[cli].env not in started["env"]

    res = _save(client, cli, key=f" {KEY}\n")
    assert res.json()["api_keys"][cli]["key_end"] == "1234"
    assert "secret" not in res.text and "secret" not in client.get("/api/settings").text
    asyncio.run(run())
    assert started["env"][SUPPORT[cli].env] == KEY
    # Never on the command line, where other programs can see it; the rest stays as with an account
    assert not any("secret" in arg for arg in started["cmd"])
    assert [a for a in started["cmd"] if a not in SUPPORT[cli].args] == plain

    assert _save(client, cli, key="").json()["api_keys"][cli]["key_end"] == ""
    asyncio.run(run())
    assert started["cmd"] == plain and SUPPORT[cli].env not in started["env"]


def test_keys_of_two_clis_are_kept_apart(client):
    _save(client, "claude", key=KEY)
    _save(client, "codex", key="sk-openai-5678")
    _save(client, "claude", key="")
    assert api_key_env("claude") == {} and api_key_env("codex") == {"CODEX_API_KEY": "sk-openai-5678"}


@pytest.mark.parametrize(
    ("cli", "typed", "saved"),
    [
        ("claude", "https://api.example.com/v1/messages", "https://api.example.com"),
        ("claude", "http://127.0.0.1:8080/claude/", "http://127.0.0.1:8080/claude"),
        ("goose", "api.example.com/v1/", "https://api.example.com"),
        ("codex", "https://api.example.com", "https://api.example.com/v1"),
        ("qwen", "https://api.example.com/api/v1/chat/completions", "https://api.example.com/api/v1"),
        ("cursor", "https://api.example.com", ""),  # Cursor has no such setting
    ],
)
def test_a_key_from_another_site_goes_to_its_address(client, cli, typed, saved):
    _save(client, cli, key=KEY)
    # The address alone keeps the saved key
    status = _save(client, cli, base_url=typed).json()["api_keys"][cli]
    assert (status["key_end"], status["base_url"]) == ("1234", saved)
    if saved:
        assert saved in api_key_env(cli).values() or api_key_args(cli)[-1] == f"openai_base_url={saved}"


def test_claude_sends_the_key_of_another_site_in_both_headers(client):
    _save(client, key=KEY)
    assert api_key_env("claude") == {"ANTHROPIC_API_KEY": KEY, "ANTHROPIC_AUTH_TOKEN": ""}
    _save(client, base_url="https://x.example")
    assert api_key_env("claude")["ANTHROPIC_AUTH_TOKEN"] == KEY


@pytest.mark.parametrize(
    "fields",
    [{"key": "my secret key"}, *({"key": KEY, "base_url": url} for url in ("ftp://x", "a b", "https://x/&calc", "https://x/%PATH%"))],
)
def test_a_wrong_key_or_address_is_refused_without_repeating_the_key(client, fields):
    res = _save(client, "codex", **fields)
    assert res.status_code == 400 and "secret" not in res.text
    assert api_key_env("codex") == {}


def test_a_new_key_ends_the_quota_wait_and_the_model_list_of_the_old_account(client, monkeypatch):
    monkeypatch.setattr(agent, "_quota_cooldowns", {})
    monkeypatch.setattr(cli_models, "_cache", {"codex": (0.0, []), "agy": (0.0, [])})
    for cli in ("codex", "agy"):
        agent._mark_quota_cooldown(cli, "m", None)
    _save(client, "codex", key=KEY)
    assert [c["provider"] for c in agent.active_quota_cooldowns()] == ["agy"]
    assert list(cli_models._cache) == ["agy"]


def test_the_google_quota_is_not_shown_for_a_gemini_key(client, monkeypatch):
    _save(client, "agy", key=KEY)
    monkeypatch.setattr(cli_quota, "_run", lambda cmd: pytest.fail("asked the account"))
    assert cli_quota.cli_quota("agy") == []


def test_a_damaged_settings_file_means_no_key(client):
    trade_price.SETTINGS_FILE.parent.mkdir(parents=True)
    for broken in ("{", "[]", '{"api_keys": 1}', '{"api_keys": {"claude": "x", "codex": {"key": 5}}}'):
        trade_price.SETTINGS_FILE.write_text(broken, encoding="utf-8")
        assert api_key_env("claude") == {} and api_key_args("codex") == []
    trade_price.SETTINGS_FILE.write_text(json.dumps({"other": 1}), encoding="utf-8")
    _save(client, key=KEY)
    assert json.loads(trade_price.SETTINGS_FILE.read_text(encoding="utf-8"))["other"] == 1
