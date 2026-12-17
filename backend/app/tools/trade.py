"""Deterministic Path of Exile 2 trade search link builder.

Builds ready-to-open ``pathofexile.com/trade2`` search URLs with filters already
applied (category, rarity, unique/base name, weapon & armour minimums, level
requirement caps, price caps and explicit/pseudo stat filters).

The trade site identifies every modifier by an internal stat ID
(``explicit.stat_3299347043`` for ``# to maximum Life``), so guessing IDs from
memory produces broken searches. This module resolves human-readable mod text
against the official public trade data endpoints
(``/api/trade2/data/{leagues,stats,items,filters}``), which are cached in memory.

This module only builds URLs: it never calls the trade *search* API, never logs
in and never sends anything to the game. Live searches (price checks) live in
``trade_price.py``, behind a rate-limit guard shared by every process.
The query is embedded in the URL (``?q=<json>``), which the trade site reads on
page load.

Names and mod lines from the Turkish client ('Yüzük', 'Yeşildiş', 'Maksimum cana +60')
are translated with the game's own text table (``app.item_text_table``) when the
English lookup finds nothing. Anything still unmatched is listed in ``unresolved``.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from functools import lru_cache
from typing import Any
from urllib.parse import quote

import httpx

TRADE_SITE = "https://www.pathofexile.com"
TRADE_DATA_URL = TRADE_SITE + "/api/trade2/data/{kind}"
TRADE_SEARCH_URL = TRADE_SITE + "/trade2/search/poe2/{league}"
HEADERS = {
    "User-Agent": "PathOfAssistant/1.0 (+https://github.com/ariftahab/path-of-assistant)",
    "Accept": "application/json",
}
DATA_KINDS = ("leagues", "stats", "items", "filters")
DATA_TTL_SECONDS = 6 * 60 * 60

# Friendly aliases on top of the official category labels from /data/filters.
CATEGORY_ALIASES = {
    "2h sword": "weapon.twosword",
    "two handed sword": "weapon.twosword",
    "two-handed sword": "weapon.twosword",
    "greatsword": "weapon.twosword",
    "1h sword": "weapon.onesword",
    "one handed sword": "weapon.onesword",
    "one-handed sword": "weapon.onesword",
    "2h axe": "weapon.twoaxe",
    "2h mace": "weapon.twomace",
    "1h axe": "weapon.oneaxe",
    "1h mace": "weapon.onemace",
    "helm": "armour.helmet",
    "helmet": "armour.helmet",
    "body armour": "armour.chest",
    "body armor": "armour.chest",
    "chest": "armour.chest",
    "gloves": "armour.gloves",
    "boots": "armour.boots",
    "shield": "armour.shield",
    "amulet": "accessory.amulet",
    "ring": "accessory.ring",
    "belt": "accessory.belt",
    "charm": "flask.charm",
    "life flask": "flask.life",
    "mana flask": "flask.mana",
    "jewel": "jewel",
    "waystone": "map.waystone",
}

# Item properties the trade site exposes as numeric equipment filters.
EQUIPMENT_FILTERS = {
    "pdps": "pdps",
    "edps": "edps",
    "dps": "dps",
    "aps": "aps",
    "crit": "crit",
    "armour": "ar",
    "evasion": "ev",
    "energy_shield": "es",
    "spirit": "spirit",
    "block": "block",
    "rune_sockets": "rune_sockets",
}

STATUS_OPTIONS = {"available", "securable", "onlineleague", "online", "any"}
PRICE_CURRENCIES = {
    "exalted_divine", "aug", "transmute", "exalted", "regal", "chaos",
    "vaal", "alch", "divine", "annul", "mirror",
}
CURRENCY_ALIASES = {
    "ex": "exalted", "exalt": "exalted", "exalts": "exalted", "exalted orb": "exalted",
    "div": "divine", "divines": "divine", "divine orb": "divine",
    "c": "chaos", "chaos orb": "chaos",
}
STAT_TYPES = ("explicit", "implicit", "pseudo", "fractured", "crafted", "enchant", "rune", "desecrated", "skill")

_NUMBER_RE = re.compile(r"[+-]?\(?\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?\)?")
_FIRST_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")
_SPACES_RE = re.compile(r"\s+")

_data_cache: dict[str, tuple[float, Any]] = {}
_data_lock = asyncio.Lock()


# --------------------------------------------------------------------------- #
# Official trade data (cached)
# --------------------------------------------------------------------------- #
async def load_trade_data(kinds: tuple[str, ...] = DATA_KINDS) -> dict[str, Any]:
    """Fetch (and cache) the public trade2 data endpoints needed to build queries."""
    out: dict[str, Any] = {}
    async with _data_lock:
        missing = [
            k for k in kinds
            if k not in _data_cache or time.monotonic() - _data_cache[k][0] > DATA_TTL_SECONDS
        ]
        if missing:
            async with httpx.AsyncClient(headers=HEADERS, timeout=20.0, follow_redirects=True) as client:
                for kind in missing:
                    resp = await client.get(TRADE_DATA_URL.format(kind=kind))
                    resp.raise_for_status()
                    _data_cache[kind] = (time.monotonic(), resp.json().get("result", []))
        for kind in kinds:
            out[kind] = _data_cache[kind][1]
    return out


# --------------------------------------------------------------------------- #
# Game-client text (Turkish) -> English
# --------------------------------------------------------------------------- #
_TURKISH_PLURAL_RE = re.compile(r"(ler|lar)$")


def _game_table():
    from app.item_text_table import load_table

    return load_table("turkish")


def _tr_key(text: str) -> str:
    """Case-fold Turkish text so 'İşlenmemiş', 'işlenmemiş' and 'IŞLENMEMIŞ' compare equal.

    Python lowercases 'İ' to 'i' + U+0307 and 'I' to 'i' (not 'ı'), so dotted and
    dotless i are folded to one letter on both sides of the comparison.
    """
    return (text or "").strip().lower().replace("\u0307", "").replace("ı", "i")


@lru_cache(maxsize=4)
def _name_maps(table_id: int) -> dict[str, dict[str, str]]:
    table = _game_table()
    return {
        "category": {_tr_key(k): v for k, v in table.item_classes.items()},
        "item": {**{_tr_key(k): v for k, v in table.base_types.items()},
                 **{_tr_key(k): v for k, v in table.words.items()}},
    }


def translate_game_mod(text: str) -> str | None:
    """'Maksimum cana +60' -> '+60 to maximum Life', using the Turkish client's own templates."""
    table = _game_table()
    if table is None:
        return None
    # The client writes signed percentages as '%+30'; people often type '+%30'.
    for variant in dict.fromkeys((text, text.replace("+%", "%+"), text.replace("-%", "%-"))):
        english = table.mod_line(variant)
        if english and english != variant:
            return english
    return None


