from __future__ import annotations

import asyncio

import pytest

from app import item_translate
from app.item_translate import (
    clean_reply,
    is_english_item,
    item_numbers,
    strip_advanced_headers,
    translate_item_to_english,
    validate_translation,
)

TURKISH_HELM = """Eşya Sınıfı: Başlık
Nadirlik: Nadir
Zebella Güneşlik
Asker Büyük Miğferi
--------
Zırh: 154 (augmented)
--------
Gerektirdiği: Seviye 12, 19 Kuv
--------
Eşya Seviyesi: 19
--------
{ Ön Ek Değiştirici "Çivili" (Kademe: 7) — Zırh }
Zırha +52(28-56)
{ Ön Ek Değiştirici "Pekiştirilmiş" (Kademe: 7) — Zırh }
%17(15-26) zırh artışı
Yıldırım Direncine %+7(6-10)
"""

ENGLISH_HELM = """Item Class: Helmets
Rarity: Rare
Zebella Sunshade
Soldier Greathelm
--------
Armour: 154 (augmented)
--------
Requires: Level 12, 19 Str
--------
Item Level: 19
--------
+52(28-56) to Armour
17(15-26)% increased Armour
+7(6-10)% to Lightning Resistance"""


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(item_translate, "CACHE_PATH", tmp_path / "item_translations.json")
    monkeypatch.setattr(item_translate, "_cache", None)


@pytest.fixture
def no_game_table(monkeypatch):
    """Make the game text table miss, so the LLM path runs."""
    monkeypatch.setattr(item_translate, "translate_item_offline", lambda text, language="turkish": {"ok": False})


def _runner(reply: str | None, calls: list[str] | None = None):
    async def run(prompt: str, timeout: int) -> str | None:
        if calls is not None:
            calls.append(prompt)
        return reply

    return run


def test_detects_english_and_strips_tier_lines():
    assert is_english_item(ENGLISH_HELM) is True
    assert is_english_item(TURKISH_HELM) is False
    stripped = strip_advanced_headers(TURKISH_HELM)
    assert "Kademe" not in stripped and "Zırha +52(28-56)" in stripped


def test_numbers_ignore_decimal_comma_and_order():
    assert item_numbers("Saniye Başına Saldırı: 1,50") == item_numbers("Attacks per Second: 1.50")
    assert item_numbers("%17 artış, +52") == item_numbers("+52 and 17% increased")


def test_validation_accepts_faithful_translation():
    source = strip_advanced_headers(TURKISH_HELM)
    assert validate_translation(source, ENGLISH_HELM) == []


def test_validation_rejects_changed_numbers_and_structure():
    source = strip_advanced_headers(TURKISH_HELM)
    wrong_number = ENGLISH_HELM.replace("+52(28-56)", "+62(28-56)")
    problems = validate_translation(source, wrong_number)
    assert any("missing 52" in p and "added 62" in p for p in problems)
    merged_sections = ENGLISH_HELM.replace("--------\nItem Level", "Item Level")
    assert any("sections" in p for p in validate_translation(source, merged_sections))
    assert validate_translation(source, "Sure! Here is the item.") != []


def test_clean_reply_drops_fences_and_chatter():
    reply = "Here you go:\n```text\n" + ENGLISH_HELM + "\n```\n"
    assert clean_reply(reply) == ENGLISH_HELM


def test_translate_uses_cli_once_then_cache(no_game_table):
    calls: list[str] = []
    first = asyncio.run(translate_item_to_english(TURKISH_HELM, runner=_runner(ENGLISH_HELM, calls)))
    assert first == {"ok": True, "text": ENGLISH_HELM, "cached": False, "source": "ai cli"}
    assert "Kademe" not in calls[0]  # tier lines never reach the CLI
    second = asyncio.run(translate_item_to_english(TURKISH_HELM, runner=_runner(None, calls)))
    assert second["ok"] is True and second["cached"] is True and second["source"] == "ai cli"
    assert len(calls) == 1


