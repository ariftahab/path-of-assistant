"""Translate a non-English PoE 2 Ctrl+C item into the English text Path of Building 2 reads.

PoB2 parses items with English patterns only, so a copy from a Turkish (or any
non-English) client gives it nothing to work with. The game's own text table
(``app.item_text_table``) translates it first, instantly. Only an item with lines
the table does not know goes to the configured CLI, once, and the lines the table does
know replace the CLI's wording. Every translation is used only when it passes
deterministic checks:

* the English text has the Ctrl+C structure (``Item Class:``, ``Rarity:``, the
  same number of ``--------`` sections),
* every number of the original appears in the translation exactly as often, and
* a weapon's base type reproduces the damage the item itself shows (``verify_weapon_base``).

Every result says where the text came from (``source``: ``game data`` or ``ai cli``) and
carries a ``note`` when the base type had to be corrected, so neither is silent.

Callers also get PoB2's list of mod lines it could not read, so a line the
translation got wrong shows up instead of being silently ignored.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Awaitable, Callable

from app.item_text_table import normalise_decimal_commas

logger = logging.getLogger(__name__)

CACHE_PATH = Path(__file__).resolve().parent.parent / "data" / "item_translations.json"
CACHE_MAX_ENTRIES = 500
TRANSLATE_TIMEOUT_S = 90
SECTION_SEP = "--------"

_ENGLISH_HEADERS = ("Item Class:", "Rarity:")
# "{ Prefix Modifier "Studded" (Tier: 7) — Armour }" lines from the advanced copy (Ctrl+Alt+C)
_ADVANCED_HEADER_RE = re.compile(r"^\s*\{.*\}\s*$")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*$")
_ROLL_RANGE_RE = re.compile(r"\(\d+(?:\.\d+)?-\d+(?:\.\d+)?\)")

_cache_lock = threading.Lock()
_cache: dict[str, str] | None = None

Runner = Callable[[str, int], Awaitable[str | None]]


def is_english_item(text: str) -> bool:
    """True when the copy comes from an English client (PoB2 can read it as is)."""
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        line = line.strip()
        if line:
            return line.startswith(_ENGLISH_HEADERS)
    return False


def strip_advanced_headers(text: str) -> str:
    """Drop the advanced-copy tier lines: PoB2 does not need them and they only add translation risk."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    return "\n".join(ln for ln in lines if not _ADVANCED_HEADER_RE.match(ln)).strip()


def item_numbers(text: str) -> Counter[str]:
    """Every number in the text, decimal commas normalised ('1,50' == '1.50')."""
    out: Counter[str] = Counter()
    for raw in _NUMBER_RE.findall(text or ""):
        value = raw.replace(",", ".")
        if "." in value:
            value = value.rstrip("0").rstrip(".")
        out[value] += 1
    return out


def build_prompt(item_text: str) -> str:
    return (
        "Translate this Path of Exile 2 item, copied with Ctrl+C from a non-English game client, "
        "into the exact English text the English client would copy. The result is parsed by "
        "Path of Building 2, so wording matters.\n"
        "Rules:\n"
        "- Use the official English names: item classes, base types, unique names and the exact "
        "official English modifier wording (e.g. '+52 to Armour', '17% increased Armour', "
        "'+7% to Lightning Resistance', 'Adds 3 to 7 Physical Damage').\n"
        "- Keep every line, its order and every '--------' separator. Translate headers like "
        "'Item Class:', 'Rarity:', 'Requires:', 'Item Level:', 'Quality:'.\n"
        "- Copy every number exactly; do not add, drop, round or reorder numbers. Keep value ranges "
        "such as '(28-56)' right after the number they belong to.\n"
        "- Do not use any tools. Reply with the translated item text only: no explanation, no code fence.\n\n"
        f"{item_text}"
    )


def clean_reply(reply: str) -> str:
    """Strip code fences or chatter around the item the CLI sent back."""
    lines = [ln.rstrip() for ln in (reply or "").replace("\r\n", "\n").split("\n")]
    lines = [ln for ln in lines if not _FENCE_RE.match(ln.strip())]
    start = next((i for i, ln in enumerate(lines) if ln.strip().startswith(_ENGLISH_HEADERS)), None)
    if start is None:
        return ""
    return "\n".join(lines[start:]).strip()


