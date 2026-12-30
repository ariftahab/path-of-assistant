from __future__ import annotations

import asyncio
import json
import sys
import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import app.agent as agent
import app.cli_quota as cli_quota
import app.main as main_mod
from app.sessions import SessionStore

AGY_USAGE = json.dumps(
    {
        "status": "SUCCESS",
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {
                                "name": "Weekly Limit Remaining",
                                "window": "weekly",
                                "remaining_fraction": 0.387,
                                "reset_time": "2026-12-27T07:48:48Z",
                            },
                            {"name": "Five Hour Limit Remaining", "window": "5h", "remaining_fraction": 0},
                        ],
                    },
                    {"name": "No limits reported", "buckets": []},
                ]
            },
        },
    }
)


@pytest.fixture(autouse=True)
def _clean_state():
    agent._quota_cooldowns.clear()
    cli_quota._cache.clear()
    yield
    agent._quota_cooldowns.clear()
    cli_quota._cache.clear()


@pytest.fixture
def store(tmp_path, monkeypatch) -> SessionStore:
    s = SessionStore(db_path=tmp_path / "sessions.db")
    monkeypatch.setattr(agent, "session_store", s)
    monkeypatch.setattr(main_mod, "session_store", s)
    return s


def _attempt(event: dict, model: str = "m1") -> dict:
    async def fake_turn(**_kwargs):
        yield event

    async def _go() -> dict:
        state: dict = {}
        with patch("app.agent._run_cli_turn", side_effect=fake_turn):
            async for _ in agent._stream_cli_attempt("agy", "agy", model, "hi", 5, None, None, [], state):
                pass
        return state

    return asyncio.run(_go())


OK = {"type": "_turn_result", "response": "yes", "usage": {}}


def test_answered_requests_are_counted_and_failed_ones_are_not(store):
    _attempt(OK)
    _attempt(OK)
    _attempt(OK, model="m2")
    _attempt({"type": "_turn_error", "message": "boom"})
    assert store.cli_request_counts() == [
        {"provider": "agy", "model": "m1", "today": 2, "week": 2},
        {"provider": "agy", "model": "m2", "today": 1, "week": 1},
    ]


def test_counts_cover_today_and_the_last_seven_days(store):
    with store._connect() as conn:
        for days in (2, 8):
            conn.execute("INSERT INTO cli_requests VALUES (?, 'agy', 'm1')", (time.time() - days * 86400,))
    store.record_cli_request("agy", "m1")
    assert store.cli_request_counts() == [{"provider": "agy", "model": "m1", "today": 1, "week": 2}]
    with store._connect() as conn:  # rows no view shows any more are dropped
        assert conn.execute("SELECT COUNT(*) FROM cli_requests").fetchone()[0] == 2


