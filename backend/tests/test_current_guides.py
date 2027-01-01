"""Only build guides updated for the current league may be recommended."""
from __future__ import annotations

import asyncio
import json

from app import agent, current_guides
from app.current_guides import parse_guide_index, select_guides
from app.tool_guides import how_to_answer


def _hit(title, classes, version, modified=1798773991):
    taxonomies = {"category": ["build-guides"], "classes": classes, "metas": ["league-starter"]}
    if version:
        taxonomies["game_version"] = [version]
    return {
        "post_title": title,
        "permalink": "https://maxroll.gg/poe2/build-guides/" + title.lower().replace(" ", "-"),
        "post_modified_unix": modified,
        "taxonomies": taxonomies,
    }


HITS = [
    _hit("Cyclone Invoker", ["invoker", "monk"], "conquerors-of-wraeclast-1-0", 1798000000),
    _hit("Ice Shot Acolyte", ["acolyte-of-chayula", "monk"], "conquerors-of-wraeclast-1-0", 1798700000),
    _hit("Storm Wave Monk", ["invoker", "monk"], None, 1788500000),
    _hit("Old Patch Monk", ["monk"], "return-of-the-ancients-0-5-2", 1799000000),
    _hit("Ice Shot Deadeye", ["deadeye", "ranger"], "conquerors-of-wraeclast-1-0"),
]
LEAGUE = "Conquerors of Wraeclast"


def _page(hits):
    search = {"initialSearchResponse": {"hits": hits, "estimatedTotalHits": len(hits)}}
    remix = {"state": {"loaderData": {"-build-guides-poe2": {"searchData": search}}}}
    return f"<script>window.__remixContext = {json.dumps(remix)};</script>"


def test_guides_of_an_older_patch_are_left_out():
    out = select_guides(parse_guide_index(_page(HITS)), "Monk", LEAGUE)
    # Newest first; neither the untagged guide nor the recently edited one for 0.5.2
    assert [g["title"] for g in out["guides"]] == ["Ice Shot Acolyte", "Cyclone Invoker"]
    assert out["guides"][0]["updated"] == "2026-12-31"
    assert out["guides"][0]["ascendancies"] == ["Acolyte of Chayula"]
    assert out["outdated_left_out"] == 2
    assert out["guides_are_for"] == "Conquerors of Wraeclast 1.0"
    assert "Storm Wave" not in json.dumps(out)


def test_an_ascendancy_is_a_filter_too():
    out = select_guides(parse_guide_index(_page(HITS)), "acolyte of chayula", LEAGUE)
    assert [g["title"] for g in out["guides"]] == ["Ice Shot Acolyte"]


def test_without_a_class_the_guides_are_listed_per_class():
    out = select_guides(parse_guide_index(_page(HITS)), None, LEAGUE)
    assert out["guides_by_class"] == {"Monk": ["Ice Shot Acolyte", "Cyclone Invoker"], "Ranger": ["Ice Shot Deadeye"]}


def test_a_new_league_makes_every_older_guide_outdated():
    out = select_guides(parse_guide_index(_page(HITS)), "Monk", "Some Next League")
    assert out["guides"] == [] and out["outdated_left_out"] == 4
    assert how_to_answer("current-guides", out)


def test_an_unknown_class_names_the_valid_ones():
    out = select_guides(parse_guide_index(_page(HITS)), "Templar", LEAGUE)
    assert out["error"] == "unknown_class" and "Monk" in out["valid"]


def test_an_unreachable_or_changed_site_is_an_error_not_a_crash(monkeypatch):
    async def page():
        return "<html>redesigned</html>"

    monkeypatch.setattr(current_guides, "_download", page)
    assert asyncio.run(current_guides.current_guides("Monk"))["error"] == "guides_unavailable"


def test_every_prompt_asks_for_current_guides():
    for provider, tool in (("claude", "current-guides"), ("agy", "current-guides"), ("ollama", "poe2_current_guides")):
        prompt = agent._build_system_prompt("full", provider)
        assert tool in prompt
        assert "before the current league" in prompt
    command = {"command": "python scripts/poe2_tool.py current-guides --class Monk"}
    assert "guides" in agent._describe_agy_tool("run_command", command)
