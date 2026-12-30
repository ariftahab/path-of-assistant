"""Would a copied item help some other build? Mod tiers, the builds they suit, and keep or sell.

Two kinds of statement, kept apart on the card:

* Tiers are facts: PoB2's own mod data for the item's base (``pob_engine.item_mods``, ``match_mods``).
* Which mods work together is a rule of thumb written here (``_line_use``). It reads the mod text, because
  PoB2 leaves the tags of many current mods empty ("more Spell Damage" on staves). It is not a price.

Needs no loaded build: the question is about every character except the one being played.
"""
from __future__ import annotations

import math
import re
from typing import Any

from app.item_ratings import match_mods

# Tiers are judged for a finished character, not for the level of the build that happens to be loaded
_MAX_LEVEL = 100
# A good mod is one of the four best tiers, and not near the bottom of a mod with few tiers
_GOOD_TIER = 4
_GOOD_QUALITY = 0.6
_UNKNOWN_TIER_SHARE = 0.5
_KEEP_SCORE = 3.0
_CHECK_SCORE = 2.0
_SCATTERED_MODS = 3
_MAX_FITS = 3

_SKIP_TYPES = frozenset({"Flask", "Charm", "Jewel"})
_ATTACKS = ("physical_attack", "elemental_attack")
_CORE, _MINOR = 1.0, 0.5

# Mods nobody buys an item for
_FILLER = re.compile(
    r"attribute requirements|light radius|per enemy killed|stun threshold|thorns|stun buildup"
    r"|reduced .*duration|fishing|fish caught|recouped"
)
_ELEMENTS = r"(?:fire|cold|lightning|elemental|chaos)"
_SPELL = re.compile(
    r"\bspells?\b|cast speed|curse|exposure|infusion|withered|decay|flammability|freeze buildup|chance to shock|power charge"
)
_SPELL_CORE = re.compile(r"spell damage|level of all|cast speed|critical|additional projectiles|spell \w+ damage")
_ATTACK_ONLY = re.compile(r"\battacks?\b|melee|projectile|\barrow|\bbow\b|accuracy|pierce")

Use = dict[str, float]


def _kind(item: dict[str, Any]) -> str:
    tags = set(item.get("tags") or [])
    if "sceptre" in tags:
        return "sceptre"
    # PoB2 files quarterstaves under the type "Staff" too
    if tags & {"wand", "staff", "focus"} and "warstaff" not in tags:
        return "caster"
    if item.get("weapon"):
        return "weapon"
    return "boots" if item.get("type") == "Boots" else "gear"


def _attack_use(text: str, weight: float) -> Use:
    """An attack mod, for the damage type it names or for both."""
    if "physical" in text:
        return {"physical_attack": weight}
    if re.search(rf"{_ELEMENTS} damage", text):
        return {"elemental_attack": weight}
    return dict.fromkeys(_ATTACKS, weight)


