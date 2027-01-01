"""When the current league began and which patch the game is on, from poe2wiki.net.

A build guide or a forum post is only worth something when it is younger than the league, and a model
knows neither date. The prompt must not wait for a download, so the server refreshes a small file in
the background and everything else only reads it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

import httpx

from app.tools.trade import cached_league
from app.tools.wiki import HEADERS, WIKI_API_URL

logger = logging.getLogger(__name__)

INFO_PATH = Path(__file__).resolve().parents[1] / "data" / "league_info.json"
_MAX_AGE_S = 6 * 3600
_CHECK_EVERY_S = 30 * 60


def _latest_out(rows: list[dict[str, Any]], today: str) -> dict[str, Any]:
    """The newest row that is already out: the wiki also lists announced leagues and patches."""
    out = [row for row in rows if row.get("release date") and str(row["release date"])[:10] <= today]
    return max(out, key=lambda row: str(row["release date"]), default={})


async def _cargo(client: httpx.AsyncClient, table: str, fields: str, where: str = "") -> list[dict[str, Any]]:
    params = {
        "action": "cargoquery", "format": "json", "limit": 10, "tables": table, "fields": fields,
        "order_by": f"{table}.release_date DESC", **({"where": where} if where else {}),
    }
    resp = await client.get(WIKI_API_URL, params=params)
    resp.raise_for_status()
    return [row["title"] for row in resp.json()["cargoquery"]]


async def _download() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    async with httpx.AsyncClient(timeout=15.0, headers=HEADERS, follow_redirects=True) as client:
        return (
            await _cargo(client, "events", "events.name,events.release_date,events.release_version", "events.type='Challenge league'"),
            await _cargo(client, "versions", "versions.version,versions.release_date"),
        )


def _read() -> dict[str, Any]:
    try:
        info = json.loads(INFO_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


async def refresh_league_info() -> None:
    """Download the dates again when they are old. A failure keeps what is there."""
    if time.time() - float(_read().get("fetched_at") or 0) < _MAX_AGE_S:
        return
    try:
        leagues, versions = await _download()
        today = time.strftime("%Y-%m-%d", time.gmtime())
        league, patch = _latest_out(leagues, today), _latest_out(versions, today)
        if not league or not patch:
            return
        info = {
            "fetched_at": time.time(),
            "league": str(league["name"]).removesuffix(" league"),
            "league_start": str(league["release date"])[:10],
            "league_version": str(league.get("release version") or ""),
            "patch": str(patch["version"]),
            "patch_date": str(patch["release date"])[:10],
        }
        tmp = INFO_PATH.with_name(f"{INFO_PATH.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, INFO_PATH)
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        logger.info("League dates could not be refreshed from the wiki", exc_info=True)


async def keep_league_info_fresh() -> None:
    while True:
        await refresh_league_info()
        await asyncio.sleep(_CHECK_EVERY_S)


def league_info() -> dict[str, str]:
    """``league``, ``league_start``, ``league_version``, ``patch``, ``patch_date``, as far as known. Never fetches."""
    info = {key: str(value) for key, value in _read().items() if key != "fetched_at"}
    league = cached_league()
    if league and league != info.get("league"):
        # The trade site knows a new league first: the dates on file are those of the last one
        return {"league": league}
    return info


def league_line() -> str:
    """The league and the patch with their dates, for the prompt; '' when nothing is known."""
    info = league_info()
    if not info.get("league"):
        return ""
    line = f"The current trade league is {info['league']}."
    if info.get("league_start"):
        version = f" with version {info['league_version']}" if info.get("league_version") else ""
        line += f" It started on {info['league_start']}{version}."
    if info.get("patch"):
        line += f" The game is on patch {info['patch']} ({info['patch_date']})."
    return line
