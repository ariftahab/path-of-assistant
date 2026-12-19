import base64
import zlib

from app.agent import _format_compact_build
from app.pob_parser import decode_pob_xml, parse_pob_xml

SAMPLE_POB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
  <Build level="78" className="Ranger" ascendClassName="Deadeye">
    <PlayerStat stat="CombinedDPS" value="145230.5" />
    <PlayerStat stat="Speed" value="3.42" />
    <PlayerStat stat="CritChance" value="42.5" />
    <PlayerStat stat="Life" value="2450" />
    <PlayerStat stat="EnergyShield" value="620" />
    <PlayerStat stat="Spirit" value="130" />
    <PlayerStat stat="TotalEHP" value="18420" />
    <PlayerStat stat="FireResist" value="75" />
    <PlayerStat stat="FireResistOverCap" value="18" />
    <PlayerStat stat="ColdResist" value="75" />
    <PlayerStat stat="ColdResistOverCap" value="5" />
    <PlayerStat stat="LightningResist" value="62" />
    <PlayerStat stat="ChaosResist" value="24" />
    <PlayerStat stat="Str" value="74" />
    <PlayerStat stat="Dex" value="210" />
    <PlayerStat stat="Int" value="95" />
  </Build>
  <Config activeConfigSet="1">
    <ConfigSet id="1" title="Endgame">
      <Input name="resistancePenalty" number="-60" />
      <Input name="enemyLevel" number="82" />
      <Input name="enemyIsBoss" string="Pinnacle" />
      <Input name="conditionEnemyShocked" boolean="true" />
      <Input name="useFrenzyCharges" boolean="false" />
    </ConfigSet>
  </Config>
  <Tree activeSpec="1">
    <Spec nodes="50459,4313,6789" />
  </Tree>
  <Skills activeSkillSet="1">
    <SkillSet id="1">
      <Skill enabled="true">
        <Gem nameSpec="Lightning Arrow" enabled="true" />
        <Gem nameSpec="Martial Tempo" gemId="SupportMartialTempo" enabled="true" />
        <Gem nameSpec="Primal Armament" gemId="SupportPrimalArmament" enabled="true" />
      </Skill>
    </SkillSet>
  </Skills>
  <Items activeItemSet="1">
    <Item id="1">
Rarity: RARE
Storm Song
Dualstring Bow
Item Level: 75
Physical Damage: 90-170
Attacks per Second: 1.50
Implicits: 1
Bow Attacks fire an additional Arrow
120% increased Physical Damage
+25% increased Attack Speed
    </Item>
    <ItemSet id="1">
      <Slot name="Weapon 1" itemId="1" />
    </ItemSet>
  </Items>
  <Notes>Early Endgame Deadeye</Notes>
</PathOfBuilding2>
"""


def test_pob_base64_zlib_decode_and_parse():
    compressed = zlib.compress(SAMPLE_POB_XML.encode("utf-8"))
    code = base64.urlsafe_b64encode(compressed).decode("ascii")

    xml_out = decode_pob_xml(code)
    parsed = parse_pob_xml(xml_out)

    assert parsed["class_name"] == "Ranger"
    assert parsed["ascendancy"] == "Deadeye"
    assert parsed["level"] == "78"
    assert "Deadeye" in parsed["title"]

    v0 = parsed["variants"][0]
    assert len(v0["items"]) == 1
    assert v0["items"][0]["slot"] == "mainHand"
    assert v0["items"][0]["name"] == "Storm Song"

    assert len(v0["skills"]) == 1
    assert v0["skills"][0]["name"] == "Lightning Arrow"
    assert len(v0["skills"][0]["supports"]) == 2
    assert v0["passives"]["total_selected"] == 3

    # Authoritative PoB2 PlayerStat extraction
    stats = parsed["pob_stats"]
    assert stats["offence"]["dps"] == 145230.5
    assert stats["offence"]["dps_source"] == "CombinedDPS"
    assert stats["defence"]["life"] == 2450
    assert stats["defence"]["energy_shield"] == 620
    assert stats["defence"]["spirit"] == 130
    assert stats["defence"]["ehp"] == 18420
    assert stats["resistances"]["fire"] == 75
    assert stats["resistances"]["fire_overcap"] == 18
    assert stats["resistances"]["lightning"] == 62
    assert stats["resistances"]["chaos"] == 24
    assert stats["attributes"] == {"str": 74, "dex": 210, "int": 95}

    # Active PoB2 Config extraction
    cfg = parsed["pob_config"]
    assert cfg["title"] == "Endgame"
    assert cfg["resistance_penalty"] == -60
    assert cfg["enemy_level"] == 82
    assert cfg["enemy_is_boss"] == "Pinnacle"
    assert cfg["inputs"]["conditionEnemyShocked"] is True
    assert "useFrenzyCharges" not in cfg["inputs"]

    # Prompt context formatting includes PoB2 calculated stats & config
    prompt_block = _format_compact_build(
        {
            "title": parsed["title"],
            "url": parsed["url"],
            "tags": parsed["tags"],
            "pob_stats": parsed["pob_stats"],
            "pob_config": parsed["pob_config"],
            "items": v0["items"],
            "skills": v0["skills"],
            "passives": v0["passives"],
        }
    )
    assert "PoB2 Calculated Stats" in prompt_block
    assert "145,230.5" in prompt_block
    assert "Fire: 75% (+18% overcap)" in prompt_block
    assert "Lightning: 62%" in prompt_block
    assert "Res Penalty: -60%" in prompt_block
    assert "Boss: Pinnacle" in prompt_block


def test_missing_resistance_penalty_is_pob2_endgame_default():
    """PoB2 leaves settings at their default out of the XML, so no penalty input means -60%."""
    build = '<PathOfBuilding2><Build level="45" className="Druid"/>{}</PathOfBuilding2>'

    only_other = parse_pob_xml(build.format('<Config><Input name="enemyLevel" number="45"/></Config>'))
    assert only_other["pob_config"]["resistance_penalty"] == -60
    all_default = parse_pob_xml(build.format('<Config activeConfigSet="1"><ConfigSet id="1" title="Default"/></Config>'))
    assert all_default["pob_config"]["resistance_penalty"] == -60
    act_one = parse_pob_xml(build.format('<Config><Input name="resistancePenalty" number="0"/></Config>'))
    assert act_one["pob_config"]["resistance_penalty"] == 0
    assert parse_pob_xml(build.format(""))["pob_config"] == {}
