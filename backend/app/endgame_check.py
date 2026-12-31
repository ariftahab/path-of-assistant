"""Is this waystone, tablet, trial key, relic or boss key dangerous for the loaded build?

Wombgifts and liquid emotions get a card as well, which says what they are for.

Works on the Ctrl+C text alone: no PoB2 calculation and no AI CLI, so it is instant. A non-English copy
goes through the game's own text table line by line. A line the table does not know stays as it was copied
and is reported as unknown, never as safe.

The mods are those of patch 1.0.1 (107 waystone, 19 desecrated, about 90 tablet mods).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any

from app.instil_advice import EMOTIONS
from app.item_parser import SECTION_SEP, parse_single_item, strip_advanced_copy
from app.item_text_table import UI_LANG_TO_TABLE as UI_LANG_CODES
from app.item_text_table import load_table, split_trailing_tags
from app.item_translate import detect_language, is_english_item, strip_advanced_headers
from app.waystone_search import waystone_search

ELEMENTS = ("fire", "cold", "lightning")
DEFAULT_MAX_RES = 75

# Highest monster level a curse affects, by gem level (PoB2: skill_curses_cannot_apply_to_targets_above_level,
# the same for every curse). From gem level 18 on there is no limit.
CURSE_LEVEL_CAPS = (20, 23, 25, 29, 32, 36, 39, 43, 47, 52, 56, 61, 66, 72, 74, 76, 78)
CURSES = {"Despair", "Dominate", "Elemental Weakness", "Enfeeble", "Curse of Repulsion", "Repulsion", "Temporal Chains", "Vulnerability"}
# What the Elemental Weakness gem takes at level 1 and at its best. The game does not say which one maps use.
WEAKNESS_MIN, WEAKNESS_MAX = 40, 59

AILMENT_CHARMS = {
    "freeze": "Thawing", "ignite": "Dousing", "shock": "Grounding",
    "bleeding": "Staunching", "poison": "Antidote", "stun": "Stone",
}

BOSS_OF_KEY = {
    "Ancient Crisis Fragment": "The Arbiter of Ash",
    "Faded Crisis Fragment": "The Arbiter of Ash",
    "Weathered Crisis Fragment": "The Arbiter of Ash",
    "Origin Core": "The Arbiter of Divinity",
    "Origin Cradle": "The Arbiter of Divinity",
    "Origin Spark": "The Arbiter of Divinity",
    "Raven's Reflection": "The Raven Trickster",
    "Kulemak's Invitation": "Vessel of Kulemak",
    "Call of the Shadows": "The Bodach",
}

# Wombgift -> the branch of the Genesis Tree it grows in (see endgame_trees)
WOMBGIFTS = {"Ornate": "amulet", "Signet": "ring", "Banded": "belt", "Lavish": "currency", "Revelatory": "breachstone"}
_WOMBGIFT_RE = re.compile(rf"\b({'|'.join(WOMBGIFTS)}) Wombgift\b")

STATUS_LINES = {
    "Corrupted", "Twice Corrupted", "Unidentified", "Mirrored", "Sanctified", "Fractured Item",
}
_LABEL_RE = re.compile(r"^[^:：]{1,40}[:：]\s*\S")
_TIER_RE = re.compile(r"Waystone \(Tier (\d+)\)")
_AREA_LEVEL_RE = re.compile(r"^(?:Area Level|Monster Level): (\d+)")
_HOW_TO_RE = re.compile(r"^(?:Can be used in|Right click|Place |Take this item|Travel to)")
_CONTINUATION = "after killing a Rare or Unique monster"

Verdict = tuple[str, str | None, dict[str, Any]]


# -- the build -----------------------------------------------------------------------------------


def _curse_gems(skills: list[dict[str, Any]]) -> dict[str, int | None]:
    """Curse name -> gem level, also of curses socketed in Blasphemy (they are listed among its supports)."""
    found: dict[str, int | None] = {}
    for skill in skills:
        for gem in (skill, *(skill.get("supports") or [])):
            if gem.get("name") in CURSES:
                level = gem.get("level")
                found[gem["name"]] = int(level) if isinstance(level, (int, float)) else None
    return found


def build_profile(loaded_build: dict[str, Any] | None) -> dict[str, Any] | None:
    """The build's own numbers the mods are judged by. None without PoB2 stats (no build, or a web guide)."""
    raw = ((loaded_build or {}).get("pob_stats") or {}).get("raw") or {}
    if raw.get("FireResist") is None:
        return None
    variant = (loaded_build.get("variants") or [{}])[0]

    def stat(name: str) -> float:
        return float(raw.get(name) or 0)

    names = {str(k.get("name")) for k in (variant.get("passives") or {}).get("keystones") or []}
    charms = " ".join(
        f"{i.get('name')} {i.get('base_type')}" for i in variant.get("items") or [] if str(i.get("slot") or "").startswith("charm")
    )
    pool = stat("Life") + stat("EnergyShield")
    recovery = sum(stat(s) for s in ("LifeRegenRecovery", "EnergyShieldRegenRecovery", "LifeLeechGainRate", "EnergyShieldLeechGainRate"))
    return {
        "res": {e: stat(f"{e.capitalize()}Resist") for e in (*ELEMENTS, "chaos")},
        "overcap": {e: stat(f"{e.capitalize()}ResistOverCap") for e in (*ELEMENTS, "chaos")},
        "ci": "Chaos Inoculation" in names or stat("Life") == 1,
        "armour_dr": stat("PhysicalDamageReduction"),
        "evade": stat("EvadeChance"),
        "crit_bonus": min(stat("CritChance"), 100) / 100 * max(stat("CritMultiplier") - 1, 0),
        "relies_on_recovery": stat("EnergyShield") > stat("Life") / 2 or (pool > 0 and recovery / pool >= 0.03),
        "ward": stat("Ward"),
        # The largest hit of each type the character survives, by PoB2
        "max_hit": {t: stat(f"{t.capitalize()}MaximumHitTaken") for t in ("physical", *ELEMENTS, "chaos")},
        "charms": {ailment for ailment, charm in AILMENT_CHARMS.items() if f"{charm} Charm" in charms},
        "curses": _curse_gems(variant.get("skills") or []),
    }


