"""Live PoE 2 price check against the official trade2 API.

Runs the same query the trade link opens (``build_trade_query``), then reads the
cheapest listings: one ``search`` request plus up to two ``fetch`` requests.

GGG bans an IP for minutes when it goes past a trade rate limit, so this module
never queues or waits. Before every price check it works out, from the limits
the API itself reports in ``X-Rate-Limit-*`` headers, whether the whole check
fits with one request of headroom on every rule. If it does not, it sends
nothing and answers "try again in N seconds/minutes".

The web app's agent runs every check in a new ``poe2_tool.py`` process, so the
guard's counters and the result cache live in ``data/trade_price_state.json``
(wall-clock times), guarded by a lock file: each process sees what the previous
ones sent, and two processes never check at the same moment.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import statistics
import time
from collections import deque
from pathlib import Path
from typing import Any, AsyncIterator, Callable
from urllib.parse import quote

import httpx

from app.tools.trade import HEADERS, TRADE_SITE, build_trade_query, load_trade_data

SEARCH_URL = TRADE_SITE + "/api/trade2/search/poe2/{league}"
FETCH_URL = TRADE_SITE + "/api/trade2/fetch/{ids}?query={query_id}"
FETCH_BATCH = 10  # the fetch endpoint takes at most 10 ids per request
LISTINGS_TO_READ = 20  # -> two fetch requests
CHEAPEST_SHOWN = 5
CACHE_TTL_SECONDS = 5 * 60
HEADROOM = 1  # never use the last request of any rule
STATE_PATH = Path(__file__).resolve().parents[2] / "data" / "trade_price_state.json"
LOCK_TIMEOUT_SECONDS = 20.0
STALE_LOCK_SECONDS = 60.0  # a crashed process's lock file is ignored after this

# Limits the API reported on 2026-12-18 ("max:period:penalty", seconds). Used until the
# first response tells us the live values, so the very first check is guarded too.
DEFAULT_RULES = {
    "search": "5:10:60,15:60:300,30:300:1800,600:21600:3600",
    "fetch": "12:4:10,16:12:300,50:300:300,1000:21600:1800",
}


def _parse_triples(header: str | None) -> list[tuple[int, int, int]]:
    out = []
    for part in (header or "").split(","):
        bits = part.strip().split(":")
        if len(bits) == 3 and all(b.strip().isdigit() for b in bits):
            out.append((int(bits[0]), int(bits[1]), int(bits[2])))
    return out


def format_wait(seconds: float) -> str:
    """12.3 -> '13 seconds', 61 -> '2 minutes', 3600 -> '60 minutes'."""
    s = max(1, math.ceil(seconds))
    if s < 60:
        return f"{s} second{'s' if s != 1 else ''}"
    m = math.ceil(s / 60)
    return f"{m} minute{'s' if m != 1 else ''}"


class RateGuard:
    """Tracks trade API rate limits per policy and refuses requests that would get close to them."""

    def __init__(self, clock: Callable[[], float] = time.time, state_path: Path | None = None) -> None:
        # Wall-clock time: timestamps saved by one process must mean the same to the next one
        self.clock = clock
        self.state_path = state_path
        self.rules: dict[str, list[tuple[int, int, int]]] = {p: _parse_triples(r) for p, r in DEFAULT_RULES.items()}
        self.sent: dict[str, deque[float]] = {p: deque() for p in DEFAULT_RULES}
        # (time of response, [(hits, period, restricted_seconds)]) as last reported by the server
        self.server_state: dict[str, tuple[float, list[tuple[int, int, int]]]] = {}
        self.blocked_until: dict[str, float] = {}
        # query key -> (time, result); shared through the state file like the counters
        self.cache: dict[str, tuple[float, dict[str, Any]]] = {}

    # -- persistence (only with a state_path) -------------------------------------------
    def load(self) -> None:
        """Merge what other processes saved: their sent requests, the server's counters, blocks, cache."""
        if not self.state_path:
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for policy, rules in (raw.get("rules") or {}).items():
            parsed = [tuple(int(x) for x in r) for r in rules if len(r) == 3]
            if parsed:
                self.rules[policy] = parsed
        for policy, times in (raw.get("sent") or {}).items():
            merged = sorted(set(self.sent.get(policy, deque())) | {float(t) for t in times})
            self.sent[policy] = deque(merged)
        for policy, (at, state) in (raw.get("server_state") or {}).items():
            if float(at) >= self.server_state.get(policy, (0.0, []))[0]:
                self.server_state[policy] = (float(at), [tuple(int(x) for x in r) for r in state])
        for policy, until in (raw.get("blocked_until") or {}).items():
            self.blocked_until[policy] = max(self.blocked_until.get(policy, 0.0), float(until))
        for key, (at, result) in (raw.get("cache") or {}).items():
            if float(at) > self.cache.get(key, (0.0, {}))[0]:
                self.cache[key] = (float(at), result)

    def save(self) -> None:
        if not self.state_path:
            return
        now = self.clock()
        longest = {p: max((per for _, per, _ in r), default=0) for p, r in self.rules.items()}
        data = {
            "rules": {p: [list(r) for r in rules] for p, rules in self.rules.items()},
            "sent": {p: [t for t in q if now - t < longest.get(p, 0)] for p, q in self.sent.items()},
            "server_state": {p: [at, [list(r) for r in st]] for p, (at, st) in self.server_state.items()},
            "blocked_until": {p: t for p, t in self.blocked_until.items() if t > now},
            "cache": {k: [at, res] for k, (at, res) in self.cache.items() if now - at < CACHE_TTL_SECONDS},
        }
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    def wait_needed(self, policy: str, count: int = 1) -> float:
        """Seconds until `count` more requests fit under every rule with headroom; 0 = send now."""
        now = self.clock()
        wait = max(0.0, self.blocked_until.get(policy, 0.0) - now)
        sent = self.sent.setdefault(policy, deque())
        reported_at, reported = self.server_state.get(policy, (0.0, []))
        for limit, period, _penalty in self.rules.get(policy, []):
            ours = [t for t in sent if now - t < period]
            # The server's count also includes requests made elsewhere from this IP (the trade site
            # in a browser, other tools): trust it for as long as its window can still hold them.
            server_hits = next((h for h, p, _ in reported if p == period), 0) if now - reported_at < period else 0
            used = max(len(ours), server_hits)
            allowed = limit - HEADROOM
            if used + count <= allowed:
                continue
            if len(ours) >= server_hits and ours:
                # oldest requests have to leave the window until `count` fit
                must_expire = used + count - allowed
                free_at = ours[min(must_expire, len(ours)) - 1] + period
            else:
                free_at = reported_at + period
            wait = max(wait, free_at - now)
        return wait

    def record_sent(self, policy: str) -> None:
        now = self.clock()
        sent = self.sent.setdefault(policy, deque())
        sent.append(now)
        longest = max((p for _, p, _ in self.rules.get(policy, [])), default=0)
        while sent and now - sent[0] >= longest:
            sent.popleft()

    def update(self, policy: str, headers: Any, status: int) -> None:
        """Learn the live limits and state from a response's X-Rate-Limit-* / Retry-After headers."""
        now = self.clock()
        rules = _parse_triples(headers.get("x-rate-limit-ip"))
        if rules:
            self.rules[policy] = rules
        state = _parse_triples(headers.get("x-rate-limit-ip-state"))
        if state:
            self.server_state[policy] = (now, state)
            restricted = max((r for _, _, r in state), default=0)
            if restricted:
                self.blocked_until[policy] = max(self.blocked_until.get(policy, 0.0), now + restricted)
        if status == 429:
            try:
                retry = float(headers.get("retry-after") or 60)
            except ValueError:
                retry = 60.0
            self.blocked_until[policy] = max(self.blocked_until.get(policy, 0.0), now + retry)


