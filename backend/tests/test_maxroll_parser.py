from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.build_guide import format_guide_context, guide_from_mobalytics, guide_view
from app.main import app
from app.maxroll_parser import (
    parse_maxroll_html,
    parse_maxroll_planner_profile,
    stage_for_level,
    validate_maxroll_url,
)
from app.sessions import session_store


SAMPLE_PLANNER_PROFILE = {
    "id": "abc12345",
    "name": "Eviscerate Sample Guide",
    "data": {
        "activeProfile": 1,
        "author": "TestAuthor",
        "globalNotes": {
            "intro": {
                "root": {
                    "type": "root",
                    "children": [
                        {
                            "type": "paragraph",
                            "children": [{"type": "text", "text": "Intro guide overview text."}],
                        }
                    ],
                }
            }
        },
        "items": {
            "1": {
                "base": "Metadata/Items/Armours/Helmets/FourHelmetStr7Endgame",
                "rarity": "rare",
                "name": "Vengeance Visage",
                "sockets": ["Metadata/Items/SoulCores/EmergentVigour"],
                "stats": {
                    "explicit": {
                        "base_cold_damage_resistance_%": 38,
                        "base_maximum_life": 49,
                    }
                },
            },
            "2": {
                "base": "Metadata/Items/Weapons/OneHandWeapons/OneHandSwords/FourOneHandSword3",
                "rarity": "unique",
                "name": "Greentusk",
                "sockets": [],
                "stats": {"explicit": {"additional_dexterity": 13}},
            },
        },
        "profiles": [
            {
                "id": "p1",
                "name": "Mid Investment",
                "class": "StrDexFour",
                "ascendancy": "Duelist1",
                "equipment": {
                    "variants": [
                        {
                            "items": {"Helm": 1},
                            "priority": {
                                "Helm": {
                                    "required": [{"id": "base_maximum_life", "rank": 0}],
                                    "optional": [{"id": "base_cold_damage_resistance_%", "rank": 0}],
                                }
                            },
                        }
                    ]
                },
                "skills": {
                    "step": 0,
                    "steps": [
                        {
                            "name": "Set 1",
                            "skills": [
                                {
                                    "gems": [
                                        {"id": "Metadata/Items/Gems/SkillGemEviscerate", "level": 19},
                                        {"id": "Metadata/Items/Gems/SupportGemCloseCombatTwo", "level": 20},
                                    ]
                                }
                            ],
                        }
                    ],
                },
                "passives": {"active": 0, "variants": [{"name": "Tree", "history": [59915, {"id": 97, "set": 2}]}]},
            },
            {
                "id": "p2",
                "name": "High Investment",
                "class": "StrDexFour",
                "ascendancy": "Duelist1",
                "equipment": {
                    "variants": [
                        {
                            "items": {"Helm": 1, "Offhand2": 2},
                            "priority": {
                                "Helm": {
                                    "required": [{"id": "base_maximum_life", "rank": 0}],
                                    "optional": [],
                                }
                            },
                        }
                    ]
                },
                "skills": {
                    "step": 0,
                    "steps": [
                        {
                            "name": "Set 1",
                            "skills": [
                                {
                                    "gems": [
                                        {"id": "Metadata/Items/Gems/SkillGemEviscerate", "level": 20},
                                    ]
                                }
                            ],
                        }
                    ],
                },
                "passives": {"active": 0, "variants": [{"name": "Tree", "history": [59915]}]},
                "widgetNotes": {
                    "equipment": {
                        "root": {
                            "type": "root",
                            "children": [
                                {
                                    "type": "paragraph",
                                    "children": [{"type": "text", "text": "Prioritize physical damage on sword."}],
                                }
                            ],
                        }
                    }
                },
            },
        ],
    },
}


def test_validate_maxroll_url():
    clean, kind = validate_maxroll_url("https://maxroll.gg/poe2/build-guides/eviscerate-master-at-arms-build-guide")
    assert kind == "guide"
    assert clean.startswith("https://maxroll.gg/poe2/build-guides/")

    clean2, kind2 = validate_maxroll_url("https://maxroll.gg/poe2/planner/jr1ndh02")
    assert kind2 == "planner"
    assert clean2.endswith("/jr1ndh02")

    with pytest.raises(ValueError):
        validate_maxroll_url("https://example.com/poe2/build-guides/foo")
    with pytest.raises(ValueError):
        validate_maxroll_url("https://maxroll.gg/d4/build-guides/foo")


def test_parse_maxroll_planner_profile_tiers_and_context():
    guide = parse_maxroll_planner_profile(
        SAMPLE_PLANNER_PROFILE,
        "https://maxroll.gg/poe2/build-guides/test",
        title_override="Eviscerate Master at Arms",
    )
    assert guide["name"] == "Eviscerate Master at Arms"
    assert guide["source"] == "maxroll"
    assert guide["author"] == "TestAuthor"
    assert [s["name"] for s in guide["stages"]] == ["Mid Investment", "High Investment"]
    assert guide["stage"] == 1  # activeProfile

    high = guide["stages"][1]
    assert "helmet" in high["slots"]
    assert high["slots"]["helmet"][0]["wants"][0] == "Maximum Life"
    assert high["slots"]["offHandSwap"][0]["unique"] == "Greentusk"
    assert high["skills"][0]["name"] == "Eviscerate"
    assert "Prioritize physical damage" in high["description"]

    # Format into AI prompt context with passive comparison
    ctx = format_guide_context(
        guide,
        {
            "level": "95",
            "variants": [
                {
                    "items": [
                        {
                            "slot": "helmet",
                            "name": "My Helm",
                            "stats": [],
                            "modifiers": ["+90 to maximum Life"],
                        }
                    ],
                    "skills": [{"name": "Eviscerate", "supports": []}],
                    "passives": {"total_selected": 1, "selected_ids": ["59915"], "keystones": [], "notables": []},
                }
            ],
        },
    )
    assert "Eviscerate Master at Arms" in ctx
    assert "High Investment" in ctx
    assert "Mid Investment" in ctx
    assert "Maximum Life [have]" in ctx
    assert "Target passive tree" in ctx