# -- the rules -----------------------------------------------------------------------------------
# Each takes the build profile (None without one) and the number in the mod, and returns
# (level, reason, values for the reason). The texts are in frontend/src/lib/messages.ts ("eg.r_<reason>").


def _res_counts(profile: dict[str, Any] | None, elements: tuple[str, ...], lowered: Callable[[float, float], float]) -> Verdict:
    """How much more damage gets through when a resistance counts as less than it is."""
    if profile and profile["ci"]:
        elements = tuple(e for e in elements if e != "chaos")
    worst: tuple[float, int] = (0.0, 0)
    hit: list[str] = []
    for element in elements:
        res = profile["res"][element] if profile else DEFAULT_MAX_RES
        spare = profile["overcap"][element] if profile else 0
        now = lowered(res, spare)
        more = (100 - now) / max(100 - res, 1) - 1
        if more > 0:
            hit.append(element)
            worst = max(worst, (more, round(now)))
    if not hit:
        return "safe", "res_below_cap", {}
    return ("danger" if worst[0] >= 0.3 else "caution"), "res_counts", {"elements": hit, "to": worst[1], "pct": round(worst[0] * 100)}


def _max_res(profile, n):
    # Resistance above the cap is no help: the cap itself moves
    return _res_counts(profile, (*ELEMENTS, "chaos"), lambda res, spare: min(res, (res if spare > 0 else max(res, DEFAULT_MAX_RES)) - n))


def _penetration(profile, n):
    return _res_counts(profile, ELEMENTS, lambda res, _spare: res - n)