def validate_translation(source: str, translated: str) -> list[str]:
    """Reasons to reject a translation; empty when it is safe to give PoB2."""
    problems: list[str] = []
    if not translated or not is_english_item(translated):
        return ["the reply is not an English Ctrl+C item"]
    if "Rarity:" not in translated:
        problems.append("the 'Rarity:' line is missing")
    if source.count(SECTION_SEP) != translated.count(SECTION_SEP):
        problems.append("the '--------' sections do not match")
    want, got = item_numbers(source), item_numbers(translated)
    if want != got:
        missing = sorted((want - got).elements())
        extra = sorted((got - want).elements())
        detail = []
        if missing:
            detail.append(f"missing {', '.join(missing)}")
        if extra:
            detail.append(f"added {', '.join(extra)}")
        problems.append(f"the numbers changed ({'; '.join(detail)})")
    return problems


def _displayed_weapon(text: str) -> tuple[tuple[int, int] | None, float | None, str | None, float]:
    """Physical range, attacks per second, base type and quality shown on an English weapon copy."""
    from app.item_parser import parse_single_item

    parsed = parse_single_item(text)
    props = parsed.get("properties") or {}
    phys = None
    if m := re.match(r"\s*(\d+)\s*-\s*(\d+)", str(props.get("physical_damage") or "")):
        phys = (int(m.group(1)), int(m.group(2)))
    aps = props.get("attacks_per_second")
    return phys, (float(aps) if aps else None), parsed.get("base_type"), float(parsed.get("quality") or 0)


def _base_fits(base: str, lines: list[str], quality: float, phys: tuple[int, int], aps: float | None) -> bool:
    from app.weapon_dps import weapon_dps_from_base

    calc = weapon_dps_from_base(base, lines, quality)
    if not calc or "physical_min" not in calc:
        return False
    if abs(calc["physical_min"] - phys[0]) > 1 or abs(calc["physical_max"] - phys[1]) > 1:
        return False
    return aps is None or abs(calc["attacks_per_second"] - aps) <= 0.011


def verify_weapon_base(text: str) -> tuple[str, str | None, str | None]:
    """Check a translated weapon's base type against the damage the item itself displays.

    The base's damage plus the item's local mods must reproduce the shown physical damage
    and attack speed. A wrong base that fits nothing is rejected; when exactly one base of
    the same weapon type fits, it is swapped in. Returns ``(text, note, problem)``.
    Non-weapons and weapons without a physical damage line pass unchanged.
    """
    from app.weapon_dps import load_weapon_bases

    bases = load_weapon_bases()
    phys, aps, base, quality = _displayed_weapon(text)
    if not phys or not bases:
        return text, None, None
    # '5(4-6)' -> '5': advanced-copy roll ranges are not part of the mod value
    lines = [_ROLL_RANGE_RE.sub("", ln) for ln in text.split("\n")]
    if base and base in bases and _base_fits(base, lines, quality, phys, aps):
        return text, None, None

    wanted_type = (bases.get(base or "") or {}).get("type")
    fits = [
        name for name, info in bases.items()
        if (wanted_type is None or info.get("type") == wanted_type) and _base_fits(name, lines, quality, phys, aps)
    ]
    if len(fits) == 1 and base and base in text:
        fixed = fits[0]
        note = f"Base type changed from '{base}' to '{fixed}' to match the damage the item shows."
        return text.replace(base, fixed, 1), note, None
    if base and base not in bases and not fits:
        return text, None, None  # a base we have no data for: leave it to PoB2
    return text, None, f"the base type '{base}' does not match the damage the item shows"


def _with_known_lines(source: str, translated: str, language: str = "turkish") -> str:
    """The AI CLI's answer with every line the game text table knows taken from the table.

    The CLI is only needed for the unknown lines; a base type it made up is one PoB2 cannot read.
    """
    from app.item_text_table import load_table

    table = load_table(language)
    return table.correct(source, translated) if table is not None else translated


def _cache_key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _load_cache() -> dict[str, str]:
    global _cache
    if _cache is None:
        try:
            data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
            _cache = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _cache = {}
    return _cache


def _cache_get(key: str) -> str | None:
    with _cache_lock:
        return _load_cache().get(key)


def _note_key(key: str) -> str:
    return f"note:{key}"


def _cache_put(key: str, value: str, note: str | None = None) -> None:
    with _cache_lock:
        cache = _load_cache()
        cache[key] = value
        if note:
            cache[_note_key(key)] = note  # a corrected base type stays visible on a cache hit
        else:
            cache.pop(_note_key(key), None)
        while len(cache) > CACHE_MAX_ENTRIES:
            cache.pop(next(iter(cache)))
        try:
            CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            logger.info("Could not save item translation cache: %s", exc)


