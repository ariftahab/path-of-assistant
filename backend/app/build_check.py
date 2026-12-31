"""One look at a whole build: gear, supports, runes, Spirit and passives measured side by side.

Each part is the ordinary tool in a process of its own (its own PoB2 engine), so all of them together take
as long as the slowest one.
"""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "poe2_tool.py"
PART_TIMEOUT_S = 75


def _run(args: list[str]) -> dict[str, Any]:
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        done = subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPT), *args], cwd=SCRIPT.parent.parent, capture_output=True,
            stdin=subprocess.DEVNULL, timeout=PART_TIMEOUT_S, encoding="utf-8", errors="replace", **flags,
        )
        out = json.loads(done.stdout)
        return out if isinstance(out, dict) else {"error": "no_result"}
    except subprocess.TimeoutExpired:
        return {"error": "too_slow"}
    except (OSError, ValueError):
        return {"error": "no_result"}


def _pick(row: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: row[k] for k in keys if row.get(k) not in (None, "", [], {})}


def _failed(out: dict[str, Any]) -> dict[str, Any] | None:
    return None if out.get("ok") else {"not_measured": out.get("message") or out.get("error") or "no result"}


def _supports(out: dict[str, Any]) -> Any:
    rows = []
    for skill in out.get("skills") or []:
        row = _pick(skill, ("skill", "now", "swaps"))
        row.setdefault("swaps", "none better: keep the current supports")
        if free := skill.get("if_a_support_socket_is_free"):
            row["only_for_an_empty_socket"] = [_pick(s, ("name", "tier", "dps_percent")) for s in free[:3]]
        rows.append(row)
    return rows


def _runes(out: dict[str, Any]) -> Any:
    keys = ("take_out", "put_in", "effect", "dps_percent", "ehp_percent", "changes", "cheaper_tiers", "conditional")
    rows = []
    for slot in out.get("slots") or []:
        row = _pick(slot, ("slot", "item", "runes", "best_damage_set"))
        for side in ("for_damage", "for_survival"):
            if slot.get(side):
                row[side] = [_pick(r, keys) for r in slot[side][:2]]
        if "for_damage" in row or "for_survival" in row:
            rows.append(row)
    return rows


def _spirit(out: dict[str, Any]) -> Any:
    return {
        **_pick(out, ("free_spirit", "how_the_conditions_work", "note")),
        "raise_damage": (out.get("raise_damage") or [])[:4], "raise_defences": (out.get("raise_defences") or [])[:3],
    }


def _amulet(out: dict[str, Any]) -> Any:
    keys = ("name", "stats", "emotions", "dps_percent", "ehp_percent", "changes", "conditional")
    row = _pick(out, ("amulet_note",))
    row["instilled_now"] = (out.get("now") or {}).get("instilled") or "nothing"
    for side in ("for_damage", "for_damage_with_common_emotions", "for_survival"):
        if out.get(side):
            row[side] = [_pick(r, keys) for r in out[side][:2]]
    return row


def _gear(out: dict[str, Any]) -> Any:
    return _pick(out, ("slots", "note"))


def _passives(out: dict[str, Any]) -> Any:
    row = _pick(out, ("points", "dps_pct", "ehp_pct", "no_effect"))
    row["take_in_this_order"] = [{"name": n.get("name"), "stats": n.get("stats") or n.get("not_calculated")} for n in out.get("add") or []]
    row["gets_worse"] = [f"{c['label']}: {c['before']} -> {c['after']}" for c in out.get("changes") or [] if c.get("better") is False]
    return row


def build_check(build_id: str, session: str | None = None, api: str | None = None, points: int = 5) -> dict[str, Any]:
    respec = ["passive-respec", "--mode", "next", "--points", str(points)]
    # The app marks the result of a session on its passive tree: only the first of the two goes that way
    shown = ["--session", session, *(["--api", api] if api else [])] if session else ["--build", build_id]
    parts: dict[str, tuple[list[str], Any]] = {
        "supports": (["support-gems", "--id", build_id], _supports),
        "gear": (["slot-mods", "--id", build_id], _gear),
        "runes": (["runes", "--id", build_id], _runes),
        "amulet_notable": (["instil", "--id", build_id], _amulet),
        "spirit": (["spirit-skills", "--id", build_id], _spirit),
        "next_passives_without_loss": ([*respec, *shown, "--goal", "no_loss"], _passives),
        "next_passives_for_survival": ([*respec, "--build", build_id, "--goal", "ehp"], _passives),
    }
    with ThreadPoolExecutor(len(parts)) as pool:
        results = list(pool.map(_run, [args for args, _short in parts.values()]))
    out: dict[str, Any] = {"ok": any(r.get("ok") for r in results), "source": "Path of Building 2"}
    for (name, (_args, short)), result in zip(parts.items(), results):
        out[name] = _failed(result) or short(result)
    out["note"] = (
        "Measured one by one, not together. These are candidates, not the answer: choose the three to five that fix what this build "
        "is weak at in play and whose condition it meets, and leave the rest out."
    )
    return out
