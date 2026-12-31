"""Atlas and Genesis Tree plans from data/endgame_trees.json."""

import pytest

from app.tools import trade_price

from app.agent import BASE_SYSTEM_PROMPT, _describe_agy_tool
from app.endgame_trees import BRANCHES, plan_tree
from app.tool_guides import how_to_answer
from scripts.update_endgame_trees import branch_nodes, render_stats

ALL = [(tree, branch) for tree, branches in BRANCHES.items() for branch in branches]


def _connected(out):
    """Every node of a plan touches the start or a node taken before it."""
    have = {out["start"]}
    for node in out["take_in_this_order"]:
        assert have & set(node["next_to"]), node["name"]
        have.add(node["id"])


@pytest.mark.parametrize(("tree", "branch"), ALL)
def test_every_branch_lists_its_notables_with_their_cost(tree, branch):
    out = plan_tree(tree, branch)
    assert out["ok"] and out["points_in_branch"] > 0
    for node in out["notables"]:
        assert node["name"] and node["points_from_start"] >= 1
        assert node["stats"] or node["name"].endswith(" Womb")  # where the Wombgift goes
        assert not any(c in line for line in node["stats"] for c in "[]{}|")


def test_overview_names_all_branches():
    assert {b["branch"] for b in plan_tree("genesis")["branches"]} == {"amulet", "ring", "belt", "currency", "breachstone"}
    assert {"core", "breach", "delirium", "ritual", "expedition", "abyss", "incursion"} == {b["branch"] for b in plan_tree("atlas")["branches"]}


def test_amulet_plan_reaches_what_was_asked_with_connected_points():
    out = plan_tree("genesis", "amulet", wants=["Birthed Items always have a Resistance Modifier"])
    assert out["points"] == len(out["take_in_this_order"]) > 1
    assert {"Scarred Flesh", "Imbue the Body"} <= {n["name"] for n in out["take_in_this_order"] if n.get("for")}
    _connected(out)


def test_two_wishes_share_their_path_and_the_budget_is_kept():
    both = plan_tree("genesis", "amulet", wants=["Scarred Flesh", "Imbue the Body"])
    alone = sum(plan_tree("genesis", "amulet", wants=[w])["points"] for w in ("Scarred Flesh", "Imbue the Body"))
    assert both["points"] < alone
    _connected(both)
    short = plan_tree("genesis", "amulet", wants=["Scarred Flesh", "Imbue the Body"], points=both["points"] - 1)
    assert short["points"] <= both["points"] - 1 and short["out_of_points"]


def test_a_wish_that_matches_nothing_is_said():
    out = plan_tree("atlas", "breach", wants=["zzz nothing"])
    assert out["not_found"] == ["zzz nothing"] and not out["take_in_this_order"]


def test_wrong_names_get_the_right_ones():
    assert plan_tree("atlas", "fishing")["branches"]
    assert not plan_tree("atlas", "fishing")["ok"]


def test_stat_text_uses_the_matching_condition_and_format():
    table = [
        {"ids": ["a_%"], "English": [
            {"condition": [{"min": 1}], "format": ["#"], "index_handlers": [[]], "string": "{0}% increased [Foo|Bar]"},
            {"condition": [{"max": -1}], "format": ["#"], "index_handlers": [["negate"]], "string": "{0}% reduced [Foo]"},
        ]},
    ]
    assert render_stats({"a_%": 5}, table) == ["5% increased Bar"]
    assert render_stats({"a_%": -5}, table) == ["5% reduced Foo"]
    with pytest.raises(ValueError, match="unknown_stat"):
        render_stats({"unknown_stat": 1}, table)


def test_links_go_both_ways():
    groups = [{"passives": [{"hash": 1, "connections": [2]}, {"hash": 2, "connections": []}, {"hash": 9, "connections": []}]}]
    assert branch_nodes(groups, 2) == {1: {2}, 2: {1}}


def test_the_chat_knows_the_tool():
    assert "endgame-tree" in BASE_SYSTEM_PROMPT and "instil" in BASE_SYSTEM_PROMPT
    assert how_to_answer("endgame-tree", plan_tree("genesis", "amulet"))
    assert "tree" in _describe_agy_tool("run_command", {"CommandLine": "poe2_tool.py endgame-tree --tree atlas"}).lower()


def test_a_plan_names_its_source_so_that_no_wiki_page_is_made_up():
    out = plan_tree("atlas", "breach")
    assert out["source"] == "Path of Exile 2 game files"
    assert any("wiki" in rule for rule in how_to_answer("endgame-tree", out))


def test_the_breach_branch_says_what_each_wombgift_grows_into():
    note = plan_tree("atlas", "breach")["note"]
    for gift, item in (("Lavish", "currency"), ("Ornate", "amulet"), ("Banded", "belt"), ("Signet", "ring")):
        assert f"{gift}: {item}" in note
    assert "Breeding Program has no option for Revelatory" in note