def test_translate_rejects_bad_reply_and_skips_english(no_game_table):
    bad = asyncio.run(
        translate_item_to_english(TURKISH_HELM, runner=_runner(ENGLISH_HELM.replace("154", "145")))
    )
    assert bad["ok"] is False and "numbers changed" in bad["error"]
    none = asyncio.run(translate_item_to_english(TURKISH_HELM, runner=_runner(None)))
    assert none["ok"] is False
    calls: list[str] = []
    english = asyncio.run(translate_item_to_english(ENGLISH_HELM, runner=_runner("x", calls)))
    assert english["ok"] is True and calls == []


ENGLISH_BOW = """Item Class: Bows
Rarity: Rare
Sulphur Glint
Dualstring Bow
--------
Physical Damage: 24-43 (augmented)
Fire Damage: 9-18 (fire)
Critical Hit Chance: 5.00%
Attacks per Second: 1.29 (augmented)
--------
Requires: Level 28, 52 Dex
--------
Item Level: 28
--------
Adds 5(4-6) to 8(7-11) Physical Damage
+75(61-84) to Accuracy Rating
Adds 9(7-11) to 18(13-19) Fire Damage
12(11-13)% increased Attack Speed"""


def test_weapon_base_that_fits_the_shown_damage_passes():
    from app.item_translate import verify_weapon_base

    assert verify_weapon_base(ENGLISH_BOW) == (ENGLISH_BOW, None, None)


def test_wrong_weapon_base_is_corrected_from_the_shown_damage():
    # 'Çift Kirişli Yay' was once translated as Gemini Bow (39-72 base): only Dualstring Bow fits 24-43.
    from app.item_translate import verify_weapon_base

    text, note, problem = verify_weapon_base(ENGLISH_BOW.replace("Dualstring Bow", "Gemini Bow"))
    assert problem is None
    assert "Dualstring Bow" in text and "Gemini Bow" not in text
    assert "Gemini Bow" in note


def test_weapon_whose_damage_fits_no_base_is_rejected():
    from app.item_translate import verify_weapon_base

    _text, _note, problem = verify_weapon_base(ENGLISH_BOW.replace("24-43", "124-143"))
    assert problem and "does not match" in problem


def test_non_weapons_skip_the_base_check():
    from app.item_translate import verify_weapon_base

    assert verify_weapon_base(ENGLISH_HELM) == (ENGLISH_HELM, None, None)


TURKISH_BOW = """Eşya Sınıfı: Yay
Nadirlik: Nadir
Kükürt Esinti
Çift Kirişli Yay
--------
Fiziksel Hasar: 24-43 (augmented)
Ateş Hasarı: 9-18 (fire)
Kritik Vuruş Şansı: 5.00%
Saniye Başına Saldırı: 1.29 (augmented)
--------
Gerektirdiği: Seviye 28, 52 Çvk
--------
Eşya Seviyesi: 28
--------
Adds 5(4-6) to 8(7-11) Physical Damage
İsabet oranına +75(61-84)
Adds 9(7-11) to 18(13-19) Fire Damage
Saldırı hızında %12(11-13) artış
"""


def test_game_table_translates_real_turkish_items_without_the_cli():
    from app.item_translate import translate_item_offline

    helm = translate_item_offline(TURKISH_HELM)
    assert helm["ok"] is True and helm["source"] == "game data"
    assert helm["text"] == ENGLISH_HELM.replace("Zebella Sunshade", "Zebella Güneşlik")
    bow = translate_item_offline(TURKISH_BOW)
    assert bow["ok"] is True
    assert bow["text"] == ENGLISH_BOW.replace("Sulphur Glint", "Kükürt Esinti")

    calls: list[str] = []
    out = asyncio.run(translate_item_to_english(TURKISH_BOW, runner=_runner("x", calls)))
    assert out["ok"] is True and out["source"] == "game data" and calls == []


def test_game_table_reports_lines_it_does_not_know():
    from app.item_translate import translate_item_offline

    out = translate_item_offline(TURKISH_HELM + "Tamamen uydurma bir satır\n")
    assert out["ok"] is False and out["unknown"] == ["Tamamen uydurma bir satır"]