def _elemental_weakness(profile, _n):
    if not profile:
        return "caution", "depends", {}
    spare = min(profile["overcap"][e] for e in ELEMENTS)
    level = "safe" if spare >= WEAKNESS_MAX else "caution" if spare >= WEAKNESS_MIN / 2 else "danger"
    return level, "weakness", {"n": round(spare), "min": WEAKNESS_MIN, "max": WEAKNESS_MAX}


def _extra_damage(element: str):
    def rule(profile, n):
        if profile and element == "chaos" and profile["ci"]:
            return "safe", "ci_immune", {}
        res = profile["res"][element] if profile else (0 if element == "chaos" else DEFAULT_MAX_RES)
        gain = n * (100 - res) / 100
        level = "danger" if gain >= 12 else "caution" if gain >= 4 else "safe"
        return level, "extra_damage", {"elements": [element], "n": round(res), "pct": round(gain)}

    return rule


def _armour_break(profile, _n):
    if not profile:
        return "caution", "depends", {}
    dr = profile["armour_dr"]
    return ("danger" if dr >= 40 else "caution" if dr >= 10 else "safe"), "armour", {"n": round(dr)}


def _accuracy(profile, _n):
    if not profile:
        return "caution", "depends", {}
    return ("caution" if profile["evade"] >= 20 else "safe"), "evasion", {"n": round(profile["evade"])}


def _less_crit(profile, n):
    if not profile:
        return "caution", "depends", {}
    lost = profile["crit_bonus"] * n / (1 + profile["crit_bonus"])
    return ("caution" if lost >= 5 else "safe"), "crit", {"pct": round(lost)}


def _less_recovery(profile, n):
    danger = bool(profile) and n >= 30 and profile["relies_on_recovery"]
    return ("danger" if danger else "caution"), "recovery", {"n": round(n)}


def _weaker_curses(profile, _n):
    if not profile:
        return "caution", "depends", {}
    names = sorted(profile["curses"])
    return ("caution", "curse_used", {"names": names}) if names else ("safe", "curse_none", {})


def _ailments(*ailments: str):
    def rule(profile, _n):
        if not profile:
            return "caution", "depends", {}
        if ailments == ("poison",) and profile["ci"]:
            return "safe", "ci_immune", {}
        missing = [a for a in ailments if a not in profile["charms"]]
        return ("caution", "no_charm", {"ailments": missing}) if missing else ("safe", "charm", {})

    return rule


def _always(level: str, reason: str | None = None):
    return lambda _profile, _n: (level, reason, {})


