from __future__ import annotations

import json
from urllib.parse import parse_qs, unquote, urlparse

from app.tools.trade import (
    build_trade_query,
    first_number,
    normalize_mod_text,
    pick_default_league,
    resolve_category,
    resolve_item_name,
    resolve_stat,
)

# Small offline slice of the official /api/trade2/data/* payloads.
DATA = {
    "leagues": [
        {"id": "Conquerors of Wraeclast", "realm": "poe2", "text": "Conquerors of Wraeclast"},
        {"id": "HC Conquerors of Wraeclast", "realm": "poe2", "text": "HC Conquerors of Wraeclast"},
        {"id": "Standard", "realm": "poe2", "text": "Standard"},
        {"id": "Hardcore", "realm": "poe2", "text": "Hardcore"},
    ],
    "stats": [
        {
            "id": "pseudo",
            "label": "Pseudo",
            "entries": [{"id": "pseudo.pseudo_total_life", "text": "+# total maximum Life", "type": "pseudo"}],
        },
        {
            "id": "explicit",
            "label": "Explicit",
            "entries": [
                {"id": "explicit.stat_3299347043", "text": "# to maximum Life", "type": "explicit"},
                {"id": "explicit.stat_983749596", "text": "#% increased maximum Life", "type": "explicit"},
                {"id": "explicit.stat_3372524247", "text": "#% to Fire Resistance", "type": "explicit"},
                {"id": "explicit.stat_3032590688", "text": "Adds # to # Physical Damage to Attacks", "type": "explicit"},
                {"id": "explicit.stat_2250533757", "text": "#% increased Movement Speed", "type": "explicit"},
                {"id": "explicit.stat_681332047", "text": "#% increased Attack Speed", "type": "explicit"},
                {"id": "explicit.stat_210067635", "text": "#% increased Attack Speed (Local)", "type": "explicit"},
            ],
        },
        {
            "id": "implicit",
            "label": "Implicit",
            "entries": [{"id": "implicit.stat_3299347043", "text": "# to maximum Life", "type": "implicit"}],
        },
    ],
    "items": [
        {
            "id": "weapon",
            "label": "Weapons",
            "entries": [
                {"type": "Sanctuary Sword", "text": "Greentusk Sanctuary Sword", "name": "Greentusk", "flags": {"unique": True}},
                {"type": "Arced Blade", "text": "Hiltless Arced Blade", "name": "Hiltless", "flags": {"unique": True}},
                {"type": "Runeforged Arced Blade", "text": "Hiltless Runeforged Arced Blade", "name": "Hiltless", "flags": {"unique": True}},
                {"type": "Corroded Blade", "text": "Corroded Blade"},
            ],
        }
    ],
    "filters": [
        {
            "id": "type_filters",
            "filters": [
                {
                    "id": "category",
                    "option": {
                        "options": [
                            {"id": None, "text": "Any"},
                            {"id": "weapon.onesword", "text": "One-Handed Sword"},
                            {"id": "weapon.twosword", "text": "Two-Handed Sword"},
                            {"id": "accessory.ring", "text": "Ring"},
                            {"id": "armour.boots", "text": "Boots"},
                        ]
                    },
                }
            ],
        }
    ],
}


def _decoded_payload(url: str) -> dict:
    parsed = urlparse(url)
    return json.loads(parse_qs(parsed.query)["q"][0])


def test_normalize_and_numbers():
    assert normalize_mod_text("+85 to maximum Life") == "# to maximum life"
    assert normalize_mod_text("# to maximum Life") == "# to maximum life"
    assert normalize_mod_text("+(10-15)% to Fire Resistance") == "#% to fire resistance"
    assert first_number("+85 to maximum Life") == 85
    assert first_number("Adds 3 to 7 Physical Damage to Attacks") == 5
    assert first_number("increased damage") is None


def test_resolve_stat_prefers_explicit_exact_match():
    hit = resolve_stat("+85 to maximum Life", DATA["stats"])
    assert hit["id"] == "explicit.stat_3299347043"
    assert hit["exact"] is True
    implicit = resolve_stat("+85 to maximum Life", DATA["stats"], "implicit")
    assert implicit["id"] == "implicit.stat_3299347043"


