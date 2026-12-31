"""Text for the stash's search box that hides the waystones with mods this build should not run.

The game's search takes "!a|b" (quotes included): only items without a and b light up. It searches the
text in the language of the client, so the pieces are cut from the game's own translation of each mod.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.item_text_table import UI_LANG_TO_TABLE, load_reverse_table, load_table

MODS_PATH = Path(__file__).resolve().parent.parent / "data" / "waystone_mods.json"
LIMIT = 250  # characters the search box takes
# Letters of a piece: a short one could also be part of a waystone's random name. When the box gets
# full, shorter ones have to do.
_MIN_PIECES = (10, 7, 4)
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7a3]")
# Numbers roll, the others mean something in a search. Turkish i and ı change with upper and lower case.
_NOT_IN_PIECE = set("0123456789()[]{}|.+*?^$\\\"!-/:;,%#\n")
_TURKISH_I = set("iıİI")
_ALWAYS_THERE = (
    "Waystone Tier", "Revives Available", "Monster Pack Size", "Waystone Drop Chance", "Monster Effectiveness", "Item Rarity",
    "Monster Rarity", "Item Level", "Rarity", "Corrupted", "Unidentified", "Magic Monsters", "Rare Monsters",
    "Can be used in a Map Device, allowing you to enter a Map. Waystones can only be used once.",
)

# Why a mod is only one to watch, when the reason is this build's own weak spot. The other reasons hold
# for every build, and nearly every waystone has such a mod: hiding those too would leave none lit.
_WEAK_SPOTS = {"res_counts", "weakness", "extra_damage", "armour", "evasion", "crit", "curse_used"}


@lru_cache(maxsize=None)
def mod_lines(lang: str = "en") -> tuple[tuple[str, str], ...]:
    """(English line, line as the client in ``lang`` shows it) of every waystone mod."""
    table = load_reverse_table(lang)
    lines = dict.fromkeys(line for mod in json.loads(MODS_PATH.read_text(encoding="utf-8")) for line in mod)
    return tuple((line, table.localize_stat(line) if table else line) for line in lines)


@lru_cache(maxsize=None)
def _other_texts(lang: str) -> tuple[str, ...]:
    """What else stands on a waystone: its labels and its name."""
    items = load_table(UI_LANG_TO_TABLE.get(lang.lower(), "")) if lang != "en" else None
    texts = list(_ALWAYS_THERE)
    if items:
        labels = {english: local for local, english in items.labels.items()}
        texts += [labels[t] for t in _ALWAYS_THERE if t in labels]
        table = load_reverse_table(lang)
        texts += [table.localize_stat(t) for t in _ALWAYS_THERE]
        texts += [local for local, english in items.base_types.items() if english.startswith("Waystone (")][:1]
    else:
        texts.append("Waystone (Tier 15)")
    return tuple(text.lower() for text in texts)


def _pieces(line: str, shortest: int, banned: set[str]) -> set[str]:
    out = set()
    for start in range(len(line)):
        for end in range(start + 1, min(len(line), start + 24) + 1):
            if line[end - 1] in banned:
                break
            piece = line[start:end]
            if end - start >= shortest and piece == piece.strip():
                out.add(piece)
    return out


def _search(hide: list[str], lang: str) -> dict[str, Any]:
    for shortest in _MIN_PIECES:
        out = _search_with(hide, lang, shortest)
        if not out["left_out"]:
            break
    return out


def _search_with(hide: list[str], lang: str, shortest: int) -> dict[str, Any]:
    lines = {english: local.lower() for english, local in mod_lines(lang)}
    banned = _NOT_IN_PIECE | (_TURKISH_I if lang == "tr" else set())
    others = [*(local for english, local in lines.items() if english not in hide), *_other_texts(lang)]
    covers: dict[str, set[str]] = {}
    for english in hide:
        local = lines[english]
        for piece in _pieces(local, max(2, shortest // 3) if _CJK_RE.search(local) else shortest, banned):
            covers.setdefault(piece, set()).add(english)
    covers = {piece: found for piece, found in covers.items() if not any(piece in other for other in others)}

    # The piece that costs the fewest letters per mod first, until all are covered or the box is full
    pieces: list[str] = []
    left = set(hide)
    room = LIMIT - len('"!"')
    while left:
        fitting = [p for p, found in covers.items() if found & left and len(p) + bool(pieces) <= room]
        if not fitting:
            break
        best = min(fitting, key=lambda p: ((len(p) + 1) / len(covers[p] & left), p))
        room -= len(best) + bool(pieces)
        pieces.append(best)
        left -= covers[best]
    return {
        "search": f'"!{"|".join(pieces)}"' if pieces else "",
        "hides": [line for line in hide if line not in left],
        "left_out": [line for line in hide if line in left],
    }


def waystone_search(profile: dict[str, Any], lang: str = "en") -> dict[str, Any]:
    """Two searches: one hides the mods that are dangerous for the build, the other its weaker spots as well."""
    from app.endgame_check import _judge_mod

    judged = {line: _judge_mod(line, profile) for line, _local in mod_lines(lang)}
    danger = [line for line, mod in judged.items() if mod["level"] == "danger"]
    weak = [line for line, mod in judged.items() if mod["level"] == "caution" and mod["reason"] in _WEAK_SPOTS]
    # Dangers first, so that they are the ones that fit
    return {"danger": _search(danger, lang), "caution": _search([*danger, *weak], lang)}


def waystone_search_for(build_xml: str, lang: str) -> dict[str, Any]:
    """``waystone_search`` for a stored PoB2 build."""
    from app.endgame_check import build_profile
    from app.pob_parser import parse_pob_xml

    profile = build_profile(parse_pob_xml(build_xml, ""))
    if profile is None:
        return {"ok": False, "error": "The build has no PoB2 stats to judge the mods by."}
    return {"ok": True, "language": lang, **waystone_search(profile, lang)}