# The first pattern that matches decides. Rewards come after the dangers they could be mistaken for.
_RULES: list[tuple[re.Pattern[str], Callable[[dict[str, Any] | None, float], Verdict]]] = [
    (re.compile(pattern, re.IGNORECASE), rule)
    for pattern, rule in [
        (r"^-(\d+)% (?:to )?maximum Player Resistances", _max_res),
        (r"^Monster Damage Penetrates (\d+)% Elemental Resistances", _penetration),
        (r"Cursed with Elemental Weakness", _elemental_weakness),
        (r"Cursed with ", _always("caution", "weaker_you")),
        (r"^Monsters deal (\d+)% of Damage as Extra Fire", _extra_damage("fire")),
        (r"^Monsters deal (\d+)% of Damage as Extra Cold", _extra_damage("cold")),
        (r"^Monsters deal (\d+)% of Damage as Extra Lightning", _extra_damage("lightning")),
        (r"^Monsters deal (\d+)% of Damage as Extra Chaos", _extra_damage("chaos")),
        (r"^Monsters Break Armour", _armour_break),
        (r"^Monsters have \d+% increased Accuracy", _accuracy),
        (r"^Monsters take (\d+)% reduced Extra Damage from Critical Hits", _less_crit),
        (r"^Players have (\d+)% less Recovery Rate", _less_recovery),
        (r"^\d+% less effect of Curses on Monsters", _weaker_curses),
        (r"^Monsters are Hexproof", _weaker_curses),
        (r"^Monsters? have \d+% increased Elemental Ailment Application", _ailments("freeze", "ignite", "shock")),
        (r"^Monsters have \d+% chance to Poison", _ailments("poison")),
        (r"^Monsters have \d+% chance to inflict Bleeding", _ailments("bleeding")),
        (r"^Monsters have \d+% increased Stun Buildup", _ailments("stun")),
        (r"^Monsters have \d+% increased Freeze Buildup", _ailments("freeze")),
        (r"^Monsters have \d+% increased Shock Chance", _ailments("shock")),
        (r"^Monsters inflict \d+% increased Flammability", _ailments("ignite")),
        (r"^Area has patches of .*Ground", _always("caution", "ground")),
        (r"^Players gain \d+% reduced Flask Charges", _always("caution", "flasks")),
        (
            r"^Players have \d+% less (?:Cooldown|Movement)|deal no damage for|^Players are Marked for Death|Grasping Vines? on Hit",
            _always("caution", "weaker_you"),
        ),
        (
            r"increased Monster Damage|^(?:Rare )?Monsters deal \d+% increased Damage|^Monsters have \d+% increased (?:Attack|Critical|Area)"
            r"|^Monsters have \+?\d+% (?:to )?Critical Damage Bonus|^Monsters fire \d+ additional|^Monsters have \d+% chance to steal",
            _always("caution", "harder_hits"),
        ),
        (
            r"more Monster Life|Monster Elemental Resistances|^Monsters are (?:Armoured|Evasive)|as Extra maximum Energy Shield"
            r"|^Monsters have \d+% increased (?:Ailment Threshold|Stun Threshold|Armour)",
            _always("safe", "slower"),
        ),
        (
            r"Delirious$|increased Deliriousness|never dissipates|overrun by the Abyssal|Rare Monsters? (?:in Map |in Area )?have .*additional Modifier"
            r"|extra Abyssal Modifier|to have Abyssal Modifiers|Eat the Souls|increased Difficulty and Reward|Unique Monsters have .*additional"
            r"|Map Bosses have .*additional|additional random Modifier|Abyssal (?:Boss|Depths)$|increased Effectiveness for each closed Pit"
            r"|Hunted by Azmeri|Map contains .*many packs|Effectiveness of Rare",
            _always("caution", "more_monsters"),
        ),
        # Unique relics
        (
            r"Armour, Evasion and Energy Shield are zero|^Cannot restore Honour|^Maximum Honour is 1$|cannot be Absorbed|deals \d+% more Damage",
            _always("danger", "trial_harder"),
        ),
        (
            r"^Rooms are unknown|^Cannot have Boons|^This item is destroyed|^Cannot be used with Trials|increased Merchant Prices",
            _always("caution", "trial_harder"),
        ),
        # What makes it worth running
        (
            r"(?:more|increased) .*(?:Waystones|Rarity|Pack Size|Magic and Rare Monsters|chance of Monster Modifiers|Effectiveness|Gold"
            r"|Experience|Quantity|Magic Monsters|number of Rare Monsters)|\d+% increased Rare Monsters"
            r"|^Players steal the Eaten Souls|^(?:Map|Area|Expeditions?) .*(?:contains?|contain|counts as|inhabited)"
            r"|\b(?:in Map|in Area|in your Maps|to a Map|Map Bosses|Abyss(?:es)?|Breach(?:es)?|Favours|Tribute|Vaal Beacons?|Wombgifts?|Remnants?)\b"
            r"|Honour|Sacred Water|Boon|Affliction|Merchant|Relics|Zarokh, the Temporal (?:drops|takes)|Trial (?:Map|completion)|completing",
            _always("reward"),
        ),
    ]
]


def _judge_mod(line: str, profile: dict[str, Any] | None) -> dict[str, Any]:
    body = split_trailing_tags(line)[0].strip().rstrip(".")
    for pattern, rule in _RULES:
        m = pattern.search(body)
        if m:
            level, reason, values = rule(profile, float(m.group(1)) if pattern.groups else 0.0)
            return {"text": body, "level": level, "reason": reason, "vars": values}
    return {"text": body, "level": "unknown", "reason": None, "vars": {}}


