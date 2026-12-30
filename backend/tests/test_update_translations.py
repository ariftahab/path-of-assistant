"""The daily refresh of the translation files."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import update_translations as up  # noqa: E402


@pytest.mark.parametrize("head", [b"\x02" + b"\0" * 33 + b"\x28", b"\x02" + b"\0" * 32 + b"\x28"])
def test_game_version_from_the_patch_server(head):
    url = "https://patch-poe2.poecdn.com/1.0.1.2.2/"
    assert up.parse_patch_reply(head + url.encode("utf-16-le")) == "1.0.1.2.2"
    with pytest.raises(ValueError):
        up.parse_patch_reply(head)


def test_lost_text_is_noticed():
    names = {f"en{i}": "x" for i in range(100)}
    fewer = dict(list(names.items())[:80])
    old = {"ko": {"names": names, "stats": [["a", "b"]] * 100}}
    assert up.lost_text(old, old) == []
    assert up.lost_text(old, {"ko": {"names": fewer, "stats": old["ko"]["stats"]}}) == ["ko/names: 100 -> 80"]
    assert up.lost_text(old, {"ko": {"names": names}}) == ["ko/stats: 100 -> 0"]
    # class_text.json has no tables below the language; a shorter untranslated list is good news
    assert up.lost_text({"tr": names}, {"tr": fewer}) == ["tr: 100 -> 80"]
    assert up.lost_text({"english_only_stats": ["a"] * 100}, {"english_only_stats": ["a"] * 50}) == []


def test_every_shipped_language_is_refreshed():
    shipped = {p.name for p in up.DATA_DIR.glob("item_text_*.json")}
    assert shipped == {up.items.output_name(language) for language in up.LANGUAGES.values()}


def test_stats_of_the_same_length_are_always_written_in_the_same_order(tmp_path):
    from scripts import update_item_translations as items

    # The game has these in English only; a set gives them in another order on every run
    stats = [f"Stat {a}{b}" for a in "zyxwv" for b in "edcba"] + ["A longer stat"]
    csd = tmp_path / "files" / "data@statdescriptions@stat_descriptions.csd"
    csd.parent.mkdir()
    csd.write_text(
        "".join(f'description\n\t1 stat_{i}\n\t1\n\t\t# "{s}"\n' for i, s in enumerate(stats)), encoding="utf-16-le"
    )
    for language in ("English", "Turkish"):
        folder = tmp_path / "tables" / language
        folder.mkdir(parents=True)
        for table in ("ClientStrings", "ItemClasses", "BaseItemTypes", "Words"):
            (folder / f"{table}.json").write_text("[]", encoding="utf-8")

    assert items.build(tmp_path, "Turkish")["english_only_stats"] == ["A longer stat", *sorted(stats[:-1])]
