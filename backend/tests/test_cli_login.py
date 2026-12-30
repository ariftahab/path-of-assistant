"""Signing in to `agy` from the chat, against a small stand-in for the CLI."""

import asyncio
import sys

import pytest
from fastapi.testclient import TestClient

from app import agent, cli_login, main

LINK = "https://accounts.google.com/o/oauth2/auth?state=abc"
FAKE_LOGIN = f"""
import sys
print("Open this URL in a browser to sign in with Google:\\n\\n  {LINK}\\n\\nPaste the authorization code:", flush=True)
code = sys.stdin.readline().strip()
sys.exit(0 if code == "good-code" else 1)
"""
SIGNED_OUT = "Authentication required. Please visit the URL to log in:"


_real_exec = asyncio.create_subprocess_exec


def _use_script(monkeypatch, script: str) -> None:
    async def run_script(_bin, *_args, **kwargs):
        return await _real_exec(sys.executable, "-c", script, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", run_script)


@pytest.fixture
def client(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr("shutil.which", lambda _name: "agy")
    monkeypatch.setattr(main.webbrowser, "open", lambda url: opened.append(url) or True)
    _use_script(monkeypatch, FAKE_LOGIN)
    with TestClient(main.app) as test_client:  # one event loop for both steps, like the real server
        test_client.opened = opened
        yield test_client


def test_sign_in_opens_the_page_and_takes_the_code(client):
    assert client.post("/api/sign-in/start").json() == {"url": LINK, "opened": True}
    assert client.opened == [LINK]
    # Copied over two lines
    assert client.post("/api/sign-in/finish", json={"code": " good-\ncode "}).json() == {"signed_in": True}


def test_refused_code_needs_a_new_link(client):
    client.post("/api/sign-in/start")
    assert client.post("/api/sign-in/finish", json={"code": "bad"}).json() == {"signed_in": False}
    # Even the right code is too late for that link
    assert client.post("/api/sign-in/finish", json={"code": "good-code"}).json() == {"signed_in": False}
    client.post("/api/sign-in/start")
    assert client.post("/api/sign-in/finish", json={"code": "good-code"}).json() == {"signed_in": True}


def test_new_start_ends_the_unfinished_one(client):
    client.post("/api/sign-in/start")
    first = cli_login._proc
    client.post("/api/sign-in/start")
    assert cli_login._proc is not first
    assert client.post("/api/sign-in/finish", json={"code": "good-code"}).json() == {"signed_in": True}


def test_bad_requests(client, monkeypatch):
    assert client.post("/api/sign-in/finish", json={"code": "  \n"}).status_code == 400
    assert client.post("/api/sign-in/start", headers={"Origin": "https://evil.example"}).status_code == 403
    monkeypatch.setattr("shutil.which", lambda _name: None)
    res = client.post("/api/sign-in/start")
    assert res.status_code == 502 and "not found" in res.json()["detail"]


def test_cli_without_a_link(client, monkeypatch):
    _use_script(monkeypatch, "print('something else')")
    assert client.post("/api/sign-in/start").status_code == 502


def _agy_turn(monkeypatch, script: str) -> list[dict]:
    _use_script(monkeypatch, script)

    async def collect():
        return [ev async for ev in agent._run_agy_turn("agy", "m", "hi", 20)]

    return asyncio.run(asyncio.wait_for(collect(), 15))


def test_signed_out_chat_ends_at_once(monkeypatch):
    """`agy` would wait a minute for a code nobody can give it."""
    events = _agy_turn(
        monkeypatch,
        f"import sys, time; print({SIGNED_OUT!r}, file=sys.stderr, flush=True); time.sleep(60)",
    )
    assert events == [{"type": "_turn_error", "message": agent.SIGN_IN_MESSAGE, "sign_in": True}]


def test_other_errors_keep_their_text(monkeypatch):
    """A tool that wants its own login is not a missing Google account."""
    [event] = _agy_turn(
        monkeypatch,
        "import sys; print('MCP server x: Authentication required', file=sys.stderr); sys.exit(3)",
    )
    assert "MCP server x: Authentication required" in event["message"]
    assert "sign_in" not in event