GUARD = RateGuard(state_path=STATE_PATH)
_lock = asyncio.Lock()


class LockBusy(Exception):
    pass


@contextlib.asynccontextmanager
async def _process_lock(guard: RateGuard) -> AsyncIterator[None]:
    """Cross-process lock next to the state file (no-op for an in-memory guard)."""
    if not guard.state_path:
        yield
        return
    lock = guard.state_path.with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > STALE_LOCK_SECONDS:
                    lock.unlink(missing_ok=True)
                    continue
            except OSError:
                continue
            if time.monotonic() > deadline:
                raise LockBusy() from None
            await asyncio.sleep(0.05)
    try:
        yield
    finally:
        os.close(fd)
        with contextlib.suppress(OSError):
            lock.unlink()


def summarize_listings(items: list[dict[str, Any]], total: int) -> dict[str, Any]:
    """Cheapest price and a typical price from the cheapest listings (asking prices, not sales)."""
    by_currency: dict[str, list[float]] = {}
    cheapest = []
    for it in items:
        price = (it.get("listing") or {}).get("price") or {}
        amount, currency = price.get("amount"), price.get("currency")
        if amount is None or not currency:
            continue
        by_currency.setdefault(currency, []).append(float(amount))
        item = it.get("item") or {}
        if len(cheapest) < CHEAPEST_SHOWN:
            name = " ".join(x for x in (item.get("name"), item.get("typeLine") or item.get("baseType")) if x)
            cheapest.append({
                "price": f"{_fmt_amount(amount)} {currency}",
                "item": name,
                "listed": (it.get("listing") or {}).get("indexed"),
            })
    if not by_currency:
        return {"summary": f"No priced listings among the cheapest results ({total} match).", "total": total,
                "price": None, "other_currencies": [], "cheapest": cheapest}

    main = max(by_currency, key=lambda c: len(by_currency[c]))
    amounts = sorted(by_currency[main])
    # Drop the cheapest 10% when there are enough listings: bait listings that never sell sit there.
    trimmed = amounts[len(amounts) // 10:] if len(amounts) >= 10 else amounts
    price = {
        "currency": main,
        "min": _fmt_amount(amounts[0]),
        "median": _fmt_amount(statistics.median(trimmed)),
        "max": _fmt_amount(amounts[-1]),
        "listings": len(amounts),
    }
    others = [
        {"currency": c, "listings": len(v), "min": _fmt_amount(min(v))}
        for c, v in sorted(by_currency.items(), key=lambda kv: -len(kv[1])) if c != main
    ]
    matched = "10,000+" if total >= 10000 else str(total)  # the search API stops counting at 10,000
    summary = (
        f"Cheapest: {price['min']} {main}. Typical: {price['median']} {main} "
        f"(median of the {len(amounts)} cheapest listings). {matched} listings match."
    )
    if others:
        # The trade site sorts across currencies by value, so these sit among the same cheapest listings.
        also = ", ".join(f"{o['listings']} in {o['currency']} (from {o['min']})" for o in others)
        summary += f" Also listed: {also}."
    return {"summary": summary, "total": total, "price": price, "other_currencies": others, "cheapest": cheapest}


def _fmt_amount(value: float) -> float | int:
    value = round(float(value), 2)
    return int(value) if value.is_integer() else value


def _limited(wait: float, link: dict[str, Any]) -> dict[str, Any]:
    return {
        "error": "rate_limited",
        "retry_after_seconds": math.ceil(wait),
        "message": (
            f"The trade API limit is close, so no request was sent. Try again in {format_wait(wait)}. "
            "Going over the limit gets this IP locked out of trade for minutes."
        ),
        "url": link.get("url"),
        "league": link.get("league"),
    }


async def price_check(
    spec: dict[str, Any],
    *,
    client: httpx.AsyncClient | None = None,
    guard: RateGuard = GUARD,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Price-check the search a trade link would open. Never waits on a rate limit: it refuses instead."""
    try:
        data = data or await load_trade_data()
    except Exception as exc:
        return {"error": f"Could not load official trade data from pathofexile.com: {exc}"}
    link = build_trade_query(spec, data)
    base = {"url": link["url"], "league": link["league"], "warnings": link["warnings"]}
    if link.get("unresolved"):
        # A dropped filter would price a broader search (any ring instead of the ring asked for),
        # so nothing is sent and no rate-limit budget is spent.
        return {
            **base,
            "error": "unresolved_filters",
            "unresolved": link["unresolved"],
            "message": (
                "No price check was sent because these filters could not be matched: "
                + "; ".join(link["unresolved"])
                + ". Use English PoE 2 names and mod text (exact lines from the Turkish client also work) and try again."
            ),
        }

    key =json.dumps([link["league"], link["query"]], sort_keys=True)
    try:
        async with _lock, _process_lock(guard):
            guard.load()
            try:
                return await _locked_price_check(link, base, key, client, guard)
            finally:
                guard.save()
    except LockBusy:
        return {**base, "error": "busy", "message": "Another price check is running. Try again in a few seconds."}


async def _locked_price_check(
    link: dict[str, Any], base: dict[str, Any], key: str, client: httpx.AsyncClient | None, guard: RateGuard
) -> dict[str, Any]:
    hit = guard.cache.get(key)
    if hit and guard.clock() - hit[0] < CACHE_TTL_SECONDS:
        return {**hit[1], "cached": True}

    fetches = math.ceil(LISTINGS_TO_READ / FETCH_BATCH)
    wait = max(guard.wait_needed("search", 1), guard.wait_needed("fetch", fetches))
    if wait > 0:
        return _limited(wait, link)

    own_client = client is None
    client = client or httpx.AsyncClient(headers=HEADERS, timeout=20.0)
    try:
        guard.record_sent("search")
        resp = await client.post(SEARCH_URL.format(league=quote(link["league"])), json=link["query"])
        guard.update("search", resp.headers, resp.status_code)
        if resp.status_code == 429:
            return _limited(guard.wait_needed("search"), link)
        if resp.status_code != 200:
            return {**base, "error": f"Trade search failed (HTTP {resp.status_code}): {resp.text[:200]}"}
        found = resp.json()
        ids = found.get("result") or []
        total = int(found.get("total") or len(ids))
        if not ids:
            result = {**base, "summary": "No listings match these filters right now.", "total": 0,
                      "price": None, "other_currencies": [], "cheapest": []}
            guard.cache[key] = (guard.clock(), result)
            return {**result, "cached": False}

        items: list[dict[str, Any]] = []
        for start in range(0, min(len(ids), LISTINGS_TO_READ), FETCH_BATCH):
            wait = guard.wait_needed("fetch", 1)
            if wait > 0:
                if items:
                    break  # summarise what we already have rather than risk the limit
                return _limited(wait, link)
            batch = ",".join(ids[start:start + FETCH_BATCH])
            guard.record_sent("fetch")
            fr = await client.get(FETCH_URL.format(ids=batch, query_id=found.get("id", "")))
            guard.update("fetch", fr.headers, fr.status_code)
            if fr.status_code == 429:
                if items:
                    break
                return _limited(guard.wait_needed("fetch"), link)
            if fr.status_code != 200:
                return {**base, "error": f"Trade fetch failed (HTTP {fr.status_code}): {fr.text[:200]}"}
            items.extend(x for x in (fr.json().get("result") or []) if x)
    finally:
        if own_client:
            await client.aclose()

    result = {
        **base,
        **summarize_listings(items, total),
        "note": "Asking prices of live listings (instant buyout / in person), cheapest first; not completed sales.",
    }
    guard.cache[key] = (guard.clock(), result)
    return {**result, "cached": False}
