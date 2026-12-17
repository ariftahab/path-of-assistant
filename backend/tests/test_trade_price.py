from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

from app.tools import trade_price
from app.tools.trade_price import RateGuard, format_wait, price_check, summarize_listings
from tests.test_trade import DATA


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def listing(amount, currency="exalted", name="Rage Gyre", base="Iron Ring"):
    return {
        "listing": {"price": {"type": "~b/o", "amount": amount, "currency": currency}, "indexed": "2026-12-17T10:00:00Z"},
        "item": {"name": name, "typeLine": base},
    }


SEARCH_HEADERS = {
    "x-rate-limit-ip": "5:10:60,15:60:300,30:300:1800",
    "x-rate-limit-ip-state": "1:10:0,1:60:0,1:300:0",
}
FETCH_HEADERS = {
    "x-rate-limit-ip": "12:4:10,16:12:300,50:300:300",
    "x-rate-limit-ip-state": "1:4:0,1:12:0,1:300:0",
}


def test_format_wait():
    assert format_wait(0.2) == "1 second"
    assert format_wait(9.1) == "10 seconds"
    assert format_wait(60) == "1 minute"
    assert format_wait(61) == "2 minutes"


def test_guard_refuses_before_the_limit_and_says_when():
    clock = Clock()
    guard = RateGuard(clock)
    # search allows 5 per 10 s; with one request of headroom we stop after 4
    for _ in range(4):
        assert guard.wait_needed("search") == 0
        guard.record_sent("search")
        clock.t += 1
    wait = guard.wait_needed("search")
    assert wait > 0
    # the first request (t=1000) leaves the 10 s window at t=1010; now t=1004
    assert abs(wait - 6) < 1e-6
    clock.t += wait
    assert guard.wait_needed("search") == 0


def test_guard_trusts_the_servers_count_of_requests_made_elsewhere():
    clock = Clock()
    guard = RateGuard(clock)
    # the browser already used 4 of the 5 searches allowed per 10 s from this IP
    guard.update("search", {"x-rate-limit-ip": "5:10:60", "x-rate-limit-ip-state": "4:10:0"}, 200)
    assert guard.wait_needed("search") == 10
    clock.t += 10
    assert guard.wait_needed("search") == 0


def test_guard_honours_restriction_and_429():
    clock = Clock()
    guard = RateGuard(clock)
    guard.update("search", {"x-rate-limit-ip": "5:10:60", "x-rate-limit-ip-state": "6:10:60"}, 200)
    assert guard.wait_needed("search") == 60
    guard2 = RateGuard(clock)
    guard2.update("fetch", {"retry-after": "30"}, 429)
    assert guard2.wait_needed("fetch") == 30


def test_guard_checks_room_for_several_requests():
    clock = Clock()
    guard = RateGuard(clock)
    guard.update("fetch", {"x-rate-limit-ip": "12:4:10", "x-rate-limit-ip-state": "0:4:0"}, 200)
    for _ in range(10):
        guard.record_sent("fetch")
    assert guard.wait_needed("fetch", 1) == 0  # 11th of 12 is fine
    assert guard.wait_needed("fetch", 2) > 0  # 12th would use the last one


def test_summary_uses_main_currency_and_drops_bait():
    items = [listing(0.01)] + [listing(a) for a in (2, 2, 3, 3, 3, 4, 5, 6, 8)] + [listing(1, "divine")]
    out = summarize_listings(items, total=391)
    assert out["price"] == {"currency": "exalted", "min": 0.01, "median": 3, "max": 8, "listings": 10}
    assert out["other_currencies"] == [{"currency": "divine", "listings": 1, "min": 1}]
    assert out["cheapest"][0] == {"price": "0.01 exalted", "item": "Rage Gyre Iron Ring", "listed": "2026-12-17T10:00:00Z"}
    assert len(out["cheapest"]) == 5
    assert out["summary"].startswith("Cheapest: 0.01 exalted. Typical: 3 exalted")
    assert "391 listings match" in out["summary"]
    assert out["summary"].endswith("Also listed: 1 in divine (from 1).")


def test_summary_says_10000_plus_at_the_api_cap():
    out = summarize_listings([listing(1)], total=10000)
    assert "10,000+ listings match" in out["summary"]