def _line_use(line: str, kind: str) -> tuple[Use, bool]:
    """``({build: weight}, is it the main thing this kind of item is bought for)`` of one mod line."""
    text = line.lower()
    if _FILLER.search(text):
        return {}, False
    if "minion" in text or "allies in your presence" in text or "presence area" in text or (
        kind == "sceptre" and "spirit" in text
    ):
        minor = re.search(r"resistance|regenerate|presence area", text)
        return {"minion": _MINOR if minor else _CORE}, not minor
    if re.search(r"\btraps?\b", text):
        return {"trap": _CORE}, "level of all" in text
    if "mana" in text:
        if "maximum mana" in text:
            return {"mana": _CORE, "spell": _MINOR, **({"any": _MINOR} if kind in ("gear", "boots") else {})}, False
        return ({}, False) if "leech" in text or "flask" in text else ({"mana": _MINOR, "spell": _MINOR}, False)
    if _SPELL.search(text):
        core = bool(_SPELL_CORE.search(text))
        return {"spell": _CORE if core else _MINOR}, bool(re.search(r"damage|level of all", text)) and "critical" not in text
    if kind == "caster" and re.search(r"damage|critical", text):
        return {"spell": _CORE}, "critical" not in text
    if kind == "weapon":
        if "leech" in text or "life" in text:
            return _attack_use("", _MINOR), False
        if re.search(rf"(?:physical|{_ELEMENTS}) damage", text):
            return _attack_use(text, _CORE), True
        if "level of all" in text:
            return _attack_use("", _CORE), True
        core = re.search(r"attack speed|critical|additional (?:projectile|bolt|arrow)", text)
        if "to strength" in text or "to dexterity" in text or "to intelligence" in text:
            return {"any": _MINOR}, False
        return _attack_use("", _CORE if core else _MINOR), False
    if "leech" in text:
        return _attack_use("", _MINOR), False
    if _ATTACK_ONLY.search(text):
        core = re.search(r"damage|level of all|attack speed|critical|additional", text)
        return _attack_use(text, _CORE if core else _MINOR), False
    if "hits against you" in text:
        return {"any": _MINOR}, False
    if "critical" in text:
        return dict.fromkeys(("spell", *_ATTACKS), _CORE), False
    if re.search(rf"increased {_ELEMENTS} damage", text):
        return ({"spell": _CORE} if "chaos" in text else {"spell": _CORE, "elemental_attack": _CORE}), False
    if "movement speed" in text:
        return {"any": _CORE}, True
    if "maximum life" in text or "spirit" in text or "rarity of items" in text or "to maximum" in text and "resistance" in text:
        return {"any": _CORE}, False
    if re.search(r"resistance|armour|evasion|energy shield|runic ward|block|deflection", text):
        return {"any": 0.75}, False
    if re.search(r"to (?:strength|dexterity|intelligence|all attributes)|life regeneration|flask|charm", text):
        return {"any": _MINOR}, False
    return {}, False


def _mod_use(lines: list[str], kind: str) -> tuple[Use, bool]:
    use: Use = {}
    main = False
    for line in lines:
        line_use, line_main = _line_use(line, kind)
        main = main or line_main
        for build, weight in line_use.items():
            use[build] = max(use.get(build, 0.0), weight)
    return use, main


def _judged_mods(item: dict[str, Any]) -> list[dict[str, Any]]:
    kind = _kind(item)
    out = []
    for mod in match_mods(list(item.get("explicits") or []), list(item.get("mods") or []), _MAX_LEVEL):
        use, main = _mod_use(mod["lines"], kind)
        good = mod["tier"] is not None and mod["tier"] <= _GOOD_TIER and mod["quality"] >= _GOOD_QUALITY
        share = 1.0 if good else _UNKNOWN_TIER_SHARE if mod["tier"] is None else 0.0
        out.append({**mod, "good": good, "use": use, "main": main, "share": share})
    return out


def _build_scores(mods: list[dict[str, Any]]) -> dict[str, float]:
    """Good mods per build; a mod any build wants counts for each of them."""
    builds = {build for m in mods for build in m["use"]} | {"any"}
    return {b: sum(max(m["use"].get(b, 0.0), m["use"].get("any", 0.0)) * m["share"] for m in mods) for b in builds}


def _fits(mods: list[dict[str, Any]], scores: dict[str, float]) -> list[str]:
    """The builds the item suits best. One with no mod of its own is just "any"."""
    own = {b for m in mods if m["share"] for b, weight in m["use"].items() if b != "any" and weight >= _CORE}
    if own:
        best = max(scores[b] for b in own)
        return sorted((b for b in own if scores[b] >= best - 0.25), key=lambda b: (-scores[b], b))[:_MAX_FITS]
    return ["any"] if scores["any"] else []


def _is_unique(item: dict[str, Any]) -> bool:
    return str(item.get("rarity") or "").upper() in ("UNIQUE", "RELIC")