def translate_item_offline(item_text: str, language: str = "turkish") -> dict[str, Any]:
    """Translate with the game's own text table (instant, no LLM).

    ``{"ok": True, "text": ...}`` only when every line is known and the checks pass;
    otherwise ``{"ok": False, "unknown": [lines], "error": ..., "cli_can_help": bool}``.
    ``cli_can_help`` is False when another translator could not do better: the game's own
    table named the base type exactly and that base does not give the damage shown.
    """
    from app.item_text_table import load_table

    source = strip_advanced_headers(item_text)
    if is_english_item(source):
        return {"ok": True, "text": source, "source": "english"}
    table = load_table(language)
    if table is None:
        return {"ok": False, "unknown": [], "error": f"No {language} item text table.", "cli_can_help": True}
    translated, unknown = table.translate(source)
    if unknown:
        return {
            "ok": False,
            "unknown": unknown,
            "error": f"{len(unknown)} line(s) not in the game text table.",
            "cli_can_help": True,
        }
    problems = validate_translation(source, translated)
    note = None
    cli_can_help = True
    if not problems:
        translated, note, base_problem = verify_weapon_base(translated)
        if base_problem:
            problems.append(base_problem)
            header = source.split(SECTION_SEP, 1)[0].split("\n")
            # The table knows this exact base name, so a second translator has nothing to correct
            cli_can_help = not any(ln.strip().lower() in table.base_types for ln in header)
    if problems:
        return {"ok": False, "unknown": [], "error": "; ".join(problems), "cli_can_help": cli_can_help}
    return {"ok": True, "text": translated, "source": "game data", **({"note": note} if note else {})}


def english_text_for_metrics(item_text: str, language: str = "turkish") -> str | None:
    """English text to read an item's life / resistance mods from, without starting the AI CLI.

    None for an English item (nothing to do). Otherwise the full translation when there is one
    (game text table, or an earlier AI CLI answer in the cache), else the lines the table does
    know with the rest left as copied: the stat patterns work line by line, so every translated
    line counts.
    """
    from app.item_text_table import load_table

    source = strip_advanced_headers(item_text)
    if not source or is_english_item(source):
        return None
    table = load_table(language)
    partial: str | None = None
    if table is not None:
        partial, unknown = table.translate(source)
        if not unknown:
            return partial
    hit = _cache_get(_cache_key(source))
    return _with_known_lines(source, hit, language) if hit else partial


async def translate_item_to_english(item_text: str, runner: Runner | None = None) -> dict[str, Any]:
    """Return ``{"ok": True, "text": <English item>, "cached": bool, "source": ...}`` or ``{"ok": False, "error": ...}``.

    ``source`` is ``english`` (nothing to do), ``game data`` (the game's own text table) or
    ``ai cli``; ``note`` is set when the weapon base type was corrected.
    """
    source = strip_advanced_headers(item_text)
    if not source:
        return {"ok": False, "error": "Empty item text."}
    if is_english_item(source):
        return {"ok": True, "text": source, "cached": False, "source": "english"}

    offline = translate_item_offline(source)
    if offline.get("ok"):
        note = offline.get("note")
        return {"ok": True, "text": offline["text"], "cached": False, "source": "game data", **({"note": note} if note else {})}
    if offline.get("cli_can_help") is False:
        return {"ok": False, "error": "Translation failed the checks: " + str(offline.get("error")) + "."}

    key = _cache_key(source)
    hit = _cache_get(key)
    if hit:
        hit = _with_known_lines(source, hit)  # also repairs answers cached before this check
        note = _cache_get(_note_key(key))
        return {"ok": True, "text": hit, "cached": True, "source": "ai cli", **({"note": note} if note else {})}

    if runner is None:
        from app.agent import run_cli_oneshot

        runner = run_cli_oneshot
    reply = await runner(build_prompt(source), TRANSLATE_TIMEOUT_S)
    if not reply:
        return {"ok": False, "error": "The AI CLI did not answer the translation request."}
    translated = normalise_decimal_commas(clean_reply(reply))
    problems = validate_translation(source, translated)
    note = None
    if not problems:
        translated = _with_known_lines(source, translated)
        translated, note, base_problem = verify_weapon_base(translated)
        if base_problem:
            problems.append(base_problem)
    if problems:
        logger.info("Rejected item translation: %s", "; ".join(problems))
        return {"ok": False, "error": "Translation failed the checks: " + "; ".join(problems) + "."}
    if note:
        logger.info("Item translation: %s", note)
    _cache_put(key, translated, note)
    return {"ok": True, "text": translated, "cached": False, "source": "ai cli", **({"note": note} if note else {})}
