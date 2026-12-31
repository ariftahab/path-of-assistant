"""Which notable passive to instil into the amulet, measured in PoB2.

Three liquid emotions put one notable of the passive tree on an amulet. It costs no passive point and
replaces the one that is there. Every notable with a recipe is tried on a copy of the build.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from app.rune_advice import _effect, _failed, _now
from app.support_advice import _is_conditional, _percent, _wearable

MIN_PERCENT = 0.5
SHOWN = 6
# What a notable waits for besides the conditions support gems have
_WAITS_RE = re.compile(r"\byou Mark\b|\b(?:while|if|when|recently|during|after|every|per)\b", re.IGNORECASE)
TRY_BUDGET_S = 50.0
# PoB2 writes the short name in a recipe (Data/LiquidEmotions.lua has the item names)
EMOTIONS = {
    "Ire": "Diluted Liquid Ire", "Guilt": "Diluted Liquid Guilt", "Greed": "Diluted Liquid Greed",
    "Paranoia": "Liquid Paranoia", "Envy": "Liquid Envy", "Disgust": "Liquid Disgust", "Despair": "Liquid Despair",
    "Fear": "Concentrated Liquid Fear", "Suffering": "Concentrated Liquid Suffering", "Isolation": "Concentrated Liquid Isolation",
    "Melancholy": "Potent Liquid Melancholy", "Ferocity": "Potent Liquid Ferocity", "Contempt": "Potent Liquid Contempt",
}
_COMMON = {name for name, item in EMOTIONS.items() if not item.startswith(("Concentrated", "Potent"))}
_NOTE = (
    "Whole-character results from PoB2 with the build's main skill and Config, compared with the amulet as it is now. A new notable "
    "replaces the instilled one. `emotions` go into the instilling window in this order. Emotions named Concentrated or Potent only "
    "drop in high level areas and cost more."
)


def _emotion(text: str) -> str | None:
    last = re.sub(r"[^a-z ]", "", text.lower()).split()
    return last[-1].capitalize() if last and last[-1].capitalize() in EMOTIONS else None


def instil_advice(build_xml: str, engine: Any, have: list[str] | None = None, names: list[str] | None = None) -> dict[str, Any]:
    owned: Counter[str] | None = None
    if have:
        found = [_emotion(text) for text in have]
        if None in found:
            return {"ok": False, "error": "unknown_emotion", "message": f"Not an emotion: {have[found.index(None)]}", "emotions": list(EMOTIONS.values())}
        owned = Counter(str(e) for e in found)
    answer = engine.try_instils(build_xml, TRY_BUDGET_S)
    if not answer:
        return _failed()
    base, bare, amulet = answer["base"], answer["bare"], answer["amulet"]

    rows = []
    for node in answer["nodes"]:
        row: dict[str, Any] = {
            "name": node["name"], "stats": node["lines"], "emotions": [EMOTIONS.get(e, e) for e in node["recipe"]],
        }
        if node.get("not_calculated"):
            row["not_calculated"] = node["not_calculated"]
        if stats := node.get("stats"):
            row.update(_effect(stats, base))
            row["_ok"] = _wearable(stats, base)
        if _is_conditional({"effects": node["lines"]}) or _WAITS_RE.search(" ".join(node["lines"])):
            row["conditional"] = True
        row["_recipe"] = Counter(node["recipe"])
        rows.append(row)

    def shown(row: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in row.items() if not k.startswith("_")}

    def best(key: str, usable: Any = lambda _row: True) -> list[dict[str, Any]]:
        good = [
            r for r in rows
            if r.get("_ok") and r[key] >= MIN_PERCENT and usable(r) and (owned is None or not r["_recipe"] - owned)
        ]
        good.sort(key=lambda r: (bool(r.get("conditional")), -r[key]))
        return [shown(r) for r in good[:SHOWN]]

    out: dict[str, Any] = {
        "ok": True, "source": "Path of Building 2",
        "now": {
            "amulet": amulet.get("item"), "instilled": amulet["instilled"], **_now(base),
            "dps_percent_of_it": _percent(base.get("DPS") or base.get("MinionDPS") or 0, bare.get("DPS") or bare.get("MinionDPS") or 0),
            "ehp_percent_of_it": _percent(base.get("TotalEHP", 0), bare.get("TotalEHP", 0)),
        },
        "for_damage": best("dps_percent"),
        "for_survival": best("ehp_percent"),
    }
    if owned is None:
        out["for_damage_with_common_emotions"] = best("dps_percent", lambda r: set(r["_recipe"]) <= _COMMON)[:3]
        out["for_survival_with_common_emotions"] = best("ehp_percent", lambda r: set(r["_recipe"]) <= _COMMON)[:3]
    if names:
        known = {r["name"].lower(): r for r in rows}
        out["asked"] = [shown(known[n.strip().lower()]) for n in names if n.strip().lower() in known]
        out["not_found"] = [n for n in names if n.strip().lower() not in known]
    if not amulet.get("item"):
        out["amulet_note"] = "The build wears no amulet: the numbers are for a notable on its own."
    elif amulet.get("locked"):
        out["amulet_note"] = "This amulet is Corrupted, Sanctified or Mirrored and cannot be instilled: this is for the next amulet."
    if answer.get("out_of_time"):
        out["incomplete"] = "Not every notable could be measured in time."
    out["note"] = _NOTE
    return out
