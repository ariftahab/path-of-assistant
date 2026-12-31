"""The stash search that leaves out the waystones that are dangerous for the loaded build."""

import re

import pytest

from app.waystone_search import LIMIT, waystone_search


def _profile(**changes):
    profile = {
        "res": {"fire": 75, "cold": 75, "lightning": 75, "chaos": 0},
        "overcap": {"fire": 60, "cold": 60, "lightning": 60, "chaos": 0},
        "ci": False, "armour_dr": 0, "evade": 0, "crit_bonus": 0, "relies_on_recovery": False, "ward": 0,
        "charms": set(), "curses": {},
    }
    return profile | changes


def _hidden(search: str, line: str) -> bool:
    """What the game does with "!a|b": an item is shown unless one of its lines matches."""
    m = re.fullmatch(r'"!(.+)"', search)
    return bool(re.search(m[1], line, re.IGNORECASE))


def test_dangerous_mods_are_hidden_and_the_others_stay():
    out = waystone_search(_profile())
    search = out["danger"]["search"]
    assert _hidden(search, "Monsters deal 22% of Damage as Extra Chaos")
    assert _hidden(search, "-9% maximum Player Resistances")
    assert not _hidden(search, "Monsters deal 22% of Damage as Extra Fire")
    assert not _hidden(search, "15% more Waystones found in Area")
    assert not _hidden(search, "Monsters are Armoured")


def test_the_search_follows_the_build():
    search = waystone_search(_profile(ci=True))["danger"]["search"]
    assert not _hidden(search, "Monsters deal 22% of Damage as Extra Chaos")


def test_the_stricter_search_keeps_mods_that_are_the_same_for_every_build():
    """Nearly every waystone has one of these: hiding them leaves nothing to run."""
    search = waystone_search(_profile(evade=60))["caution"]["search"]
    for line in (
        "Monsters have 280% increased Critical Hit Chance",
        "24% increased Monster Damage",
        "Area has patches of Ignited Ground",
        "Players gain 30% reduced Flask Charges",
        "Players have 25% less Cooldown Recovery Rate",
        "Monsters have 25% chance to inflict Bleeding on Hit",
    ):
        assert not _hidden(search, line), line


def test_the_stricter_search_also_hides_what_this_build_is_weak_to():
    search = waystone_search(_profile(evade=60))["caution"]["search"]
    assert _hidden(search, "Monsters deal 22% of Damage as Extra Chaos")
    assert _hidden(search, "Monsters deal 24% of Damage as Extra Fire")
    assert _hidden(search, "Monsters have 50% increased Accuracy Rating")
    assert not _hidden(waystone_search(_profile())["caution"]["search"], "Monsters have 50% increased Accuracy Rating")


@pytest.mark.parametrize("lang", ["en", "tr", "de", "fr", "es", "pt", "ru", "ja", "ko", "zh-TW"])
def test_every_language_fits_the_search_box_and_hides_only_what_it_says(lang):
    from app.waystone_search import mod_lines

    for level in ("danger", "caution"):
        part = waystone_search(_profile(armour_dr=60, relies_on_recovery=True, evade=60), lang)[level]
        assert len(part["search"]) <= LIMIT
        hidden = set(part["hides"])
        for line, local in mod_lines(lang):
            if line not in part["left_out"]:
                assert _hidden(part["search"], local) == (line in hidden), (line, local, part["search"])


def test_letters_that_turkish_upper_and_lower_case_differently_are_avoided():
    out = waystone_search(_profile(), "tr")
    assert not set(out["danger"]["search"]) & set("iıİI")


@pytest.mark.parametrize("lang", ["en", "tr", "de"])
def test_the_pieces_are_long_enough_not_to_match_a_random_name(lang):
    for part in waystone_search(_profile(armour_dr=60), lang).values():
        assert min(map(len, part["search"][2:-1].split("|"))) >= 7


def test_the_chat_knows_the_tool():
    from app.agent import BASE_SYSTEM_PROMPT
    from app.local_llm_tools import get_local_llm_tools
    from app.tool_guides import how_to_answer

    assert "waystone-search" in BASE_SYSTEM_PROMPT
    assert how_to_answer("waystone-search", waystone_search(_profile()))
    assert "poe2_waystone_search" in {t["function"]["name"] for t in get_local_llm_tools()}