_ADDS_UP = {
    "damage": re.compile(r"^(\d+)% increased Monster Damage$"),
    "extra": re.compile(r"^Monsters deal (\d+)% of Damage as Extra (Fire|Cold|Lightning|Chaos)$"),
    "max_res": re.compile(r"^-(\d+)% (?:to )?maximum Player Resistances$"),
    "penetration": re.compile(r"^Monster Damage Penetrates (\d+)% Elemental Resistances$"),
    "weakness": re.compile(r"Cursed with (Elemental Weakness)$"),
}


def _taken(profile: dict[str, Any], found: list[tuple[str, re.Match[str]]]) -> dict[str, float]:
    """How many times the damage of a hit of each type gets through with these mods."""
    total = {kind: sum(float(m.group(1)) for k, m in found if k == kind) for kind in ("damage", "max_res", "penetration")}
    cursed = any(kind == "weakness" for kind, _m in found)

    def through(element: str, bare: bool = False) -> float:
        if element == "physical":
            return 100 - profile["armour_dr"]
        if element == "chaos" and profile["ci"]:
            return 0
        res, spare = profile["res"][element], profile["overcap"][element]
        if bare:
            return max(100 - res, 1)
        elemental = element in ELEMENTS
        cap = res if spare > 0 else max(res, DEFAULT_MAX_RES)
        now = min(res + spare - (WEAKNESS_MIN if cursed and elemental else 0), cap - total["max_res"])
        return max(100 - now + (total["penetration"] if elemental else 0), 1)

    extra = sum(float(m.group(1)) / 100 * through(m.group(2).lower()) for kind, m in found if kind == "extra")
    return {
        hit: (1 + total["damage"] / 100) * (through(hit) + extra) / max(through(hit, bare=True), 1)
        for hit in profile["max_hit"]
        if not (hit == "chaos" and profile["ci"])
    }


def _combined_risk(texts: list[str], profile: dict[str, Any] | None) -> dict[str, Any] | None:
    """The largest hit the character survives with all damage mods at once. None when fewer than two of them count.

    Critical hits, speed and ailments are left out: what a monster has of them without the mod is not known here.
    """
    if not profile or not all(0 < n < math.inf for t, n in profile["max_hit"].items() if not (t == "chaos" and profile["ci"])):
        return None
    found = [(kind, m) for text in texts for kind, pattern in _ADDS_UP.items() if (m := pattern.search(text))]
    found = [one for one in found if max(_taken(profile, [one]).values()) > 1.001]
    if len(found) < 2:
        return None
    hits = [
        {"type": hit, "before": round(profile["max_hit"][hit]), "after": round(profile["max_hit"][hit] / times)}
        for hit, times in _taken(profile, found).items()
    ]
    worst = max(hits, key=lambda h: 1 - h["after"] / h["before"])
    lost = 1 - worst["after"] / worst["before"]
    # The weakest type is what kills: losing a third there is as bad as losing half of a strong one
    weakest_lost = 1 - min(h["after"] for h in hits) / min(h["before"] for h in hits)
    return {
        "level": "danger" if lost >= 0.5 or weakest_lost >= 1 / 3 else "caution" if lost >= 0.1 else "safe",
        "mods": len(found),
        "type": worst["type"],
        "pct": round(lost * 100),
        "hits": sorted(hits, key=lambda h: h["after"]),
    }


