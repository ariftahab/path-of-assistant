"""What a pasted item is worth once it is finished: full quality and a rune in every socket.

A freshly crafted item has neither, the worn one usually has both, so the plain comparison is unfair to it. The chat
used to guess the difference; here PoB2 measures it.
"""

from __future__ import annotations

import re
from itertools import combinations_with_replacement
from typing import Any

from app.item_compare import barrage_matters
from app.support_advice import _is_conditional, _percent, _wearable

EMPTY = "None"
MIN_PERCENT = 0.5  # smaller differences are not worth a rune
SHORTLIST = 4  # best runes that are combined when several sockets are free
BUDGET_S = 15.0
# Runes every player has, against the Greater and Perfect ones and the soul cores
_COMMON_RE = re.compile(r"^(?!Greater |Perfect )(?:Lesser )?\w+ Rune$")


def finish_item(build_xml: str, engine: Any, item_text: str, slot: str) -> dict[str, Any] | None:
    """PoB2's results for the item in PoB2 slot ``slot`` with what it lacks added. None when it lacks nothing or cannot be changed."""
    info = engine.finish_info(build_xml, item_text, slot)
    if not info or info.get("locked"):
        return None
    quality, full = int(info.get("quality") or 0), int(info.get("max_quality") or 0)
    runes = list(info.get("runes") or [])
    runes += [EMPTY] * (int(info.get("sockets") or 0) - len(runes))
    free = [i for i, rune in enumerate(runes) if rune == EMPTY]
    if quality >= full and not free:
        return None
    full = max(quality, full)
    base, stat = info["base"], info["dps_stat"]

    def filled(new: tuple[str, ...]) -> dict[str, Any]:
        out = list(runes)
        for at, name in zip(free, new):
            out[at] = name
        return {"quality": full, "runes": out}

    def measure(sets: list[tuple[str, ...]], barrage: bool = False) -> dict[tuple[str, ...], dict[str, Any]]:
        answers = engine.try_finished(build_xml, item_text, slot, [filled(s) for s in sets], BUDGET_S, barrage) if sets else None
        return {s: a for s, a in zip(sets, answers or []) if a}

    # Limited runes are left out: the character may already wear theirs
    options = [
        o for o in info.get("options") or []
        if not o.get("bound") and not o.get("limit") and (o.get("level") or 0) <= info["level"] and not _is_conditional({"effects": o["lines"]})
    ] if free else []
    looks = measure([(), *((o["name"],) for o in options)])
    if () not in looks:
        return None
    plain = looks.pop(())
    chosen: dict[str, tuple[str, ...]] = {"": ()} if quality < full else {}
    for goal, key in (("damage", stat), ("survival", "TotalEHP")):
        ranked = sorted((s for s in looks if _wearable(looks[s], plain)), key=lambda s: -looks[s].get(key, 0))
        for kind in ("common", "best"):
            names = [s[0] for s in ranked if (kind == "best" or _COMMON_RE.match(s[0])) and _percent(looks[s].get(key, 0), plain.get(key, 0)) >= MIN_PERCENT]
            if not names:
                continue
            sets = {(names[0],): looks[(names[0],)]}
            if len(free) > 1:
                sets = {s: a for s, a in measure(list(combinations_with_replacement(names[:SHORTLIST], len(free)))).items() if _wearable(a, plain)}
            if sets:
                top = max(sets, key=lambda s: sets[s].get(key, 0))
                if top not in chosen.values():
                    chosen[f"{kind} runes for {goal}"] = top
    final = measure(list(chosen.values()), barrage=True)
    without = info.get("without_barrage")
    rows = []
    for label, runes_put in chosen.items():
        stats = final.get(runes_put)
        if not stats:
            continue
        dps = stats.get(stat, 0)
        row: dict[str, Any] = {
            "with": " + ".join(x for x in (f"{full}% quality" if quality < full else "", label) if x),
            "dps_after": round(dps, 1), "dps_pct": _percent(dps, base.get(stat, 0)),
            "ehp_after": round(stats.get("TotalEHP", 0), 1), "ehp_pct": _percent(stats.get("TotalEHP", 0), base.get("TotalEHP", 0)),
        }
        if any(name != EMPTY for name in filled(runes_put)["runes"]):
            row["runes"] = filled(runes_put)["runes"]
        off = stats.get("without_barrage")
        if barrage_matters(dps, off) or barrage_matters(base.get(stat), without):
            row["dps_after_without_barrage"] = round(float(off or 0), 1)
        rows.append(row)
    if not rows:
        return None
    missing: dict[str, Any] = {"quality": f"{quality} of {full}"} if quality < full else {}
    # Apart: "2 free sockets" was told to a player whose staff had none
    now = int(info.get("sockets_now") or 0)
    if empty := sum(1 for i in free if i < now):
        missing["empty_sockets"] = empty
    if to_add := len(free) - empty:
        missing["sockets_it_does_not_have_yet"] = to_add
    return {"missing": missing, "results": rows}