def test_resolve_stat_fuzzy_pseudo_and_ids():
    hit = resolve_stat("total maximum life", DATA["stats"], "pseudo")
    assert hit["id"] == "pseudo.pseudo_total_life"
    # Number placed after the words still counts as an exact (non-fuzzy) match.
    trailing = resolve_stat("total maximum Life 50", DATA["stats"], "pseudo")
    assert trailing["id"] == "pseudo.pseudo_total_life" and trailing["exact"] is True
    assert resolve_stat("explicit.stat_3372524247", DATA["stats"])["text"] == "#% to Fire Resistance"
    assert "error" in resolve_stat("completely unknown modifier", DATA["stats"])


def test_resolve_category_and_items():
    assert resolve_category("two hand sword", DATA["filters"]) == "weapon.twosword"
    assert resolve_category("Two-Handed Sword", DATA["filters"]) == "weapon.twosword"
    assert resolve_category("rings", DATA["filters"]) == "accessory.ring"
    assert resolve_category("2h sword", DATA["filters"]) == "weapon.twosword"
    assert resolve_category("nonsense", DATA["filters"]) is None
    assert resolve_item_name("greentusk", DATA["items"]) == {
        "kind": "unique", "name": "Greentusk", "types": ["Sanctuary Sword"],
    }
    assert resolve_item_name("Corroded Blade", DATA["items"]) == {"kind": "base", "type": "Corroded Blade"}


def test_default_league_skips_hardcore_and_standard():
    assert pick_default_league(DATA["leagues"]) == "Conquerors of Wraeclast"
    assert pick_default_league([{"id": "Standard", "realm": "poe2"}]) == "Standard"


def test_build_rare_weapon_query():
    out = build_trade_query(
        {
            "category": "Two-Handed Sword",
            "rarity": "rare",
            "min_pdps": 450,
            "max_level": 45,
            "stats": ["+80 to maximum Life"],
            "max_price": 5,
            "price_currency": "div",
        },
        DATA,
    )
    assert out["league"] == "Conquerors of Wraeclast"
    assert out["url"].startswith(
        "https://www.pathofexile.com/trade2/search/poe2/Conquerors%20of%20Wraeclast?q="
    )
    payload = _decoded_payload(out["url"])
    assert payload == out["query"]
    q = payload["query"]
    assert q["filters"]["type_filters"]["filters"]["category"] == {"option": "weapon.twosword"}
    assert q["filters"]["type_filters"]["filters"]["rarity"] == {"option": "rare"}
    assert q["filters"]["equipment_filters"]["filters"]["pdps"] == {"min": 450}
    assert q["filters"]["req_filters"]["filters"]["lvl"] == {"max": 45}
    assert q["filters"]["trade_filters"]["filters"]["price"] == {"max": 5, "option": "divine"}
    assert q["stats"][0]["filters"] == [
        {"id": "explicit.stat_3299347043", "disabled": False, "value": {"min": 80}}
    ]
    assert payload["sort"] == {"price": "asc"}
    assert out["warnings"] == []


def test_build_unique_query_and_warnings():
    out = build_trade_query({"item_name": "Hiltless", "corrupted": False, "stats": ["mystery mod"]}, DATA)
    q = out["query"]["query"]
    assert q["name"] == "Hiltless"
    assert q["type"] == "Arced Blade"
    assert q["filters"]["type_filters"]["filters"]["rarity"] == {"option": "unique"}
    assert q["filters"]["misc_filters"]["filters"]["corrupted"] == {"option": "false"}
    assert "stats" in q and q["stats"] == []
    assert any("several bases" in w for w in out["warnings"])
    assert any("mystery mod" in w for w in out["warnings"])

    picked = build_trade_query({"item_name": "Hiltless", "base_type": "Runeforged Arced Blade"}, DATA)
    assert picked["query"]["query"]["type"] == "Runeforged Arced Blade"
    assert not any("several bases" in w for w in picked["warnings"])


def test_explicit_min_max_override_text_number():
    out = build_trade_query({"stats": [{"text": "+10 to maximum Life", "min": 50, "max": 90}]}, DATA)
    assert out["query"]["query"]["stats"][0]["filters"][0]["value"] == {"min": 50, "max": 90}
    assert unquote(out["url"]).count('"min":50') == 1


def test_alias_only_used_when_its_category_exists():
    # 'helmet' maps to armour.helmet, which this data slice does not offer.
    assert resolve_category("helmet", DATA["filters"]) is None
    assert resolve_category("2h sword", DATA["filters"]) == "weapon.twosword"
    # Plain 'sword' is ambiguous (one- or two-handed), so it is not guessed.
    assert resolve_category("sword", DATA["filters"]) is None


