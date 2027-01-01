"""Build guides that were updated for the current league (CLI ``current-guides``).

A web search ranks guides by their words and does not say which patch they are for, so the chat
recommended guides from before the league. Maxroll's own list tags every guide with the game version
its author updated it for. That tag decides, not the edit date: a corrected typo renews the date.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from app.league_info import league_info
from app.maxroll_parser import _CLASS_MAP, MAXROLL_HEADERS

GUIDES_URL = "https://maxroll.gg/poe2/build-guides"
_CLASSES = {*_CLASS_MAP.values(), "Druid"}
_CONTEXT_START_RE = re.compile(r"window\.__remixContext\s*=\s*")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _title(slug: str) -> str:
    """'acolyte-of-chayula' -> 'Acolyte of Chayula'"""
    return " ".join(word if word in ("of", "at", "the") else word.capitalize() for word in slug.split("-"))


def _version(tag: str) -> tuple[int, ...]:
    """'conquerors-of-wraeclast-1-0' -> (1, 0)"""
    match = re.search(r"(?:-\d+)+$", tag)
    return tuple(int(n) for n in match.group().strip("-").split("-")) if match else ()


def parse_guide_index(html: str) -> list[dict[str, Any]]:
    """Every guide of the list page; raises ValueError when the page no longer has the list."""
    start = _CONTEXT_START_RE.search(html)
    if not start:
        raise ValueError("no guide list on the page")
    remix, _end = json.JSONDecoder().raw_decode(html, start.end())
    for route in remix["state"]["loaderData"].values():
        search = route.get("searchData") if isinstance(route, dict) else None
        if search:
            return [
                {
                    "title": hit["post_title"],
                    "url": hit["permalink"],
                    "updated": datetime.fromtimestamp(hit["post_modified_unix"], timezone.utc).strftime("%Y-%m-%d"),
                    "classes": hit["taxonomies"].get("classes") or [],
                    "versions": hit["taxonomies"].get("game_version") or [],
                    "for": hit["taxonomies"].get("metas") or [],
                }
                for hit in search["initialSearchResponse"]["hits"]
            ]
    raise ValueError("no guide list on the page")


def select_guides(index: list[dict[str, Any]], class_name: str | None, league: str) -> dict[str, Any]:
    """The guides for the current league, newest first; for one class or ascendancy when it is given."""
    valid = {*map(_slug, _CLASSES), *(c for guide in index for c in guide["classes"])}
    wanted = _slug(class_name or "")
    if wanted and wanted not in valid:
        return {"error": "unknown_class", "message": f"No class or ascendancy '{class_name}'.", "valid": sorted(map(_title, valid))}

    tags = {tag for guide in index for tag in guide["versions"]}
    newest = max(tags, key=_version, default="")
    if league and not newest.startswith(_slug(league)):
        newest = ""  # The site has nothing for this league yet

    matching = sorted((g for g in index if not wanted or wanted in g["classes"]), key=lambda g: g["updated"], reverse=True)
    current = [g for g in matching if newest and newest in g["versions"]]
    out: dict[str, Any] = {"guides_are_for": re.sub(r"(?<=\d) (?=\d)", ".", _title(newest)), "outdated_left_out": len(matching) - len(current)}
    base = {_slug(name): name for name in _CLASSES}
    if wanted:
        out["guides"] = [
            {
                "title": g["title"], "url": g["url"], "updated": g["updated"], "for": g["for"],
                "ascendancies": [_title(c) for c in g["classes"] if c not in base],
            }
            for g in current
        ]
    else:
        out["guides_by_class"] = {
            name: titles for slug, name in sorted(base.items()) if (titles := [g["title"] for g in current if slug in g["classes"]])
        }
    return out


async def _download() -> str:
    async with httpx.AsyncClient(timeout=20.0, headers=MAXROLL_HEADERS, follow_redirects=True) as client:
        resp = await client.get(GUIDES_URL)
        resp.raise_for_status()
        return resp.text


async def current_guides(class_name: str | None = None) -> dict[str, Any]:
    info = league_info()
    try:
        index = parse_guide_index(await _download())
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return {
            "error": "guides_unavailable",
            "message": "The list of current guides cannot be read now. Advise from the game's own texts (gems, wiki) "
            "and link no guide unless you opened it and it names the current league or patch.",
            "league": info,
        }
    return {"league": info, **select_guides(index, class_name, info.get("league", ""))}