def _build_issues(kind: str, area_level: int | None, profile: dict[str, Any] | None) -> list[dict[str, Any]]:
    """What is wrong with the build itself for this content, whatever the item's mods are."""
    if not profile or kind not in ("waystone", "sekhemas", "chaos_trial", "key", "logbook"):
        return []
    issues = []
    low = [e for e in ELEMENTS if profile["res"][e] < DEFAULT_MAX_RES]
    if low:
        worst = min(profile["res"][e] for e in low)
        issues.append({
            "level": "danger" if worst < 50 else "caution", "reason": "res_low",
            "vars": {"elements": low, "n": round(worst), "max": DEFAULT_MAX_RES},
        })
    if profile["res"]["chaos"] < 0 and not profile["ci"]:
        issues.append({"level": "caution", "reason": "chaos_low", "vars": {"n": round(profile["res"]["chaos"])}})
    for name, gem_level in sorted(profile["curses"].items()):
        if area_level and gem_level and 0 < gem_level <= len(CURSE_LEVEL_CAPS) and CURSE_LEVEL_CAPS[gem_level - 1] < area_level:
            issues.append({
                "level": "caution", "reason": "curse_level",
                "vars": {"names": [name], "n": gem_level, "max": CURSE_LEVEL_CAPS[gem_level - 1], "level": area_level},
            })
    if kind == "sekhemas" and profile["ward"] > 0:
        issues.append({"level": "caution", "reason": "ward_honour", "vars": {}})
    return issues


# -- the item ------------------------------------------------------------------------------------


def _copy_language(raw_text: str) -> str:
    """UI code of the language the item was copied in: the stash search has to use the same."""
    source = strip_advanced_headers(raw_text)
    table = "" if is_english_item(source) else detect_language(source) or ""
    return next((code for code, name in UI_LANG_CODES.items() if name == table.lower()), "en")


def _english_sections(raw_text: str) -> list[list[tuple[str, bool]]]:
    """Sections of (line, known). Only the game's own text table translates; an unknown line stays as copied."""
    source = strip_advanced_headers(raw_text)
    if not is_english_item(source):
        table = load_table(detect_language(source) or "")
        if table:
            return [[(strip_advanced_copy(ln.text), ln.known) for ln in lines] for lines in table.translate_lines(source)]
    return [
        [(strip_advanced_copy(line), True) for line in part.split("\n") if line.strip()]
        for part in source.split(SECTION_SEP)
    ]


def _kind(item_class: str, header: list[str]) -> str | None:
    base = " ".join(header[-2:])
    if item_class == "Waystones" or "Waystone (Tier" in base:
        return "waystone"
    if re.search(r"\b(?:Breach|Expedition|Delirium|Ritual|Irradiated|Overseer|Abyss|Temple) Tablet\b", base):
        return "tablet"
    if item_class == "Trial Coins" or "Barya" in base:
        return "sekhemas"
    if "Inscribed Ultimatum" in (item_class, base):
        return "chaos_trial"
    if re.search(r"\b(?:Urn|Amphora|Vase|Seal|Coffer|Tapestry|Incense) Relic\b", base):
        return "relic"
    if "Logbook" in base and item_class.startswith("Expedition"):
        return "logbook"
    if item_class in ("Pinnacle Keys", "Map Fragments", "Breachstones", "Vault Keys"):
        return "key"
    if _WOMBGIFT_RE.search(base):
        return "wombgift"
    if item_class == "Stackable Currency" and header[-1] in EMOTIONS.values():
        return "emotion"
    return None


def _is_description(lines: list[tuple[str, bool]], english: bool) -> bool:
    """How-to-use and flavour text: no line of it is a known mod or has a number."""
    if english and _HOW_TO_RE.search(lines[0][0]):
        return True
    return not any((_is_mod(text) if english else known) or re.search(r"\d", text) for text, known in lines)


def _is_mod(line: str) -> bool:
    return _judge_mod(line, None)["level"] != "unknown"