def test_unique_with_other_rarity_is_forced_to_unique_with_warning():
    out = build_trade_query({"item_name": "Greentusk", "rarity": "rare"}, DATA)
    q = out["query"]["query"]
    assert q["filters"]["type_filters"]["filters"]["rarity"] == {"option": "unique"}
    assert any("is a unique" in w for w in out["warnings"])


def test_unique_base_is_case_insensitive_and_unknown_base_warns():
    picked = build_trade_query({"item_name": "Hiltless", "base_type": "runeforged arced blade"}, DATA)
    assert picked["query"]["query"]["type"] == "Runeforged Arced Blade"
    wrong = build_trade_query({"item_name": "Greentusk", "base_type": "Corroded Blade"}, DATA)
    assert wrong["query"]["query"]["type"] == "Sanctuary Sword"
    assert any("does not exist on base" in w for w in wrong["warnings"])


def test_negative_values_keep_their_sign():
    assert first_number("-10% to Fire Resistance") == -10


def test_weapon_search_uses_the_local_twin_of_a_mod():
    bow = build_trade_query({"category": "Two-Handed Sword", "stats": ["12% increased Attack Speed"]}, DATA)
    assert bow["query"]["query"]["stats"][0]["filters"][0]["id"] == "explicit.stat_210067635"
    assert bow["resolved_stats"][0]["matched"] == "#% increased Attack Speed (Local)"
    ring = build_trade_query({"category": "ring", "stats": ["12% increased Attack Speed"]}, DATA)
    assert ring["query"]["query"]["stats"][0]["filters"][0]["id"] == "explicit.stat_681332047"
    no_category = build_trade_query({"stats": ["12% increased Attack Speed"]}, DATA)
    assert no_category["query"]["query"]["stats"][0]["filters"][0]["id"] == "explicit.stat_681332047"
    # A stat without a local twin is unchanged on weapons
    life = build_trade_query({"category": "Two-Handed Sword", "stats": ["+80 to maximum Life"]}, DATA)
    assert life["query"]["query"]["stats"][0]["filters"][0]["id"] == "explicit.stat_3299347043"


def test_turkish_game_text_is_translated_with_the_games_own_table():
    # Lines exactly as the Turkish client shows them (data/item_text_turkish.json).
    out = build_trade_query(
        {
            "category": "Yüzük",
            "stats": ["Maksimum cana +60", "Ateş Direncine +%30"],
        },
        DATA,
    )
    payload = _decoded_payload(out["url"])
    assert payload["query"]["filters"]["type_filters"]["filters"]["category"] == {"option": "accessory.ring"}
    stats = payload["query"]["stats"][0]["filters"]
    assert stats == [
        {"id": "explicit.stat_3299347043", "disabled": False, "value": {"min": 60}},
        {"id": "explicit.stat_3372524247", "disabled": False, "value": {"min": 30}},
    ]
    assert out["resolved_stats"][0]["translated"] == "+60 to maximum Life"
    assert out["unresolved"] == []
    assert {"from": "Yüzük", "to": "Rings"} in out["translations"]


def test_turkish_unique_and_category_names():
    out = build_trade_query({"item_name": "Yeşildiş", "category": "çift elli kılıç"}, DATA)
    payload = _decoded_payload(out["url"])
    assert payload["query"]["name"] == "Greentusk"
    assert payload["query"]["filters"]["type_filters"]["filters"]["category"] == {"option": "weapon.twosword"}
    assert out["unresolved"] == []


def test_unmatched_filters_are_listed_as_unresolved():
    out = build_trade_query(
        {"category": "кольцо", "item_name": "Nope", "stats": ["+60 zu maximalem Leben", "+60 to maximum Life"]},
        DATA,
    )
    assert out["unresolved"] == ["item_name: Nope", "category: кольцо", "stat: +60 zu maximalem Leben"]
    assert len(out["resolved_stats"]) == 1


def test_turkish_names_ignore_dotted_and_dotless_i_case():
    from app.tools.trade import translate_game_name

    for typed in ("İşlenmemiş Yetenek Taşı", "işlenmemiş yetenek taşı", "İŞLENMEMİŞ YETENEK TAŞI", "IŞLENMEMIŞ YETENEK TAŞI"):
        assert translate_game_name(typed, "category") == "Uncut Skill Gems", typed
    assert translate_game_name("yüzükler", "category") == "Rings"
    assert translate_game_name("YEŞİLDİŞ", "item") == "Greentusk"