def test_parse_maxroll_html_extracts_remix_context():
    remix = {
        "state": {
            "loaderData": {
                "branch-posts": {
                    "post": {
                        "title": "HTML Guide Title",
                        "author": {"name": "GuideWriter"},
                        "gutenbergBlock": [
                            {"blockName": "maxroll/planner-page", "plannerProfile": SAMPLE_PLANNER_PROFILE}
                        ],
                    }
                }
            }
        }
    }
    html = f"<script>window.__remixContext = {json.dumps(remix)};</script>"
    guide = parse_maxroll_html(html, "https://maxroll.gg/poe2/build-guides/html-guide")
    assert guide["name"] == "HTML Guide Title"
    assert guide["author"] == "GuideWriter"
    assert len(guide["stages"]) == 2


def test_guide_from_mobalytics_and_replace_in_store():
    moba = {
        "url": "https://mobalytics.gg/poe-2/builds/test",
        "title": "Moba Test Build",
        "author": "Creator",
        "guide_notes": "Keep resists capped.",
        "variants": [
            {
                "id": "8",
                "title": "Endgame",
                "items": [
                    {
                        "slot": "helmet",
                        "name": "Alpha's Howl",
                        "is_unique": True,
                        "modifiers": ["+100 to Spirit"],
                        "runes": ["Iron Rune"],
                    }
                ],
                "skills": [{"name": "Eviscerate", "supports": [{"name": "Close Combat II"}]}],
                "passives": {
                    "total_selected": 1,
                    "selected_ids": ["123"],
                    "keystones": [{"id": "123", "name": "Test Keystone", "stats": ["+10% damage"]}],
                    "notables": [],
                },
            }
        ],
    }
    guide = guide_from_mobalytics(moba)
    assert guide["source"] == "mobalytics"
    assert guide["stages"][0]["id"] == "8"
    assert guide["stages"][0]["slots"]["helmet"][0]["unique"] == "Alpha's Howl"

    session = session_store.create_session("Guide Replace Test")
    try:
        # Save first guide
        first = parse_maxroll_planner_profile(SAMPLE_PLANNER_PROFILE, "https://maxroll.gg/poe2/build-guides/one")
        session_store.set_guide(session, first)
        assert session_store.get_guide(session)["name"] == "Eviscerate Sample Guide"

        # Save second guide -> completely replaces first
        session_store.set_guide(session, guide)
        stored = session_store.get_guide(session)
        assert stored["name"] == "Moba Test Build"
        assert stored["source"] == "mobalytics"
        assert len(stored["stages"]) == 1
    finally:
        session_store.delete_session(session["id"])


def test_import_url_endpoint_replaces_existing_guide(monkeypatch):
    async def fake_fetch_maxroll(url: str):
        return {
            **parse_maxroll_planner_profile(SAMPLE_PLANNER_PROFILE, url, title_override="Imported Maxroll"),
            "cached": False,
        }

    monkeypatch.setattr("app.main.fetch_and_parse_maxroll_guide", fake_fetch_maxroll)
    session = session_store.create_session("Endpoint Test")
    try:
        client = TestClient(app)
        resp = client.post(
            "/api/build-guide/import-url",
            json={"session_id": session["id"], "url": "https://maxroll.gg/poe2/build-guides/test"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["guide"]["name"] == "Imported Maxroll"
        assert body["guide"]["source"] == "maxroll"
        assert body["guide"]["stages"] == ["Mid Investment", "High Investment"]

        # Invalid host rejected cleanly
        bad = client.post(
            "/api/build-guide/import-url",
            json={"session_id": session["id"], "url": "https://example.com/build"},
        )
        assert bad.status_code == 400
    finally:
        session_store.delete_session(session["id"])


# Stage names and passive counts of real Maxroll guides, the tab the page opens with (often just the first),
# and the stage for each (level, passives) of the character
@pytest.mark.parametrize("stages, opened, expected", [
    # Lightning Arrow Deadeye: "Early" is behind a character with a finished campaign
    ([("Early", 65), ("Hybrid", 107), ("Hybrid Endgame", 112), ("Mana Aspirational", 145)], 0, {(71, 116): 1, (95, 123): 1}),
    ([("Level 1-41", 38), ("Eviscerate Swap", 84), ("Sand version", 180), ("Talisman version", 193)], 2, {(30, 30): 0, (80, 104): 2}),
    ([("Budget Gear", 153), ("Aspirational", 153)], 1, {(80, 104): 1}),  # the author's choice stays
    ([("Campaign", 99), ("Mapping", 60), ("Endgame", 124)], 0, {(66, 70): 1, (80, 104): 2}),
    ([("Setup A", None), ("Setup B", 0)], 1, {(80, 104): 1}),  # no tree says nothing about the level
])
def test_the_stage_fits_the_character(stages, opened, expected):
    guide = {"stages": [{"name": n, "passives": None if c is None else {"total_selected": c}} for n, c in stages], "stage": opened}
    assert {(level, count): stage_for_level(guide, level, count) for level, count in expected} == expected
