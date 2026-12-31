"""Build one UI language of the gem, passive, class and item name texts in data/.

The files map a UI language code ('ja', 'ko', ...) to the game's own text:

    gem_text.json      names         English skill name -> local    (ActiveSkills.DisplayedName)
                       descriptions  English text -> local          (ActiveSkills.Description,
                                                                     GemEffects.SupportText)
                       stats         [local template, English template]
                                     (gem_stat_descriptions.csd + skill_stat_descriptions.csd)
    passive_text.json  names         English node name -> local     (PassiveSkills.Name; the
                                     English side keeps its raw markup, as tree.json has it)
                       stats         [local template, English template]
                                     (passive_skill_stat_descriptions.csd, and the texts of
                                     several lines in stat_descriptions.csd)
    class_text.json    English class or ascendancy name -> local   (Characters.Name, Ascendancy.Name)
    name_text.json     formats       how rare and magic names are put together (ClientStrings)
                       first, second words of a rare name          (Words, word lists 1 and 2)
                       prefixes, suffixes  of a magic name         (Mods.Name)
                       bases         English base type -> [local, grammatical form]
                                     (BaseItemTypes; words keep their <if:MS>{..} variants)

    endgame_text.json  labels        names of the Atlas trees and Genesis Tree branches (ClientStrings)
                       stats         [local template, English template] (ENDGAME_STAT_FILES)

Text the game leaves untranslated (local == English) is left out. When one English text has
several translations the first row wins for gems and the last one for passive nodes, as in the
languages already in the files.

Used by update_translations.py, which downloads the game files and writes data/.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from update_item_translations import clean_game_text, parse_stat_descriptions


def _read_csd(export: Path, name: str) -> str:
    raw = (export / "files" / f"data@statdescriptions@{name}.csd").read_bytes()
    text = raw.decode("utf-16-le") if raw[:2] == b"\xff\xfe" or raw[1:2] == b"\x00" else raw.decode("utf-8")
    return text.lstrip("\ufeff")


def _stats(
    export: Path, language: str, names: tuple[str, ...], multiline_from: tuple[str, ...] = ()
) -> list[list[str]]:
    """Unique [local, English] templates of the files, longest English text first.

    ``multiline_from`` names files of which only the texts of several lines are wanted.
    """
    seen: dict[tuple[str, str], None] = {}
    for name in names:
        for local, en in parse_stat_descriptions(_read_csd(export, name), language)[0]:
            seen.setdefault((local, en))
    for name in multiline_from:
        for local, en in parse_stat_descriptions(_read_csd(export, name), language, multiline=True)[0]:
            if "\n" in en:
                seen.setdefault((local, en))
    return [list(pair) for pair in sorted(seen, key=lambda p: -len(p[1]))]


def _texts(export: Path, language: str, table: str, column: str) -> dict[str, str]:
    """English -> local text of one table column; the rows of both exports line up."""
    en_rows, local_rows = (
        json.loads((export / "tables" / lang / f"{table}.json").read_text(encoding="utf-8"))
        for lang in ("English", language)
    )
    if len(en_rows) != len(local_rows):
        raise SystemExit(f"{table}: English and {language} have a different number of rows")
    raw_names = table == "PassiveSkills"  # looked up with the names of tree.json, markup included
    out: dict[str, str] = {}
    for a, b in zip(en_rows, local_rows):
        en, local = str(a.get(column) or "").strip(), clean_game_text(str(b.get(column) or ""))
        if not raw_names:
            en = clean_game_text(en)
        if not en or not local or en == local:
            continue
        if raw_names:
            out[en] = local
        else:
            out.setdefault(en, local)
    return out


def build_gems(export: Path, language: str) -> dict:
    descriptions = _texts(export, language, "ActiveSkills", "Description")
    for en, local in _texts(export, language, "GemEffects", "SupportText").items():
        descriptions.setdefault(en, local)
    return {
        "names": _texts(export, language, "ActiveSkills", "DisplayedName"),
        "descriptions": descriptions,
        "stats": _stats(export, language, ("gem_stat_descriptions", "skill_stat_descriptions")),
    }


def build_passives(export: Path, language: str) -> dict:
    return {
        "names": _texts(export, language, "PassiveSkills", "Name"),
        # The other passive stats come from item_text_<language>.json, which has single lines only
        "stats": _stats(
            export,
            language,
            ("passive_skill_stat_descriptions",),
            multiline_from=("passive_skill_stat_descriptions", "stat_descriptions"),
        ),
    }


ENDGAME_STAT_FILES = (
    "atlas_stat_descriptions", "passive_skill_variant_stat_descriptions", "atlas_variant_stat_descriptions",
)
# What the game's own windows call the trees and their branches; the others have no name of their own there
_ENDGAME_LABELS = {
    "atlas": "ConsoleWorldScreenShowAtlasPassiveTree", "genesis": "BrequelSkillTreeTitle",
    "breach": "FragmentStashSubTabBreach", "expedition": "ExpeditionWindowTitle", "abyss": "TutorialPanelAbyss",
    "amulet": "EssenceCategoryAmulet", "ring": "EssenceCategoryRing", "belt": "EssenceCategoryBelt",
    "currency": "ItemDisplayStringCurrency",
}


def build_endgame(export: Path, language: str) -> dict:
    strings = {en["Id"]: local["Text"] for en, local in _rows(export, language, "ClientStrings")}
    return {
        "labels": {key: clean_game_text(strings[name]) for key, name in _ENDGAME_LABELS.items()},
        "stats": _stats(export, language, ENDGAME_STAT_FILES, multiline_from=ENDGAME_STAT_FILES),
    }


def build_classes(export: Path, language: str) -> dict:
    names = _texts(export, language, "Characters", "Name") | _texts(export, language, "Ascendancy", "Name")
    return {en: local for en, local in names.items() if "UNUSED" not in en}


_NAME_FORMATS = {
    "rare": "RareNameFormat2Words",
    "prefix": "MagicNamePrefix",
    "suffix": "MagicNameSuffix",
    "both": "MagicNamePrefixSuffix",
}
_WEARABLE = re.compile(r"/Items/(Armours?|Weapons?|Rings?|Amulets?|Belts?|Flasks?|Quivers?|Jewels?|Charms?)/", re.I)
_MONSTER_DOMAIN = 3


def _rows(export: Path, language: str, table: str) -> list[tuple[dict, dict]]:
    en_rows, local_rows = (
        json.loads((export / "tables" / lang / f"{table}.json").read_text(encoding="utf-8"))
        for lang in ("English", language)
    )
    if len(en_rows) != len(local_rows):
        raise SystemExit(f"{table}: English and {language} have a different number of rows")
    return list(zip(en_rows, local_rows))


def build_names(export: Path, language: str) -> dict:
    strings = {en["Id"]: local["Text"] for en, local in _rows(export, language, "ClientStrings")}
    out: dict = {"formats": {key: strings[name] for key, name in _NAME_FORMATS.items()}}
    out |= {"first": {}, "second": {}, "prefixes": {}, "suffixes": {}, "bases": {}}
    for en, local in _rows(export, language, "Words"):
        word = en["Text2"].strip()
        if en["Wordlist"] == 1 and word:
            out["first"].setdefault(word, local["Text2"])
        elif en["Wordlist"] == 2 and word:
            out["second"].setdefault(word, [local["Text2"], local["Inflection"]])
    # Mods of domain 1 (items) first: flask, charm and jewel mods can reuse a name
    for en, local in sorted(_rows(export, language, "Mods"), key=lambda row: row[0]["Domain"]):
        kind = {1: "prefixes", 2: "suffixes"}.get(en["GenerationType"])
        if kind and en["Name"].strip() and en["Domain"] != _MONSTER_DOMAIN:
            out[kind].setdefault(en["Name"].strip(), local["Name"])
    for en, local in _rows(export, language, "BaseItemTypes"):
        if en["Name"].strip() and _WEARABLE.search(en["Id"]):
            out["bases"].setdefault(en["Name"].strip(), [local["Name"], local["Inflection"]])
    return out


BUILDERS = {
    "gem_text.json": build_gems,
    "passive_text.json": build_passives,
    "class_text.json": build_classes,
    "name_text.json": build_names,
    "endgame_text.json": build_endgame,
}