def assess_item(item: dict[str, Any] | None) -> dict[str, Any] | None:
    """The ``item_value`` of a comparison, from ``pob_engine.item_mods``; None when there is nothing to judge.

    ``verdict`` is keep, check or sell; ``reason`` and ``fits`` are codes the card translates.
    """
    if not item or not item.get("ok") or item.get("type") in _SKIP_TYPES:
        return None
    if _is_unique(item):
        return {"verdict": "check", "reason": "unique", "fits": [], "mods": []}
    if not item.get("explicits") or not item.get("mods"):
        return None

    mods = _judged_mods(item)
    scores = _build_scores(mods)
    fits = _fits(mods, scores)
    score = max(scores.values())
    kind = _kind(item)
    # A weapon without damage, or boots without movement speed, is worth a step less
    lacking = kind != "gear" and not any(m["main"] and m["share"] for m in mods)
    lacking_reason = "no_speed" if kind == "boots" else "no_damage"
    if score >= _KEEP_SCORE:
        verdict, reason = ("check", lacking_reason) if lacking else ("keep", "together")
    elif score >= _CHECK_SCORE and not lacking:
        verdict, reason = "check", "some"
    elif any(m["tier"] == 1 and any("level of all" in ln.lower() for ln in m["lines"]) for m in mods):
        verdict, reason = "check", "top_level"
    elif sum(m["good"] for m in mods) >= _SCATTERED_MODS:
        verdict, reason = "sell", "scattered"
    else:
        verdict, reason = "sell", lacking_reason if score >= _CHECK_SCORE else "few_good"
    return {
        "verdict": verdict,
        "reason": reason,
        "fits": fits,
        "mods": [
            {
                "lines": m["lines"], "type": m["type"], "tier": m["tier"], "tiers": m["tiers"], "good": m["good"],
                "fits": any(b in m["use"] for b in (*fits, "any")),
            }
            for m in mods
        ],
    }


# ---------------------------------------------------------------------------------------------
# Price check (only when the user asks for one, and only while the live price check is on)
# ---------------------------------------------------------------------------------------------
_PRICE_SHARE = 0.9
# A roll in the lowest quarter of its tiers adds nothing to the price
_WORTHLESS_QUALITY = 0.25
_DEFENCES = {
    "armour": "min_armour", "evasion_rating": "min_evasion", "energy_shield": "min_energy_shield",
    "runic_ward": "min_runic_ward", "spirit": "min_spirit",
}
# Mods the totals of a weapon or armour piece already count: another mix with the same total is worth the same
_IN_DPS = re.compile(r"^adds \d+ to \d+ \w+ damage$|increased (?:physical damage|attack speed)$")
_DEFENCE = r"(?:armour|evasion(?: rating)?|(?:maximum )?energy shield|(?:maximum )?runic ward|spirit)"
_IN_DEFENCES = re.compile(rf"^(?:\+\d+ to|\d+% increased) {_DEFENCE}(?:(?:, | and |, and ){_DEFENCE})*$")
# Rolls of a unique where a higher number is worse, or may be
_HIGHER_IS_WORSE = re.compile(r"\breduced\b|\bless\b|^-|^lose\b", re.IGNORECASE)
# Text that stays one argument in any shell: no quotes, $, backtick or backslash. An item can come from a stranger
_SHELL_SAFE = re.compile(r"[\w +%.,:'()/-]+")


def _loosened(line: str) -> str:
    """The line with its rolls 10% lower. Small numbers stay: +4 to skill levels is another item than +5."""
    return re.sub(r"\d+", lambda n: str(math.floor(int(n[0]) * _PRICE_SHARE)) if int(n[0]) >= 10 else n[0], line)