def test_game_table_unit_templates():
    from app.item_text_table import ItemTextTable

    table = ItemTextTable({
        "stats": [["Maksimum cana {0:+d}", "{0:+d} to maximum Life"],
                  ["{0} ile {1} arası Ateş Hasarı ekler", "Adds {0} to {1} Fire Damage"]],
        "english_only_stats": ["Adds {0} to {1} Physical Damage"],
        "item_classes": {"Yüzük": "Rings"},
        "base_types": {"Altın Yüzük": "Gold Ring"},
        "labels": {"Eşya Sınıfı": "Item Class", "Nadirlik": "Rarity", "Büyülü": "Magic"},
    })
    assert table.mod_line("Maksimum cana +85(80-89)") == "+85(80-89) to maximum Life"
    assert table.mod_line("3 ile 7 arası Ateş Hasarı ekler") == "Adds 3 to 7 Fire Damage"
    assert table.mod_line("Adds 1 to 4 Physical Damage") == "Adds 1 to 4 Physical Damage"
    assert table.mod_line("Maksimum mana +20") is None
    text, unknown = table.translate("Eşya Sınıfı: Yüzük\nNadirlik: Büyülü\nParlak Altın Yüzük\n--------\nMaksimum cana +20")
    assert unknown == []
    assert text == "Item Class: Rings\nRarity: Magic\nParlak Gold Ring\n--------\n+20 to maximum Life"


def _quality_bow(base: str = "Dualstring Bow") -> str:
    # Dualstring Bow is 19-35 at 1.15 aps: 150% increased and 20% quality give 57-105 in game and PoB2
    return f"""Item Class: Bows
Rarity: Rare
Sulphur Glint
{base}
--------
Quality: +20% (augmented)
Physical Damage: 57-105 (augmented)
Critical Hit Chance: 5.00%
Attacks per Second: 1.15
--------
Item Level: 28
--------
150% increased Physical Damage"""


def test_quality_weapon_passes_the_base_check():
    from app.item_translate import verify_weapon_base
    from app.weapon_dps import load_weapon_bases

    base = load_weapon_bases()["Dualstring Bow"]
    assert (base["physical_min"], base["physical_max"], base["attacks_per_second"]) == (19, 35, 1.15)
    text = _quality_bow()
    assert verify_weapon_base(text) == (text, None, None)


def test_base_correction_note_reaches_the_caller_and_the_cache(no_game_table):
    wrong = _quality_bow("Gemini Bow")
    source = TURKISH_BOW  # any non-English text: the runner's reply is what gets checked
    reply = wrong
    # the numbers of the reply must match the source, so translate the same item from "Turkish"
    source = wrong.replace("Item Class: Bows", "Eşya Sınıfı: Yay").replace("Rarity: Rare", "Nadirlik: Nadir")
    first = asyncio.run(translate_item_to_english(source, runner=_runner(reply)))
    assert first["ok"] is True and "Dualstring Bow" in first["text"]
    assert "Gemini Bow" in first["note"] and "Dualstring Bow" in first["note"]
    cached = asyncio.run(translate_item_to_english(source, runner=_runner(None)))
    assert cached["cached"] is True and cached["note"] == first["note"]


def test_trailing_tags_are_set_aside_for_the_lookup_and_put_back():
    from app.item_text_table import ItemTextTable, split_trailing_tags

    assert split_trailing_tags("12% increased Attack Speed (rune)") == ("12% increased Attack Speed", " (rune)")
    assert split_trailing_tags("Zırha +52(28-56)") == ("Zırha +52(28-56)", "")
    assert split_trailing_tags("(implicit)") == ("(implicit)", "")
    table = ItemTextTable({
        "stats": [["Maksimum cana {0:+d}", "{0:+d} to maximum Life"],
                  ["Saldırı hızında %{0} artış", "{0}% increased Attack Speed"]],
        "english_only_stats": ["Adds {0} to {1} Physical Damage"],
    })
    for tag in ("implicit", "rune", "enchant", "fractured", "desecrated", "crafted", "augmented"):
        assert table.mod_line(f"Maksimum cana +85(80-89) ({tag})") == f"+85(80-89) to maximum Life ({tag})"
    assert table.mod_line("Saldırı hızında %12 artış (rune) (implicit)") == "12% increased Attack Speed (rune) (implicit)"
    assert table.mod_line("Adds 1 to 4 Physical Damage (rune)") == "Adds 1 to 4 Physical Damage (rune)"
    assert table.mod_line("Maksimum cana +85 (uydurma)") is None  # not a tag the client prints