def _client(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(200, headers=SEARCH_HEADERS,
                                  json={"id": "Q1", "total": 391, "result": [f"id{i}" for i in range(25)]})
        n = len(request.url.path.rsplit("/", 1)[1].split(","))
        return httpx.Response(200, headers=FETCH_HEADERS, json={"result": [listing(1 + i % 3) for i in range(n)]})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_price_check_reads_two_batches_and_caches(tmp_path):
    calls: list[httpx.Request] = []
    spec = {"category": "ring", "rarity": "rare", "stats": ["+60 to maximum Life"]}
    state = tmp_path / "state.json"

    async def run():
        async with _client(calls) as client:
            # two guards on the same state file = two poe2_tool.py processes, one after the other
            first = await price_check(spec, client=client, guard=RateGuard(state_path=state), data=DATA)
            second = await price_check(spec, client=client, guard=RateGuard(state_path=state), data=DATA)
        return first, second

    first, second = asyncio.run(run())
    assert [c.method for c in calls] == ["POST", "GET", "GET"]  # 1 search + 2 fetches of 10, then cache
    assert "/api/trade2/search/poe2/" in str(calls[0].url)
    assert "query=Q1" in str(calls[1].url)
    assert first["price"]["listings"] == 20
    assert first["total"] == 391
    assert first["url"].startswith("https://www.pathofexile.com/trade2/search/poe2/")
    assert first["cached"] is False and second["cached"] is True


def test_price_check_sends_nothing_near_the_limit():
    clock = Clock()
    guard = RateGuard(clock)
    for _ in range(4):
        guard.record_sent("search")
    calls: list[httpx.Request] = []

    async def run():
        async with _client(calls) as client:
            return await price_check({"category": "ring"}, client=client, guard=guard, data=DATA)

    out = asyncio.run(run())
    assert calls == []
    assert out["error"] == "rate_limited"
    assert out["retry_after_seconds"] == 10
    assert "Try again in 10 seconds" in out["message"]
    assert out["url"].startswith("https://www.pathofexile.com/trade2/")


def test_price_check_on_429_returns_retry_message():

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"retry-after": "120"}, text="Rate limit exceeded")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await price_check({"category": "ring"}, client=client, guard=RateGuard(), data=DATA)

    out = asyncio.run(run())
    assert out["error"] == "rate_limited"
    assert out["retry_after_seconds"] == 120
    assert "2 minutes" in out["message"]


# --- state shared between processes ------------------------------------------------------
# The web app's agent runs `poe2_tool.py trade-price` as a new process for every check, so
# everything the guard knows has to survive in the state file.


def test_a_new_process_sees_the_searches_of_the_previous_ones(tmp_path):
    state = tmp_path / "state.json"
    script = (
        "import sys; sys.path.insert(0, sys.argv[2]);"
        "from pathlib import Path; from app.tools.trade_price import RateGuard;"
        "g = RateGuard(state_path=Path(sys.argv[1])); g.load();"
        "g.record_sent('search'); g.save()"
    )
    backend = str(Path(__file__).resolve().parents[1])
    for _ in range(4):  # four separate processes, one search each
        subprocess.run([sys.executable, "-c", script, str(state), backend], check=True)
    guard = RateGuard(state_path=state)
    guard.load()
    assert len(guard.sent["search"]) == 4
    wait = guard.wait_needed("search")
    assert 0 < wait <= 10  # 4 of 5 used: the 5th would be the last one, so refuse until the oldest expires


def test_state_survives_between_guards(tmp_path):
    clock = Clock()
    state = tmp_path / "state.json"
    first = RateGuard(clock, state_path=state)
    first.update("search", {"x-rate-limit-ip": "7:10:60", "x-rate-limit-ip-state": "5:10:0"}, 200)
    first.update("fetch", {"retry-after": "30"}, 429)
    first.cache["k"] = (clock.t, {"summary": "x"})
    first.save()

    second = RateGuard(clock, state_path=state)
    second.load()
    assert second.rules["search"] == [(7, 10, 60)]  # live limits learned by the earlier process
    assert second.server_state["search"] == (clock.t, [(5, 10, 0)])
    assert second.wait_needed("search", 1) == 0  # 5 + 1 <= 7 - 1
    assert second.wait_needed("search", 2) == 10
    assert second.wait_needed("fetch") == 30  # the 429 block is still honoured
    assert second.cache["k"] == (clock.t, {"summary": "x"})


def test_load_merges_instead_of_overwriting(tmp_path):
    clock = Clock()
    state = tmp_path / "state.json"
    other = RateGuard(clock, state_path=state)
    other.record_sent("search")
    other.save()
    clock.t += 1
    mine = RateGuard(clock, state_path=state)
    mine.record_sent("search")
    mine.load()
    assert list(mine.sent["search"]) == [1000.0, 1001.0]
    # an older server reading in the file does not replace a newer one already held
    mine.server_state["search"] = (clock.t, [(3, 10, 0)])
    other.server_state["search"] = (clock.t - 1, [(1, 10, 0)])
    other.save()
    mine.load()
    assert mine.server_state["search"] == (clock.t, [(3, 10, 0)])
    # a block saved elsewhere is not shortened by a shorter one held here
    other.blocked_until["fetch"] = clock.t + 50
    other.save()
    mine.blocked_until["fetch"] = clock.t + 5
    mine.load()
    assert mine.wait_needed("fetch") == 50