def _totals(item: dict[str, Any], parsed: dict[str, Any]) -> tuple[dict[str, int], re.Pattern[str] | None]:
    """The DPS or defences to ask for, and the mods they already count."""
    if _kind(item) == "weapon":
        dps = parsed.get("dps") or {}
        total = float(dps.get("total_dps") or 0)
        found = {"min_dps": total}
        for key, name in (("physical_dps", "min_pdps"), ("elemental_dps", "min_edps")):
            if total and float(dps.get(key) or 0) >= total * 0.8:
                found = {name: float(dps[key])}
        counted = _IN_DPS
    else:
        defences = parsed.get("defences") or {}
        found = {name: float(defences.get(key) or 0) for key, name in _DEFENCES.items()}
        counted = _IN_DEFENCES
    totals = {name: math.floor(value * _PRICE_SHARE) for name, value in found.items() if value}
    return totals, counted if totals else None


def price_spec(item: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any] | None:
    """A trade search for items at least as good as this one, for ``trade_price.price_similar``.

    Every mod somebody would pay for is in it, the most valuable first: a search for one or two of them finds the
    worst item that happens to have them. ``parsed`` is the item parser's result for the same (English) text.
    """
    name, category, base = parsed.get("name"), parsed.get("item_class"), parsed.get("base_type")
    spec: dict[str, Any] = {
        "similar": True, "status": "securable", "corrupted": "corrupted" in (parsed.get("properties") or {}),
    }
    lines = list(item.get("explicits") or [])
    if _is_unique(item):
        # As rolled: 10% can be most of a unique's range, and a top roll is often worth several times an average one
        rolls = [line for line in lines if re.search(r"\d", line) and not _HIGHER_IS_WORSE.search(line)]
        named = {"item_name": name, "rarity": "unique", **({"base_type": base} if base and base != name else {})}
        return {**spec, **named, **({"stats": rolls} if rolls else {})} if name else None
    if not category or not (lines or _kind(item) == "weapon"):
        return None

    totals, counted = _totals(item, parsed)
    spec = {**spec, "category": category, "rarity": "nonunique", **totals}
    if not totals and str(item.get("rarity") or "").upper() == "RARE" and base:
        spec["base_type"] = base  # Its implicit; a magic item's base cannot be told from its name
    builds = (assess_item(item) or {}).get("fits")
    ranked = []
    for mod in _judged_mods(item):
        wanted = [ln for ln in mod["lines"] if not _FILLER.search(ln.lower()) and not (counted and counted.search(ln.lower()))]
        # The main mod of another build counts too: +1 to Minion Skills sells a ring with Life and resistances
        worth = max(
            (w for build, w in mod["use"].items() if not builds or mod["main"] or build in (*builds, "any")), default=0.0
        )
        if wanted:
            ranked.append(((worth, mod["main"], mod["good"], 1.0 if mod["quality"] is None else mod["quality"]), wanted))
    paid_for = [entry for entry in ranked if entry[0][-1] > _WORTHLESS_QUALITY]
    # Never down to a single mod: that finds the worst item that has it
    ranked = sorted(paid_for if totals or len(paid_for) > 1 else ranked, key=lambda entry: entry[0], reverse=True)
    stats = [_loosened(line) for _, wanted in ranked for line in wanted]
    return {**spec, **({"stats": stats} if stats else {})} if stats or totals else None


def price_arguments(spec: dict[str, Any]) -> str:
    """``price_spec`` as the arguments of ``poe2_tool.py trade-price``, for the model to run in a shell.

    A mod with a character that could end the argument is left out; a name with one gives "".
    """
    if not all(_SHELL_SAFE.fullmatch(value) for value in spec.values() if isinstance(value, str)):
        return ""
    out = ["--similar"]
    for key, value in spec.items():
        flag = {"item_name": "name", "base_type": "base"}.get(key, key.replace("_", "-"))
        if key == "corrupted":
            out.append(f"--corrupted {'yes' if value else 'no'}")
        elif key == "stats":
            out += [f'--stat "{line}"' for line in value if _SHELL_SAFE.fullmatch(line)]
        elif key != "similar":
            out.append(f'--{flag} "{value}"' if isinstance(value, str) else f"--{flag} {value}")
    return " ".join(out)