def test_tagged_turkish_item_translates_without_the_cli():
    from app.item_translate import translate_item_offline

    tagged = TURKISH_BOW.replace("Saldırı hızında %12(11-13) artış", "Saldırı hızında %12(11-13) artış (rune)")
    tagged = tagged.replace("İsabet oranına +75(61-84)", "İsabet oranına +75(61-84) (implicit)")
    out = translate_item_offline(tagged)
    assert out["ok"] is True and out["source"] == "game data"
    assert "+75(61-84) to Accuracy Rating (implicit)" in out["text"]
    assert "12(11-13)% increased Attack Speed (rune)" in out["text"]


def test_decimal_comma_in_property_values_only():
    from app.item_text_table import normalise_decimal_commas
    from app.item_translate import translate_item_offline

    assert normalise_decimal_commas("Attacks per Second: 1,29 (augmented)") == "Attacks per Second: 1.29 (augmented)"
    assert normalise_decimal_commas("Critical Hit Chance: 5,5%") == "Critical Hit Chance: 5.5%"
    # thousands separators and list commas stay
    assert normalise_decimal_commas("Armour: 1,234") == "Armour: 1,234"
    assert normalise_decimal_commas("Requires: Level 28, 52 Dex") == "Requires: Level 28, 52 Dex"
    # mod lines are never touched
    assert normalise_decimal_commas("+1,234 to Armour") == "+1,234 to Armour"
    assert normalise_decimal_commas("Adds 1,5 to 2,5 Fire Damage") == "Adds 1,5 to 2,5 Fire Damage"

    comma = TURKISH_BOW.replace("Saniye Başına Saldırı: 1.29", "Saniye Başına Saldırı: 1,29")
    comma = comma.replace("Kritik Vuruş Şansı: 5.00%", "Kritik Vuruş Şansı: 5,00%")
    out = translate_item_offline(comma)
    assert out["ok"] is True
    assert "Attacks per Second: 1.29 (augmented)" in out["text"]
    assert "Critical Hit Chance: 5.00%" in out["text"]


def test_cli_is_not_asked_when_the_exact_base_does_not_fit(monkeypatch):
    from app.item_translate import translate_item_offline

    # The table names 'Çift Kirişli Yay' exactly, so a damage line no base explains is not a
    # translation problem the AI CLI could fix.
    odd = TURKISH_BOW.replace("Fiziksel Hasar: 24-43", "Fiziksel Hasar: 124-143")
    offline = translate_item_offline(odd)
    assert offline["ok"] is False and offline["cli_can_help"] is False
    calls: list[str] = []
    out = asyncio.run(translate_item_to_english(odd, runner=_runner("x", calls)))
    assert out["ok"] is False and "does not match the damage" in out["error"]
    assert calls == []
    # Unknown lines are something the CLI can help with
    unknown = translate_item_offline(TURKISH_HELM + "Tamamen uydurma bir satır\n")
    assert unknown["cli_can_help"] is True


TURKISH_BRAMBLEJACK = """Eşya Sınıfı: Gövde Zırhı
Nadirlik: Eşsiz
Dikenyaka
Paslı Göğüslük
--------
Zırh: 45
--------
Eşya Seviyesi: 26
--------
{ Eşsiz Değiştirici — Can }
Maksimum cana +84(60-100)
{ Eşsiz Değiştirici }
Sersemletme Eşiğine +82(60-100)
{ Eşsiz Değiştirici — Kaçınma }
Düşman saldırılarından kaçınılamaz — Ölçeklenemeyen Değer
{ Eşsiz Değiştirici — Hasar, Fiziksel }
Alınan Yakın Dövüş Fiziksel Hasarının %250 kadarı saldırgana yansıtılır
{ Eşsiz Değiştirici — Can }
Regenerate 5% of maximum Life per second while Surrounded
--------
It is safer to be feared than to be loved.
"""