def test_save_drops_what_has_expired(tmp_path):
    clock = Clock()
    state = tmp_path / "state.json"
    guard = RateGuard(clock, state_path=state)
    guard.record_sent("search")
    guard.update("fetch", {"retry-after": "5"}, 429)
    guard.cache["old"] = (clock.t, {"summary": "old"})
    clock.t += 21600  # past the longest search window, the block and the cache TTL
    guard.cache["new"] = (clock.t, {"summary": "new"})
    guard.record_sent("search")
    guard.save()
    raw = json.loads(state.read_text(encoding="utf-8"))
    assert raw["sent"]["search"] == [clock.t]
    assert raw["blocked_until"] == {}
    assert list(raw["cache"]) == ["new"]


def test_a_broken_state_file_is_ignored(tmp_path):
    state = tmp_path / "state.json"
    state.write_text("{not json", encoding="utf-8")
    guard = RateGuard(state_path=state)
    guard.load()
    assert guard.wait_needed("search") == 0


def test_a_check_waits_for_another_process_and_gives_up_when_it_takes_too_long(tmp_path, monkeypatch):
    state = tmp_path / "state.json"
    lock = state.with_suffix(".lock")
    lock.write_text("", encoding="utf-8")  # another process is mid-check
    monkeypatch.setattr(trade_price, "LOCK_TIMEOUT_SECONDS", 0.2)
    calls: list[httpx.Request] = []

    async def run():
        async with _client(calls) as client:
            return await price_check({"category": "ring"}, client=client, guard=RateGuard(state_path=state), data=DATA)

    out = asyncio.run(run())
    assert out["error"] == "busy"
    assert "Try again in a few seconds" in out["message"]
    assert calls == []
    assert lock.exists()  # someone else's lock is not removed


def test_a_stale_lock_from_a_crashed_process_is_cleared(tmp_path):
    state = tmp_path / "state.json"
    lock = state.with_suffix(".lock")
    lock.write_text("", encoding="utf-8")
    old = time.time() - trade_price.STALE_LOCK_SECONDS - 5
    os.utime(lock, (old, old))
    calls: list[httpx.Request] = []

    async def run():
        async with _client(calls) as client:
            return await price_check({"category": "ring"}, client=client, guard=RateGuard(state_path=state), data=DATA)

    out = asyncio.run(run())
    assert "error" not in out
    assert len(calls) == 3
    assert not lock.exists()  # released after the check
    assert len(json.loads(state.read_text(encoding="utf-8"))["sent"]["search"]) == 1


def test_the_default_guard_persists_to_the_data_folder():
    assert trade_price.GUARD.state_path == trade_price.STATE_PATH
    assert trade_price.STATE_PATH.parent.name == "data"
    assert trade_price.GUARD.clock is time.time  # wall clock: comparable across processes


def test_save_prunes_old_requests_even_without_a_new_one(tmp_path):
    clock = Clock()
    state = tmp_path / "state.json"
    guard = RateGuard(clock, state_path=state)
    guard.record_sent("search")
    clock.t += 21600  # nothing sent since: only save() can drop the old timestamp
    guard.save()
    assert json.loads(state.read_text(encoding="utf-8"))["sent"]["search"] == []


def test_a_cached_price_older_than_five_minutes_is_checked_again(tmp_path):
    clock = Clock()
    state = tmp_path / "state.json"
    calls: list[httpx.Request] = []

    async def run():
        async with _client(calls) as client:
            await price_check({"category": "ring"}, client=client, guard=RateGuard(clock, state_path=state), data=DATA)
            clock.t += trade_price.CACHE_TTL_SECONDS - 1
            fresh = await price_check({"category": "ring"}, client=client, guard=RateGuard(clock, state_path=state), data=DATA)
            clock.t += 2
            stale = await price_check({"category": "ring"}, client=client, guard=RateGuard(clock, state_path=state), data=DATA)
        return fresh, stale

    fresh, stale = asyncio.run(run())
    assert fresh["cached"] is True
    assert stale["cached"] is False
    assert [c.method for c in calls] == ["POST", "GET", "GET"] * 2


def test_price_check_refuses_when_search_fits_but_both_fetches_do_not():
    clock = Clock()
    guard = RateGuard(clock)
    for _ in range(10):  # fetch allows 12 per 4 s: with headroom only one more fits, the check needs two
        guard.record_sent("fetch")
    assert guard.wait_needed("search") == 0
    calls: list[httpx.Request] = []

    async def run():
        async with _client(calls) as client:
            return await price_check({"category": "ring"}, client=client, guard=guard, data=DATA)

    out = asyncio.run(run())
    assert out["error"] == "rate_limited"
    assert calls == []  # not even the search: it would be wasted without its fetches


def test_price_check_refuses_when_a_filter_could_not_be_matched():
    calls = []

    async def run():
        async with _client(calls) as client:
            return await price_check(
                {"category": "ring", "stats": ["+60 zu maximalem Leben"]},
                client=client, guard=RateGuard(), data=DATA,
            )

    out = asyncio.run(run())
    assert calls == []  # nothing was sent, so no rate-limit budget is spent on a wrong search
    assert out["error"] == "unresolved_filters"
    assert out["unresolved"] == ["stat: +60 zu maximalem Leben"]
    assert "English" in out["message"] and out["url"]
