from __future__ import annotations

import asyncio

import mcp_server


EXPECTED_TOOLS = {
    "poe2_tree_search",
    "poe2_tree_path",
    "poe2_tree_nearby",
    "poe2_wiki_search",
    "poe2_wiki_page",
    "poe2_query_items",
    "poe2_query_skills",
    "poe2_parse_items",
    "poe2_import_pob",
    "poe2_list_local_pob_builds",
    "poe2_import_local_pob",
    "poe2_parse_mobalytics",
    "poe2_trade_search_link",
    "poe2_trade_price",
}

SAMPLE_WEAPON = """Item Class: Bows
Rarity: Rare
Storm Song
Expert Dualstring Bow
--------
Physical Damage: 85-160 (augmented)
Lightning Damage: 12-180 (augmented)
Critical Hit Chance: 6.50%
Attacks per Second: 1.40
--------
Requirements:
Level: 72
--------
Item Level: 78
--------
+40% to Fire Resistance
+35% to Cold Resistance
"""


def test_mcp_tools_registered():
    tools = asyncio.run(mcp_server.mcp.list_tools())
    names = {t.name for t in tools}
    assert EXPECTED_TOOLS.issubset(names)


def test_mcp_tool_schemas_and_annotations_complete():
    tools = asyncio.run(mcp_server.mcp.list_tools())
    for tool in tools:
        assert tool.title, f"{tool.name} missing title"
        assert tool.description and not tool.description.startswith(" "), (
            f"{tool.name} has empty or leading-space description"
        )
        assert "\n    " not in tool.description, f"{tool.name} has indented description lines"
        assert tool.annotations is not None, f"{tool.name} missing annotations"
        ann = tool.annotations.model_dump(by_alias=True)
        assert ann["readOnlyHint"] is True, f"{tool.name} should be readOnlyHint=True"
        assert ann["destructiveHint"] is False, f"{tool.name} should be destructiveHint=False"
        assert ann["idempotentHint"] is True, f"{tool.name} should be idempotentHint=True"
        assert isinstance(ann["openWorldHint"], bool), f"{tool.name} missing openWorldHint"

        schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
        for param_name, param_schema in (schema.get("properties") or {}).items():
            assert param_schema.get("description"), (
                f"{tool.name}.{param_name} missing JSON schema description"
            )


def test_mcp_tree_search_and_path():
    search = mcp_server.poe2_tree_search(query="Chaos Inoculation", node_type="keystone", limit=5)
    assert "results" in search
    assert any("Chaos Inoculation" in (m.get("name") or "") for m in search["results"])

    path = mcp_server.poe2_tree_path(start="Witch", targets=["Chaos Inoculation"])
    assert "error" not in path
    assert path.get("total_passive_points", 0) > 0


def test_mcp_tree_nearby():
    nearby = mcp_server.poe2_tree_nearby(anchor="Witch", max_distance=8, limit=5)
    assert "error" not in nearby
    assert len(nearby.get("nearby_nodes", [])) > 0


def test_mcp_parse_items():
    res = mcp_server.poe2_parse_items(SAMPLE_WEAPON)
    assert res["count"] == 1
    item = res["items"][0]
    assert item["name"] == "Storm Song"
    assert item["dps"]["total_dps"] > 0
    assert item["resistances"]["fire"] == 40
    assert item["resistances"]["cold"] == 35


def test_mcp_list_local_pob_builds():
    res = mcp_server.poe2_list_local_pob_builds()
    assert "count" in res
    assert isinstance(res["builds"], list)
    assert res["count"] == len(res["builds"])
