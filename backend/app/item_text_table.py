"""Translate a Ctrl+C item line by line with the game's own text (data/item_text_<lang>.json).

The table comes from the game files (``scripts/update_item_translations.py``): every mod
template in <lang> and English with the same ``{0}``/``{1}`` placeholders, plus item
classes, base types, unique names and property labels. A line is translated only when it
matches a template exactly; the numbers are carried over untouched. Lines the table does
not know are reported, so the caller can fall back to another translator.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SECTION_SEP = "--------"

# A displayed value: sign, number, and the optional advanced-copy roll range '52(28-56)'
_VALUE = r"[+-]?\d+(?:\.\d+)?(?:\(\d+(?:\.\d+)?-\d+(?:\.\d+)?\))?"
_PLACEHOLDER_RE = re.compile(r"\{(\d*)(?::([^}]*))?\}")
_LABEL_LINE_RE = re.compile(r"^([^:]+):\s*(.*)$")
_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
# Tags the client appends to a mod line. They are printed in English on the Turkish client too
# (like '(augmented)' on the property lines), so only these English spellings are recognised.
MOD_TAGS = ("implicit", "rune", "enchant", "fractured", "desecrated", "crafted", "augmented")
_TRAILING_TAGS_RE = re.compile(r"((?:\s*\((?:%s)\))+)\s*$" % "|".join(MOD_TAGS), re.IGNORECASE)
# The advanced copy ends a fixed mod with '— Unscalable Value', in the client's language
_UNSCALABLE_RE = re.compile(r"\s+[—-]\s+(?:Unscalable Value|Ölçeklenemeyen Değer)\s*$", re.IGNORECASE)
_UNSCALABLE_ENGLISH = " — Unscalable Value"
# 'Attacks per Second: 1,29': a decimal comma has one or two digits after it, a thousands separator three
_DECIMAL_COMMA_RE = re.compile(r"(?<=\d),(?=\d{1,2}(?!\d))")


def split_trailing_tags(line: str) -> tuple[str, str]:
    """'12% increased Attack Speed (rune)' -> ('12% increased Attack Speed', ' (rune)')."""
    m = _TRAILING_TAGS_RE.search(line)
    if not m or not line[:m.start()].strip():
        return line, ""
    return line[:m.start()], m.group(1).rstrip()


def normalise_decimal_commas(text: str) -> str:
    """Turn the decimal comma of a property value into a point ('1,29' -> '1.29').

    Only ``Label: value`` lines are touched, so numbers inside mod lines stay exactly as copied,
    and a comma followed by three digits ('1,234') is left alone as a thousands separator.
    """
    out: list[str] = []
    for line in text.split("\n"):
        m = _LABEL_LINE_RE.match(line.strip())
        if m and "," in m.group(2):
            head, sep, value = line.partition(":")
            line = head + sep + _DECIMAL_COMMA_RE.sub(".", value)
        out.append(line)
    return "\n".join(out)


class _Template:
    __slots__ = ("source", "_regex", "needle", "target")

    def __init__(self, source: str, target: str):
        self.source = source
        self.target = target
        self._regex: re.Pattern[str] | None = None
        chunks = _PLACEHOLDER_RE.split(source)[::3]  # literal text between placeholders
        self.needle = max(chunks, key=len).strip().lower()

    @property
    def regex(self) -> re.Pattern[str]:
        # Compiled on first use: only templates whose text shows up in an item ever get compiled
        if self._regex is None:
            self._regex = self._compile(self.source)
        return self._regex

    @staticmethod
    def _compile(source: str) -> re.Pattern[str]:
        parts: list[str] = []
        seen: set[int] = set()
        pos = 0
        auto = 0
        for m in _PLACEHOLDER_RE.finditer(source):
            parts.append(re.escape(source[pos:m.start()]))
            idx = int(m.group(1)) if m.group(1) else auto
            auto += 1
            if idx in seen:
                parts.append(f"(?P=p{idx})")
            else:
                parts.append(f"(?P<p{idx}>{_VALUE})")
                seen.add(idx)
            pos = m.end()
        parts.append(re.escape(source[pos:]))
        return re.compile("^" + "".join(parts) + "$", re.IGNORECASE)

    def apply(self, line: str) -> str | None:
        if self.needle and self.needle not in line.lower():
            return None
        m = self.regex.match(line)
        if not m:
            return None
        values = m.groupdict()
        auto = 0

        def fill(pm: re.Match) -> str:
            nonlocal auto
            idx = int(pm.group(1)) if pm.group(1) else auto
            auto += 1
            value = values.get(f"p{idx}")
            if value is None:
                raise KeyError(idx)
            if (pm.group(2) or "").startswith("+") and value[:1] not in "+-":
                value = "+" + value
            return value

        try:
            return _PLACEHOLDER_RE.sub(fill, self.target)
        except KeyError:
            return None


@dataclass
class TranslatedLine:
    source: str
    text: str
    known: bool  # ``text`` is the game's own English text
    is_name: bool = False  # a name or base type line of the header
    is_base: bool = False
    is_flavour: bool = False


class ItemTextTable:
    def __init__(self, data: dict[str, Any]):
        self.language = data.get("language", "")
        self.templates = [_Template(src, en) for src, en in data.get("stats", [])]
        self.english = [_Template(en, en) for en in data.get("english_only_stats", [])]
        self.english += [_Template(en, en) for _src, en in data.get("stats", [])]
        self.item_classes: dict[str, str] = {k.lower(): v for k, v in data.get("item_classes", {}).items()}
        self.base_types: dict[str, str] = {k.lower(): v for k, v in data.get("base_types", {}).items()}
        self.words: dict[str, str] = {k.lower(): v for k, v in data.get("words", {}).items()}
        self.labels: dict[str, str] = {k.lower(): v for k, v in data.get("labels", {}).items()}
        # Longest first, so 'Asker Büyük Miğferi' wins over a shorter base inside it
        self._bases_by_length = sorted(self.base_types.items(), key=lambda kv: -len(kv[0]))

    # -- pieces ---------------------------------------------------------------------------
    def mod_line(self, line: str) -> str | None:
        # Templates match a whole line, so a trailing '(implicit)' / '(rune)' tag is set aside
        # for the lookup and put back on the translated line.
        # The '— Unscalable Value' ending is handled the same way; PoB2 reads the English one.
        bare = _UNSCALABLE_RE.sub("", line)
        ending = _UNSCALABLE_ENGLISH if bare != line else ""
        body, tags = split_trailing_tags(bare)
        for tpl in self.english:
            if tpl.apply(body) is not None:
                return bare + ending  # the client already shows this stat in English
        for tpl in self.templates:
            out = tpl.apply(body)
            if out is not None:
                return out + tags + ending
        return None

    def words_in(self, value: str) -> str | None:
        """'Seviye 28, 52 Çvk' -> 'Level 28, 52 Dex'; None when a word is unknown."""
        unknown = False

        def swap(m: re.Match) -> str:
            nonlocal unknown
            word = m.group(0)
            hit = self.labels.get(word.lower())
            if hit is None and word.lower() not in _ENGLISH_VALUE_WORDS:
                unknown = True
            return hit or word

        out = _WORD_RE.sub(swap, value)
        return None if unknown else out

    def header_name(self, line: str) -> tuple[str, bool]:
        """Translate a name line; returns (text, is_base_type)."""
        low = line.lower()
        if low in self.base_types:
            return self.base_types[low], True
        if low in self.words:
            return self.words[low], False
        for loc, en in self._bases_by_length:  # magic items: affixes around the base name
            if len(loc) > 3 and loc in low:
                start = low.index(loc)
                return line[:start] + en + line[start + len(loc):], True
        return line, False

    # -- whole item -----------------------------------------------------------------------
    def translate_lines(self, text: str) -> list[list[TranslatedLine]]:
        """Every non-empty line of every section, translated where the table knows it."""
        sections: list[list[TranslatedLine]] = []
        rarity = ""
        mods_seen = False
        for idx, section in enumerate(text.replace("\r\n", "\n").split(SECTION_SEP)):
            lines: list[TranslatedLine] = []
            for raw in section.split("\n"):
                line = raw.strip()
                if not line:
                    continue
                m = _LABEL_LINE_RE.match(line)
                label = self.labels.get(m.group(1).strip().lower()) if m else None
                if idx == 0 and m and label in ("Item Class", "Rarity"):
                    value = m.group(2).strip()
                    if label == "Item Class":
                        mapped = self.item_classes.get(value.lower())
                    else:
                        mapped = self.labels.get(value.lower()) or (value if value in _RARITIES else None)
                        rarity = mapped or value
                    lines.append(TranslatedLine(line, f"{label}: {mapped or value}", mapped is not None))
                    continue
                if idx == 0 and not m:
                    name, is_base = self.header_name(line)
                    lines.append(TranslatedLine(line, name, is_base or name != line, is_base=is_base, is_name=True))
                    continue
                if m and label:
                    # 'Sockets: S S' has the same letters in every language
                    value = m.group(2) if label == "Sockets" else self.words_in(m.group(2))
                    known = value is not None
                    value = _DECIMAL_COMMA_RE.sub(".", m.group(2) if value is None else value)
                    lines.append(TranslatedLine(line, f"{label}: {value}".rstrip(), known))
                    continue
                translated = self.mod_line(line)
                mods_seen = mods_seen or translated is not None
                if translated is None:
                    translated = self.labels.get(line.lower())  # e.g. 'Bozulmuş' -> 'Corrupted'
                lines.append(TranslatedLine(line, translated or line, translated is not None))
            sections.append(lines)
        if rarity == "Unique" and mods_seen:
            self._mark_flavour_text(sections)
        return sections

    @staticmethod
    def _mark_flavour_text(sections: list[list[TranslatedLine]]) -> None:
        """The last section of a unique with no known line and no number is its flavour text.

        PoB2 ignores it, so it needs no translation. Only that one section is taken: an unknown
        line anywhere else may be a mod and is still reported.
        """
        for lines in reversed(sections[1:]):
            if lines and not any(ln.known or re.search(r"\d", ln.source) for ln in lines):
                for ln in lines:
                    ln.is_flavour = True
                return

    def translate(self, text: str) -> tuple[str, list[str]]:
        """Return the English item and the lines the table could not translate."""
        sections = self.translate_lines(text)
        # An unknown name line is fine (rare names are free text), a missing base type is not
        unknown = [ln.source for lines in sections for ln in lines if not (ln.known or ln.is_name or ln.is_flavour)]
        if not any(ln.is_base for ln in sections[0]):
            unknown.append("(no known base type in the item header)")
        joined = f"\n{SECTION_SEP}\n".join("\n".join(ln.text for ln in lines) for lines in sections)
        return joined.strip(), unknown

    def correct(self, source: str, translated: str) -> str:
        """Put the lines this table knows into another translator's answer for the same item.

        The table's lines are the game's own text, so they win over a guess. Lines are matched by
        position; in a section where the answer has another number of lines only the base type
        line, always the last one of the header, can still be matched.
        """
        ours = self.translate_lines(source)
        theirs = [[ln.strip() for ln in sec.split("\n") if ln.strip()] for sec in translated.split(SECTION_SEP)]
        if len(ours) != len(theirs):
            return translated
        out: list[str] = []
        for idx, (known_lines, lines) in enumerate(zip(ours, theirs)):
            if len(known_lines) == len(lines):
                lines = [ln.text if ln.known else other for ln, other in zip(known_lines, lines)]
            elif idx == 0 and lines and known_lines and known_lines[-1].is_base:
                lines = [*lines[:-1], known_lines[-1].text]
            out.append("\n".join(lines))
        return f"\n{SECTION_SEP}\n".join(out).strip()


# English words that can stay in a translated value ('(augmented)', 'Level 28', currencies...)
_ENGLISH_VALUE_WORDS = {"augmented", "fire", "cold", "lightning", "chaos", "physical", "unmet", "level", "str", "dex", "int"}
_RARITIES = {"Normal", "Magic", "Rare", "Unique"}


@lru_cache(maxsize=4)
def load_table(language: str = "turkish") -> ItemTextTable | None:
    path = DATA_DIR / f"item_text_{language.lower()}.json"
    try:
        return ItemTextTable(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None
