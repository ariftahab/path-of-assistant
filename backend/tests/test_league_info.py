"""The league's start and the patch go into every prompt, without waiting for a download."""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

from app import agent, league_info

LEAGUES = [
    {"name": "Announced League league", "release date": "2999-01-01 19:00:00", "release version": "9.0.0"},
    {"name": "Conquerors of Wraeclast league", "release date": "2026-12-11 19:00:00", "release version": "1.0.0"},
    {"name": "Forbidden Rites league", "release date": "2026-09-04 19:00:00", "release version": "0.5.5"},
]
VERSIONS = [
    {"version": "9.0.0", "release date": "2999-01-01 00:00:00"},
    {"version": "1.0.1", "release date": "2026-12-23 00:00:00"},
    {"version": "1.0.0", "release date": "2026-12-11 00:00:00"},
]


@pytest.fixture
def wiki(monkeypatch):
    calls = []

    async def download():
        calls.append(1)
        return LEAGUES, VERSIONS

    monkeypatch.setattr(league_info, "_download", download)
    monkeypatch.setattr(league_info, "cached_league", lambda: "")
    monkeypatch.setattr(league_info.time, "strftime", lambda *_: "2027-01-01")
    return calls


def test_the_prompt_names_league_start_and_patch(wiki):
    asyncio.run(league_info.refresh_league_info())
    asyncio.run(league_info.refresh_league_info())
    assert len(wiki) == 1  # fresh for some hours
    line = agent._today_line()
    assert "league is Conquerors of Wraeclast. It started on 2026-12-11 with version 1.0.0." in line
    assert "patch 1.0.1 (2026-12-23)" in line


def test_dates_of_the_last_league_are_not_given_to_a_new_one(wiki, monkeypatch):
    asyncio.run(league_info.refresh_league_info())
    monkeypatch.setattr(league_info, "cached_league", lambda: "Brand New League")
    assert league_info.league_line() == "The current trade league is Brand New League."


def test_a_wiki_failure_keeps_the_known_dates(wiki, monkeypatch):
    asyncio.run(league_info.refresh_league_info())
    old = json.loads(league_info.INFO_PATH.read_text(encoding="utf-8"))
    league_info.INFO_PATH.write_text(json.dumps({**old, "fetched_at": time.time() - 7 * 86400}), encoding="utf-8")

    async def fail():
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(league_info, "_download", fail)
    asyncio.run(league_info.refresh_league_info())
    assert league_info.league_info()["patch"] == "1.0.1"