def test_an_answer_survives_a_failing_usage_store(store, monkeypatch):
    def _fail(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(store, "record_cli_request", _fail)
    assert _attempt(OK)["ok"]


def test_cooldowns_say_whether_the_reset_time_is_a_guess():
    agent._mark_quota_cooldown("agy", "m1", "Quota reached. Resets in 2h0m0s.")
    agent._mark_quota_cooldown("codex", "", "usage limit")
    codex, agy = agent.active_quota_cooldowns()
    assert (codex["provider"], codex["estimated"]) == ("codex", True)
    assert (agy["provider"], agy["model"], agy["estimated"]) == ("agy", "m1", False)
    assert 7190 <= agy["seconds_left"] <= 7200


def test_an_answer_ends_the_cooldown_of_its_model(store):
    agent._mark_quota_cooldown("agy", "m1", "quota")
    agent._mark_quota_cooldown("agy", "m2", "quota")
    _attempt(OK)
    assert [c["model"] for c in agent.active_quota_cooldowns()] == ["m2"]


def test_usage_endpoints(store):
    store.record_cli_request("agy", "m1")
    agent._mark_quota_cooldown("agy", "m1", "quota")
    client = TestClient(main_mod.app)
    body = client.get("/api/usage").json()
    assert body["requests"] == [{"provider": "agy", "model": "m1", "today": 1, "week": 1}]
    assert body["cooldowns"][0]["model"] == "m1"
    assert client.delete("/api/usage").json() == {"cleared": True}
    body = client.get("/api/usage").json()
    assert body["requests"] == []
    assert len(body["cooldowns"]) == 1  # clearing the history does not forget a real limit


def _quota(output: str | None = "", error: Exception | None = None):
    return (
        patch("shutil.which", return_value="agy"),
        patch("app.cli_quota._run", side_effect=error, return_value=output),
    )


def test_agy_quota_is_parsed_and_cached():
    which, run = _quota(AGY_USAGE)
    with which, run as mock_run:
        groups = cli_quota.cli_quota("agy")
        assert cli_quota.cli_quota("agy") == groups
        assert mock_run.call_count == 1
    assert [g["name"] for g in groups] == ["Gemini Models"]
    weekly, five_hour = groups[0]["limits"]
    assert (weekly["window"], weekly["remaining"], weekly["resets_at"]) == ("weekly", 0.387, "2026-12-27T07:48:48Z")
    assert (five_hour["remaining"], five_hour["resets_at"]) == (0.0, None)


@pytest.mark.parametrize(
    "case",
    [
        {"output": "unknown command"},
        {"output": '{"command": null}'},
        {"output": None},
        {"error": OSError("not runnable")},
    ],
)
def test_a_failed_reading_is_not_reported_as_no_quota(case):
    which, run = _quota(**case)
    with which, run:
        assert cli_quota.cli_quota("agy") is None
        body = TestClient(main_mod.app).get("/api/usage/quota?cli=agy").json()
    assert body == {"groups": [], "unavailable": True}


def test_a_missing_agy_is_a_failed_reading():
    with patch("shutil.which", return_value=None):
        assert cli_quota.cli_quota("agy") is None


def test_other_clis_are_never_started_for_their_quota():
    which, run = _quota(AGY_USAGE)
    with which, run as mock_run:
        assert cli_quota.cli_quota("claude") == []
        body = TestClient(main_mod.app).get("/api/usage/quota?cli=claude").json()
        mock_run.assert_not_called()
    assert body == {"groups": [], "unavailable": False}


TWO_GROUPS = [{"name": "Gemini Models", "limits": []}, {"name": "Claude and GPT models", "limits": []}]


@pytest.mark.parametrize(
    "selected, auto, in_use",
    [
        ("", "gemini-4-neon-medium", [True, False]),
        ("Claude Opus 5.5", "gemini-4-neon-medium", [False, True]),
        ("gpt-oss", "gemini-4-neon-medium", [False, True]),
        ("", "claude-sonnet", [True, True]),  # fast and deep stay on Gemini
        ("orchestrator", "gemini-4-neon-medium", [True, True]),  # unknown family: warn about any group
    ],
)
def test_groups_say_whether_the_apps_models_use_them(monkeypatch, selected, auto, in_use):
    from app.config import Settings

    settings = Settings(_env_file=None, agy_auto_model=auto, selected_models={"agy": selected} if selected else {})
    monkeypatch.setattr(cli_quota, "get_settings", lambda: settings)
    assert [g["in_use"] for g in cli_quota._mark_groups_in_use("agy", TWO_GROUPS)] == in_use


def test_run_returns_the_output_and_none_for_a_failing_command():
    assert cli_quota._run([sys.executable, "-c", "print('caf\\u00e9'.encode().decode())"]).startswith("caf")
    assert cli_quota._run([sys.executable, "-c", "print('x'); raise SystemExit(3)"]) is None


def test_the_timeout_also_ends_what_the_cli_started(tmp_path, monkeypatch):
    """A `.cmd` shim or a helper that keeps the output open must not outlast the timeout."""
    monkeypatch.setattr(cli_quota, "QUOTA_TIMEOUT_S", 2)
    alive = tmp_path / "alive"
    child = f"import time, pathlib; time.sleep(6); pathlib.Path({str(alive)!r}).touch()"
    parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
    started = time.monotonic()
    assert cli_quota._run([sys.executable, "-c", parent]) is None
    assert time.monotonic() - started < 5
    time.sleep(max(0.0, 7 - (time.monotonic() - started)))
    assert not alive.exists()


def test_a_helper_left_running_does_not_delay_the_answer():
    child = "import time; time.sleep(5)"
    parent = f"import subprocess, sys; print('done', flush=True); subprocess.Popen([sys.executable, '-c', {child!r}])"
    started = time.monotonic()
    assert cli_quota._run([sys.executable, "-c", parent]).strip() == "done"
    assert time.monotonic() - started < 4