def translate_game_name(text: str, kind: str) -> str | None:
    """Turkish item class ('Yüzük'), unique name ('Yeşildiş') or base type -> English."""
    table = _game_table()
    if table is None:
        return None
    mapping = _name_maps(id(table))["category" if kind == "category" else "item"]
    key = _tr_key(text)
    for candidate in dict.fromkeys((key, _TURKISH_PLURAL_RE.sub("", key))):
        if candidate in mapping:
            return mapping[candidate]
    return None


# --------------------------------------------------------------------------- #
# Pure helpers (unit-tested without network)
# --------------------------------------------------------------------------- #
def normalize_mod_text(text: str) -> str:
    """Turn '+85 to maximum Life' / '# to maximum Life' into one comparable template."""
    t = (text or "").strip().lower()
    t = _NUMBER_RE.sub("#", t)
    t = t.replace("+#", "#").replace("-#", "#")
    t = t.replace("+", "")
    t = _SPACES_RE.sub(" ", t)
    return t.strip(" .")


def first_number(text: str) -> float | None:
    """Minimum value implied by mod text; 'Adds 10 to 20 ...' uses the average (how trade compares it)."""
    nums = [float(n) for n in _FIRST_NUMBER_RE.findall(text or "")]
    if not nums:
        return None
    value = (nums[0] + nums[1]) / 2 if len(nums) >= 2 and "# to #" in normalize_mod_text(text) else nums[0]
    # Keep the sign: '-10% to Fire Resistance' really means a minimum of -10.
    value = round(value, 2)
    return int(value) if float(value).is_integer() else value