# -- the player's own points, the map, official names ----------------------------------------------


@pytest.fixture()
def settings_file(tmp_path, monkeypatch):
    path = tmp_path / "app_settings.json"
    monkeypatch.setattr(trade_price, "SETTINGS_FILE", path)
    return path


def test_a_free_passive_costs_no_point():
    names = {n["name"] for n in plan_tree("atlas", "core")["notables"]}
    assert "Greater Gifts" not in names
    out = plan_tree("atlas", "core", wants=["Greater Gifts"])
    assert out["points"] == 0 and out["free"] == ["Greater Gifts"]


def test_a_plan_goes_on_from_the_points_already_taken():
    fresh = plan_tree("genesis", "amulet", wants=["Scarred Flesh"])
    ids = [n["id"] for n in fresh["take_in_this_order"]]
    out = plan_tree("genesis", "amulet", wants=["Scarred Flesh"], taken=ids[:3])
    assert [n["id"] for n in out["take_in_this_order"]] == ids[3:]
    assert out["already_taken"] == 3


def test_progress_is_kept_per_branch_and_only_connected_points_count(settings_file):
    from app.endgame_trees import progress, save_progress

    ids = [n["id"] for n in plan_tree("genesis", "amulet", wants=["Scarred Flesh"])["take_in_this_order"]]
    save_progress("genesis", "amulet", [*ids[:2], ids[-1], 999999], 7)
    assert progress("genesis", "amulet") == {"taken": ids[:2], "points": 7}
    save_progress("atlas", "breach", [], None)
    assert progress("genesis", "amulet")["points"] == 7
    assert progress("atlas", "breach") == {"taken": [], "points": None}


def test_the_map_has_every_passive_at_its_own_place():
    from app.endgame_trees import tree_map

    out = tree_map("en")
    for tree, branches in BRANCHES.items():
        assert {b["branch"] for b in out[tree]["branches"]} == set(branches)
        for branch in out[tree]["branches"]:
            places = {(n["x"], n["y"]) for n in branch["nodes"]}
            assert len(places) == len(branch["nodes"])
            ids = {n["id"] for n in branch["nodes"]}
            assert branch["start"] in ids and all(a in ids and b in ids for a, b in branch["links"])


def test_the_map_uses_the_games_own_turkish_text():
    from app.endgame_trees import tree_map

    out = tree_map("tr")
    assert out["genesis"]["title"] == "Yaratılış Ağacı"
    amulet = next(b for b in out["genesis"]["branches"] if b["branch"] == "amulet")
    assert amulet["title"] == "Kolye"
    node = next(n for n in amulet["nodes"] if n["name"] == "Scarred Flesh")
    assert node["local_name"] and node["local_name"] != "Scarred Flesh"
    # The game has no Turkish for these effects: they stay as its Turkish client shows them, in English
    assert node["stats"] == node["stats_en"]
    german = next(b for b in tree_map("de")["genesis"]["branches"] if b["branch"] == "amulet")
    texts = [n for n in german["nodes"] if n["stats"]]
    assert sum(n["stats"] != n["stats_en"] for n in texts) > 0.9 * len(texts)


def test_a_plan_gives_the_official_names_for_the_answer():
    out = plan_tree("genesis", "amulet", wants=["Scarred Flesh"], lang="tr")
    assert out["take_in_this_order"][-1]["local_name"]
    assert "local_name" not in plan_tree("genesis", "amulet", wants=["Scarred Flesh"])["take_in_this_order"][-1]
    # A wish may be the official name too
    local = out["take_in_this_order"][-1]["local_name"]
    assert plan_tree("genesis", "amulet", wants=[local], lang="tr")["points"] == out["points"]


def test_the_map_endpoint_keeps_the_points(settings_file):
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    out = client.get("/api/endgame-trees", params={"lang": "tr"}).json()
    assert out["genesis"]["title"] == "Yaratılış Ağacı"
    start = next(b for b in out["genesis"]["branches"] if b["branch"] == "amulet")
    first = next(b if a == start["start"] else a for a, b in start["links"] if start["start"] in (a, b))
    saved = client.put("/api/endgame-trees/genesis/amulet", json={"taken": [first], "points": 4})
    assert saved.json() == {"taken": [first], "points": 4}
    assert client.put("/api/endgame-trees/genesis/nothing", json={"taken": []}).status_code == 404
    assert client.put("/api/endgame-trees/genesis/amulet", json={"taken": [], "points": -1}).status_code == 422


def test_the_chat_tool_knows_the_saved_points(settings_file):
    from app.endgame_trees import plan_for_player, save_progress

    save_progress("genesis", "amulet", [], 3)
    out = plan_for_player("genesis", "amulet", ["Scarred Flesh"], None)
    assert out["points_available"] == 3 and out["points"] <= 3 and out["out_of_points"] == ["Scarred Flesh"]
    assert plan_for_player("genesis", "amulet", ["Scarred Flesh"], 20)["points"] > 3