def test_unique_with_flavour_text_and_unscalable_mod_needs_no_cli():
    from app.item_translate import translate_item_offline

    out = translate_item_offline(TURKISH_BRAMBLEJACK)
    assert out["ok"] is True and out["source"] == "game data"
    assert "Rarity: Unique\nBramblejack\nRusted Cuirass\n" in out["text"]
    assert "Cannot Evade Enemy Attacks — Unscalable Value" in out["text"]


def test_unknown_mod_of_a_unique_is_not_taken_for_flavour_text():
    from app.item_translate import translate_item_offline

    line = "Tamamen uydurma bir satır"
    in_mods = translate_item_offline(TURKISH_BRAMBLEJACK.replace("--------\nIt is", f"{line}\n--------\nIt is"))
    assert in_mods["unknown"] == [line]
    # its own section before the flavour text (an implicit section above it): still reported
    own_section = translate_item_offline(TURKISH_BRAMBLEJACK.replace("--------\nIt is", f"--------\n{line}\n--------\nIt is"))
    assert own_section["unknown"] == [line]
    # only uniques have flavour text
    rare = translate_item_offline(TURKISH_HELM + f"--------\n{line}\n")
    assert rare["unknown"] == [line]


def test_rune_sockets_need_no_cli():
    from app.item_translate import translate_item_offline

    for sockets in ("S", "S S"):
        item = TURKISH_HELM.replace("Eşya Seviyesi: 19", f"Yuva: {sockets}\n--------\nEşya Seviyesi: 19")
        out = translate_item_offline(item)
        assert out["ok"] is True
        assert f"\nSockets: {sockets}\n" in out["text"]


def test_cli_answer_keeps_the_names_and_mods_the_game_table_knows():
    # The CLI once answered 'Thornhide / Rusted Breastplate', a base PoB2 does not have
    source = TURKISH_BRAMBLEJACK.replace("--------\nIt is", "Tamamen uydurma bir satır\n--------\nIt is")
    reply = """Item Class: Body Armours
Rarity: Unique
Thornhide
Rusted Breastplate
--------
Armour: 45
--------
Item Level: 26
--------
+84(60-100) to maximum Life
+82(60-100) to Stun Threshold
Cannot Evade Enemy Attacks — Unscalable Value
Reflects 250% of Melee Physical Damage taken to Attacker
Regenerate 5% of maximum Life per second while Surrounded
A completely made up line
--------
It is safer to be feared than to be loved."""
    first = asyncio.run(translate_item_to_english(source, runner=_runner(reply)))
    assert first["ok"] is True and first["source"] == "ai cli"
    assert "Rarity: Unique\nBramblejack\nRusted Cuirass\n" in first["text"]
    assert "250% of Melee Physical Damage taken reflected to Attacker" in first["text"]
    assert "A completely made up line" in first["text"]

    # An answer cached before this check is corrected when it is read
    key = item_translate._cache_key(strip_advanced_headers(source))
    item_translate._cache_put(key, reply)
    cached = asyncio.run(translate_item_to_english(source, runner=_runner(None)))
    assert cached["cached"] is True and cached["text"] == first["text"]


def test_cli_answer_with_a_dropped_line_still_gets_the_known_base():
    source = TURKISH_HELM + "Tamamen uydurma bir satır\n"
    reply = ENGLISH_HELM.replace("Soldier Greathelm", "Soldier's Great Helmet") + "\nMade up\nOne more line"
    out = asyncio.run(translate_item_to_english(source, runner=_runner(reply)))
    assert out["ok"] is True and "\nSoldier Greathelm\n" in out["text"]