def _stat_entries(stats_data: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries = []
    for group in stats_data or []:
        for entry in group.get("entries", []):
            entries.append(
                {
                    "id": entry["id"],
                    "text": entry["text"],
                    "type": entry.get("type") or group.get("id", ""),
                    "norm": normalize_mod_text(entry["text"]),
                }
            )
    return entries


def resolve_stat(
    text: str,
    stats_data: list[dict[str, Any]],
    stat_type: str | None = None,
    prefer_local: bool = False,
) -> dict[str, Any]:
    """Resolve human mod text to an official trade stat ID.

    Exact template matches win; otherwise every word of the query must appear in
    the stat text, and the shortest such stat is chosen. Explicit mods are
    preferred unless `stat_type` says otherwise. With ``prefer_local`` (searching
    weapons or armour) the "(Local)" twin of a stat wins: '12% increased Attack
    Speed' on a bow is the local mod, and the global one only rolls on other slots.
    """
    hit = _resolve_stat(text, stats_data, stat_type)
    if prefer_local and "error" not in hit and not hit["text"].endswith("(Local)"):
        twin = f"{hit['text']} (Local)"
        for entry in _stat_entries(stats_data):
            if entry["text"] == twin and entry["type"] == hit["type"]:
                return {**hit, "id": entry["id"], "text": entry["text"]}
    return hit


def _resolve_stat(
    text: str,
    stats_data: list[dict[str, Any]],
    stat_type: str | None = None,
) -> dict[str, Any]:
    if text.startswith(STAT_TYPES) and "." in text.split(" ")[0]:
        # Already a stat ID such as 'explicit.stat_3299347043' or 'pseudo.pseudo_total_life'.
        sid = text.split(" ")[0]
        for entry in _stat_entries(stats_data):
            if entry["id"] == sid:
                return {"id": sid, "text": entry["text"], "type": entry["type"], "exact": True, "alternatives": []}
        return {"error": f"Unknown stat ID '{sid}'."}

    query = normalize_mod_text(text)
    wanted_type = (stat_type or "").strip().lower() or None
    entries = _stat_entries(stats_data)
    if wanted_type:
        entries = [e for e in entries if e["type"] == wanted_type]
    type_rank = {t: i for i, t in enumerate(STAT_TYPES)}

    def rank(e: dict[str, Any]) -> tuple[int, int]:
        return (type_rank.get(e["type"], 99), len(e["norm"]))

    def wording(norm: str) -> str:
        # Same words, number placement ignored: 'total maximum life #' == '# total maximum life'.
        return _SPACES_RE.sub(" ", norm.replace("#", " ").replace("%", " ")).strip()

    exact = sorted((e for e in entries if e["norm"] == query), key=rank)
    if not exact:
        exact = sorted((e for e in entries if wording(e["norm"]) == wording(query)), key=rank)
    if exact:
        best = exact[0]
        return {
            "id": best["id"], "text": best["text"], "type": best["type"], "exact": True,
            "alternatives": [{"id": e["id"], "text": e["text"], "type": e["type"]} for e in exact[1:4]],
        }

    words = [w for w in re.split(r"[^a-z0-9#%]+", query) if w and w != "#"]
    if not words:
        return {"error": f"Could not understand stat text '{text}'."}
    partial = sorted(
        (e for e in entries if all(w in e["norm"] for w in words)),
        key=lambda e: (len(e["norm"]), type_rank.get(e["type"], 99)),
    )
    if not partial:
        return {"error": f"No trade stat matches '{text}'."}
    best = partial[0]
    return {
        "id": best["id"], "text": best["text"], "type": best["type"], "exact": False,
        "alternatives": [{"id": e["id"], "text": e["text"], "type": e["type"]} for e in partial[1:5]],
    }


def resolve_category(category: str, filters_data: list[dict[str, Any]]) -> str | None:
    """Map 'Two Hand Sword', '2h sword' or 'weapon.twosword' to a trade category option."""
    def key(text: str) -> str:
        # 'Two-Handed Sword', 'two hand sword' and 'twohandedsword' all compare equal.
        return re.sub(r"[^a-z0-9.]", "", text.lower()).replace("handed", "hand")

    wanted = key(category or "")
    if not wanted:
        return None
    options: dict[str, str] = {}
    for group in filters_data or []:
        for flt in group.get("filters", []):
            if flt.get("id") != "category":
                continue
            for opt in (flt.get("option") or {}).get("options", []):
                if opt.get("id"):
                    options[key(opt["id"])] = opt["id"]
                    options[key(str(opt.get("text", "")))] = opt["id"]
    # An alias only counts when its target is a real category in the live data,
    # so a stale alias never produces a silently broken filter.
    official = set(options.values())
    for alias, cat in CATEGORY_ALIASES.items():
        if cat in official:
            options.setdefault(key(alias), cat)
    for candidate in (wanted, wanted.rstrip("s")):
        if candidate in options:
            return options[candidate]
    return None


def resolve_item_name(name: str, items_data: list[dict[str, Any]]) -> dict[str, Any]:
    """Look up a unique name ('Greentusk') or base type ('Corroded Blade') in trade item data."""
    wanted = (name or "").strip().lower()
    uniques: list[dict[str, Any]] = []
    bases: list[str] = []
    for group in items_data or []:
        for entry in group.get("entries", []):
            if entry.get("name") and entry["name"].lower() == wanted:
                uniques.append({"name": entry["name"], "type": entry.get("type", "")})
            elif not entry.get("name") and str(entry.get("type", "")).lower() == wanted:
                bases.append(entry["type"])
    if uniques:
        return {"kind": "unique", "name": uniques[0]["name"], "types": [u["type"] for u in uniques]}
    if bases:
        return {"kind": "base", "type": bases[0]}
    return {"kind": "unknown"}


def pick_default_league(leagues_data: list[dict[str, Any]]) -> str:
    """Current softcore trade league (e.g. 'Conquerors of Wraeclast'), else Standard."""
    for league in leagues_data or []:
        lid = str(league.get("id", ""))
        if league.get("realm", "poe2") != "poe2":
            continue
        low = lid.lower()
        if lid in {"Standard", "Hardcore"} or low.startswith("hc ") or "hardcore" in low or "ssf" in low:
            continue
        return lid
    return "Standard"


def _num(value: Any) -> Any:
    """Keep URLs tidy: 12.0 -> 12."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _range(min_value: Any = None, max_value: Any = None) -> dict[str, Any] | None:
    value = {}
    if min_value is not None:
        value["min"] = _num(min_value)
    if max_value is not None:
        value["max"] = _num(max_value)
    return value or None


def build_trade_query(spec: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """Build the trade2 query JSON + URL from a friendly spec and official trade data."""
    warnings: list[str] = []
    unresolved: list[str] = []
    translations: list[dict[str, str]] = []

    def find_item(name: str) -> dict[str, Any]:
        found = resolve_item_name(name, data.get("items", []))
        if found["kind"] == "unknown":
            english = translate_game_name(name, "item")
            if english:
                found = resolve_item_name(english, data.get("items", []))
                if found["kind"] != "unknown":
                    translations.append({"from": name, "to": english})
        return found

    query: dict[str, Any] = {
        "status": {"option": spec.get("status") if spec.get("status") in STATUS_OPTIONS else "available"},
        "stats": [{"type": "and", "filters": [], "disabled": False}],
        "filters": {},
    }
    filters = query["filters"]

    def put(group: str, key: str, value: Any) -> None:
        filters.setdefault(group, {"filters": {}, "disabled": False})["filters"][key] = value

    league = spec.get("league") or pick_default_league(data.get("leagues", []))
    valid_leagues = {str(lg.get("id")) for lg in data.get("leagues", [])}
    if valid_leagues and league not in valid_leagues:
        warnings.append(f"League '{league}' is not an active trade league; valid: {sorted(valid_leagues)}.")

    if spec.get("item_name"):
        found = find_item(spec["item_name"])
        if found["kind"] == "unique":
            query["name"] = found["name"]
            base = str(spec.get("base_type") or "").strip()
            base = (translate_game_name(base, "item") or base).lower() if base else ""
            by_lower = {t.lower(): t for t in found["types"]}
            if base and base in by_lower:
                query["type"] = by_lower[base]
            else:
                if base:
                    warnings.append(
                        f"'{found['name']}' does not exist on base '{spec['base_type']}'; bases: {found['types']}."
                    )
                query["type"] = found["types"][0]
                if len(found["types"]) > 1:
                    warnings.append(
                        f"'{found['name']}' exists on several bases {found['types']}; using '{query['type']}'. "
                        "Pass base_type to pick another."
                    )
            if spec.get("rarity") and str(spec["rarity"]).lower() != "unique":
                # A unique name with any other rarity can never match a listing.
                warnings.append(
                    f"'{found['name']}' is a unique; rarity '{spec['rarity']}' was replaced with 'unique'."
                )
            spec = {**spec, "rarity": "unique"}
        elif found["kind"] == "base":
            query["type"] = found["type"]
        else:
            warnings.append(f"Item '{spec['item_name']}' was not found in trade item data; ignored.")
            unresolved.append(f"item_name: {spec['item_name']}")
    elif spec.get("base_type"):
        found = find_item(spec["base_type"])
        if found["kind"] == "base":
            query["type"] = found["type"]
        else:
            warnings.append(f"Base type '{spec['base_type']}' was not found in trade item data; ignored.")
            unresolved.append(f"base_type: {spec['base_type']}")

    if spec.get("category"):
        cat = resolve_category(spec["category"], data.get("filters", []))
        if not cat:
            english = translate_game_name(spec["category"], "category")
            cat = resolve_category(english, data.get("filters", [])) if english else None
            if cat:
                translations.append({"from": spec["category"], "to": english})
        if cat:
            put("type_filters", "category", {"option": cat})
        else:
            warnings.append(f"Unknown item category '{spec['category']}'; ignored.")
            unresolved.append(f"category: {spec['category']}")
    if spec.get("rarity"):
        rarity = str(spec["rarity"]).lower()
        if rarity in {"normal", "magic", "rare", "unique", "nonunique"}:
            put("type_filters", "rarity", {"option": rarity})
        else:
            warnings.append(f"Unknown rarity '{spec['rarity']}'; ignored.")
            unresolved.append(f"rarity: {spec['rarity']}")
    if spec.get("min_item_level") is not None:
        put("type_filters", "ilvl", {"min": _num(spec["min_item_level"])})

    for key, trade_key in EQUIPMENT_FILTERS.items():
        rng = _range(spec.get(f"min_{key}"), spec.get(f"max_{key}"))
        if rng:
            put("equipment_filters", trade_key, rng)

    if spec.get("max_level") is not None:
        put("req_filters", "lvl", {"max": _num(spec["max_level"])})

    if spec.get("corrupted") is not None:
        put("misc_filters", "corrupted", {"option": "true" if spec["corrupted"] else "false"})

    if spec.get("max_price") is not None:
        currency = str(spec.get("price_currency") or "exalted").lower()
        currency = CURRENCY_ALIASES.get(currency, currency)
        if currency not in PRICE_CURRENCIES:
            warnings.append(f"Unknown currency '{currency}'; using exalted.")
            unresolved.append(f"price_currency: {currency}")
            currency = "exalted"
        put("trade_filters", "price", {"max": _num(spec["max_price"]), "option": currency})

    # Mods on a weapon or armour piece are local ("(Local)" stats on the trade site)
    category_opt = (filters.get("type_filters", {}).get("filters", {}).get("category") or {}).get("option", "")
    prefer_local = str(category_opt).startswith(("weapon", "armour"))
    resolved_stats: list[dict[str, Any]] = []
    for raw in spec.get("stats") or []:
        item = {"text": raw} if isinstance(raw, str) else dict(raw)
        text = str(item.get("text") or item.get("id") or "").strip()
        if not text:
            continue
        hit = resolve_stat(text, data.get("stats", []), item.get("type"), prefer_local=prefer_local)
        english = None
        if "error" in hit or not hit["exact"]:
            # A line from the Turkish client: translate it with the game's text, then resolve that.
            english = translate_game_mod(text)
            if english:
                translated_hit = resolve_stat(english, data.get("stats", []), item.get("type"), prefer_local=prefer_local)
                if "error" not in translated_hit:
                    hit = translated_hit
                else:
                    english = None
        if "error" in hit:
            warnings.append(hit["error"])
            unresolved.append(f"stat: {text}")
            continue
        min_value = item.get("min")
        if min_value is None and "max" not in item:
            # '+85 to maximum Life' means "at least 85".
            min_value = first_number(english or text)
        value = _range(min_value, item.get("max"))
        stat_filter: dict[str, Any] = {"id": hit["id"], "disabled": False}
        if value:
            stat_filter["value"] = value
        query["stats"][0]["filters"].append(stat_filter)
        resolved_stats.append(
            {
                "requested": text,
                **({"translated": english} if english else {}),
                "matched": hit["text"],
                "id": hit["id"],
                "type": hit["type"],
                "exact": hit["exact"],
                **({"value": value} if value else {}),
                **({"alternatives": hit["alternatives"]} if hit["alternatives"] and not hit["exact"] else {}),
            }
        )
        if not hit["exact"]:
            warnings.append(f"'{text}' was fuzzy-matched to '{hit['text']}' ({hit['id']}); check alternatives.")

    if not query["stats"][0]["filters"]:
        query["stats"] = []
    if not filters:
        del query["filters"]

    payload = {"query": query, "sort": {"price": "asc"}}
    url = TRADE_SEARCH_URL.format(league=quote(league)) + "?q=" + quote(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    )
    return {
        "url": url,
        "league": league,
        "query": payload,
        "resolved_stats": resolved_stats,
        "translations": translations,
        "unresolved": unresolved,
        "warnings": warnings,
        "note": (
            "Open the URL in a browser; the trade site applies every filter on load. "
            "Results are sorted by price (cheapest first)."
        ),
    }


async def build_trade_search_link(spec: dict[str, Any]) -> dict[str, Any]:
    """Async entry point used by the CLI tool, the MCP server and the web agent."""
    try:
        data = await load_trade_data()
    except Exception as exc:  # network / Cloudflare problems
        return {"error": f"Could not load official trade data from pathofexile.com: {exc}"}
    return build_trade_query(spec, data)