def check_endgame_item(raw_text: str, loaded_build: dict[str, Any] | None) -> dict[str, Any] | None:
    """A comparison with an ``endgame`` report instead of a slot, or None when it is any other item."""
    sections = [s for s in _english_sections(raw_text) if s]
    if not sections:
        return None
    header = [text for text, _known in sections[0]]
    item_class = next((ln.split(":", 1)[1].strip() for ln in header if ln.startswith("Item Class:")), "")
    kind = _kind(item_class, header)
    if not kind:
        return None

    body, facts, statuses, area_level = [], [], set(), None
    for lines in sections[1:]:
        mods = []
        for text, known in lines:
            if text in STATUS_LINES:
                statuses.add(text)
            elif m := _AREA_LEVEL_RE.match(text):
                area_level = int(m.group(1))
                if kind != "waystone":  # the card writes a waystone's monster level itself
                    facts.append(text)
            elif _LABEL_RE.match(text):
                if not text.startswith("Item Level:"):
                    facts.append(text)
            elif re.match(r"Adds .* to a Map$|Empowers the Map Boss|\d+ uses? remaining", text):
                facts.append(text)
            elif text == _CONTINUATION:
                mods[-1:] = [(f"{mods[-1][0]} {text}", known)] if mods else []
            else:
                mods.append((text, known))
        if mods:
            body.append(mods)

    # A key or trial has no mods: its text says where it is used
    if kind in ("key", "logbook", "sekhemas", "chaos_trial", "wombgift", "emotion"):
        facts += [text for lines in body for text, _known in lines]
        body = []
    # The item's text ends with how to use it, a unique's flavour text stands before that
    english = is_english_item(strip_advanced_headers(raw_text))
    for _ in range(2 if "Rarity: Unique" in header else 1):
        # ponytail: relies on the game always printing that text; without it, a last section of only
        # unknown mods that have no number would be dropped here.
        if body and _is_description(body[-1], english):
            body.pop()

    profile = build_profile(loaded_build)
    mods = [_judge_mod(text, profile) for lines in body for text, _known in lines]
    if area_level is None and (m := _TIER_RE.search(" ".join(header))):
        area_level = 64 + int(m.group(1))
    issues = _build_issues(kind, area_level, profile)

    combined = _combined_risk([mod["text"] for mod in mods], profile) if kind == "waystone" else None

    levels = {entry["level"] for entry in (*mods, *issues, *([combined] if combined else []))}
    if "Unidentified" in statuses:
        verdict = "unidentified"
    elif found := next((level for level in ("danger", "caution", "unknown") if level in levels), None):
        verdict = found
    else:
        # Without a build nothing was judged for the character, so it is not called safe
        verdict = "safe" if profile and kind in ("waystone", "tablet") else "info"

    candidate = parse_single_item(f"\n{SECTION_SEP}\n".join("\n".join(text for text, _known in lines) for lines in sections))
    candidate["mods"] = [mod["text"] for mod in mods]
    report: dict[str, Any] = {
        "kind": kind,
        "verdict": verdict,
        "has_build": profile is not None,
        "area_level": area_level,
        "statuses": sorted(statuses),
        "facts": facts,
        "mods": mods,
        "issues": issues,
    }
    if combined:
        report["combined"] = combined
    if kind == "waystone" and profile:
        search = waystone_search(profile, _copy_language(raw_text))
        report["stash_search"] = {level: part["search"] for level, part in search.items()}
    if kind == "wombgift" and (m := _WOMBGIFT_RE.search(" ".join(header))):
        report["note"] = {"reason": f"grows_{WOMBGIFTS[m.group(1)]}", "vars": {}}
    elif kind == "emotion":
        report["note"] = {"reason": "instils", "vars": {}}
    if boss := next((boss for key, boss in BOSS_OF_KEY.items() if key in header), None):
        report["boss"] = boss
    name = candidate.get("name") or candidate.get("base_type") or "item"
    return {
        "verdict": "inspect",
        "matched_slot": None,
        "matched_slot_label": "",
        "available_slots": [],
        "candidate": candidate,
        "equipped": None,
        "deltas": {},
        "resistance_impact": [],
        "warnings": [],
        "summary": f"{name}: {verdict} for this build." if profile else f"{name}: {verdict} (no build loaded).",
        "endgame": report,
    }
