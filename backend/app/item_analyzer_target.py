"""Parse uploaded analyzer build targets: Mobalytics .zip or a builder .build JSON file.

Both exports share a JSON schema: name, link, ascendancy, inventory_slots, skills, passives.
Mobalytics zips hold one .build per progression stage; builder exports are a single .build
file with rich markup and notes in ``additional_text`` / ``description``.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

MAX_UPLOAD_BYTES = 5_000_000
MAX_ZIP_MEMBERS = 40
MAX_MEMBER_BYTES = 2_000_000

SLOT_LABELS = {
    "Weapon 1": "Set 1 · Main hand",
    "Weapon 2": "Set 2 · Main hand",
    "Offhand 1": "Set 1 · Off hand",
    "Offhand 2": "Set 2 · Off hand",
    "Helmet": "Helmet",
    "Body Armour": "Body Armour",
    "Gloves": "Gloves",
    "Boots": "Boots",
    "Belt": "Belt",
    "Amulet": "Amulet",
    "Ring 1": "Ring 1",
    "Ring 2": "Ring 2",
    "Ring 3": "Ring 3",
    "Flask 1": "Flask 1",
    "Flask 2": "Flask 2",
    "Charm 1": "Charm 1",
    "Charm 2": "Charm 2",
    "Charm 3": "Charm 3",
    "Jewel": "Jewel",
}

_INVENTORY_SLOT_MAP = {
    "weapon1": "Weapon 1",
    "weapon2": "Weapon 2",
    "offhand1": "Offhand 1",
    "offhand2": "Offhand 2",
    "helm1": "Helmet",
    "helmet1": "Helmet",
    "helm": "Helmet",
    "bodyarmour1": "Body Armour",
    "bodyarmor1": "Body Armour",
    "bodyarmour": "Body Armour",
    "gloves1": "Gloves",
    "gloves": "Gloves",
    "boots1": "Boots",
    "boots": "Boots",
    "belt1": "Belt",
    "belt": "Belt",
    "amulet1": "Amulet",
    "amulet": "Amulet",
    "ring1": "Ring 1",
    "ring2": "Ring 2",
    "ring3": "Ring 3",
    "flask1": "Flask 1",
    "flask2": "Flask 2",
    "charm1": "Charm 1",
    "charm2": "Charm 2",
    "charm3": "Charm 3",
    "jewel1": "Jewel",
}

ASCENDANCY_NAMES = {
    "Druid2": "Shaman",
    "Witch3": "Lich",
    "Witch1": "Infernalist",
    "Witch2": "Blood Mage",
    "Ranger1": "Deadeye",
    "Ranger2": "Pathfinder",
    "Monk1": "Invoker",
    "Monk2": "Acolyte of Chayula",
    "Warrior1": "Titan",
    "Warrior2": "Warbringer",
    "Mercenary1": "Witchhunter",
    "Mercenary2": "Gemling Legionnaire",
    "Sorceress1": "Stormweaver",
    "Sorceress2": "Chronomancer",
    "Huntress1": "Amazon",
    "Huntress2": "Ritualist",
}


def _clean_markup(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\u00a0", " ").replace("\ufffd", "'")
    text = re.sub(r"<[a-zA-Z]+>\{?", "", text)
    text = text.replace("{", "").replace("}", "")
    return text.strip()


def _clean_inline(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\n", " ")).strip()


def _split_notes(text: str) -> list[str]:
    cleaned = _clean_markup(text)
    cleaned = re.sub(r"^\s*Other gear:\s*", "", cleaned, flags=re.I)
    chunks: list[str] = []
    for part in re.split(r"\n?\s*_{3,}\s*\n?", cleaned):
        for para in re.split(r"\n\s*\n", part):
            joined = _clean_inline(para)
            if joined:
                chunks.append(joined)
    return chunks


def _split_sections(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n?\s*_{3,}\s*\n?", text) if p.strip()]


def _extract_numbered(text: str) -> tuple[list[dict[str, Any]], str]:
    """Pull a '1. ... 2. ...' list out of text. Returns (priorities, leftover_text)."""
    priorities: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    leftover: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            # A blank line ends the numbered priority list; what follows are notes.
            if current:
                priorities.append(current)
                current = None
            continue
        m = re.match(r"^(\d+)\.\s*(.+)$", line)
        if m:
            if current:
                priorities.append(current)
            text_item = m.group(2).strip()
            current = {
                "rank": int(m.group(1)),
                "text": text_item,
                "optional": bool(re.search(r"\boptional\b", text_item, re.I)),
            }
        elif current is not None:
            # A wrapped priority line ("2. Adds # to # Physical" / "Damage to Attacks")
            if line.startswith(("-", "*", "Note:", "Tip", "If ", "When ", "It ", "The ", "Socket ", "Fill ")):
                priorities.append(current)
                current = None
                leftover.append(line)
            else:
                current["text"] = _clean_inline(current["text"] + " " + line)
                current["optional"] = bool(re.search(r"\boptional\b", current["text"], re.I))
        else:
            leftover.append(line)
    if current:
        priorities.append(current)
    return priorities, "\n".join(leftover)


def _looks_like_mod_line(line: str) -> bool:
    return bool(re.match(r"^[+\-]?\d+(?:\.\d+)?%?\s", line) or re.match(r"^(Adds|Gain|Has|Regenerate|Allocates|Corrupted|Leech|Deflect|Lose)\b", line, re.I))


def _parse_slot_text(
    additional_text: str,
    *,
    unique_name: str | None = None,
    level_interval: list[int] | None = None,
) -> dict[str, Any]:
    raw = _clean_markup(additional_text or "")
    base_hint = ""
    priorities: list[dict[str, Any]] = []
    notes: list[str] = []

    stat_match = re.search(r"STAT\s+PRIORITY\b:?", raw, re.I)
    if stat_match:
        pre = raw[: stat_match.start()]
        post = raw[stat_match.end() :]
        pre_lines = [ln.strip() for ln in pre.splitlines() if ln.strip()]
        if pre_lines:
            base_hint = _clean_inline(pre_lines[0]).strip(" ,")
        sections = _split_sections(post)
        if sections:
            priorities, leftover = _extract_numbered(sections[0])
            if leftover:
                notes.extend(_split_notes(leftover))
            for extra in sections[1:]:
                notes.extend(_split_notes(extra))
        if not priorities:
            priorities, leftover = _extract_numbered(post)
            if leftover:
                notes.extend(_split_notes(leftover))
    else:
        sections = _split_sections(raw)
        main = sections[0] if sections else raw
        extra_sections = sections[1:]
        numbered, leftover = _extract_numbered(main)
        if numbered:
            priorities = numbered
            # First line before the list is the base hint (e.g. "Withered Wand")
            lines = [ln.strip() for ln in main.splitlines() if ln.strip()]
            if lines and not re.match(r"^\d+\.", lines[0]):
                base_hint = _clean_inline(lines[0]).strip(" ,")
            leftover_lines = [
                ln for ln in leftover.splitlines()
                if ln.strip() and _clean_inline(ln).strip(" ,") != base_hint
            ]
            if leftover_lines:
                notes.extend(_split_notes("\n".join(leftover_lines)))
        elif unique_name:
            # Unique target with only a prose note in additional_text
            base_hint = ""
            notes = [_clean_inline(s) for s in sections if _clean_inline(s)]
        elif raw:
            lines = [ln.strip() for ln in main.splitlines() if ln.strip()]
            if lines:
                base_hint = _clean_inline(lines[0]).strip(" ,")
                tail = lines[1:]
                if tail and all(_looks_like_mod_line(ln) for ln in tail):
                    priorities = [
                        {
                            "rank": i + 1,
                            "text": _clean_inline(ln),
                            "optional": bool(re.search(r"\boptional\b", ln, re.I)),
                        }
                        for i, ln in enumerate(tail)
                    ]
                elif tail:
                    notes.extend(_split_notes("\n".join(tail)))
        for extra in extra_sections:
            chunk = _clean_inline(extra)
            if chunk and not (unique_name and chunk in notes):
                notes.append(chunk)

    if unique_name and not base_hint and not priorities:
        pass
    if unique_name and base_hint and len(base_hint) > 120:
        notes.insert(0, base_hint)
        base_hint = ""
    notes = [n for n in notes if not re.fullmatch(r"Note:?", n.strip(), re.I)]

    return {
        "base_hint": base_hint,
        "unique_name": unique_name or None,
        "priorities": priorities,
        "notes": notes,
        "level_interval": level_interval,
    }


def _normalize_slot_key(inventory_id: str) -> str:
    norm = re.sub(r"[^a-z0-9]", "", (inventory_id or "").lower())
    return _INVENTORY_SLOT_MAP.get(norm, inventory_id or "Other")


def _unique_slot_key(base_key: str, used: set[str]) -> str:
    if base_key not in used:
        return base_key
    if base_key == "Flask 1" and "Flask 2" not in used:
        return "Flask 2"
    if base_key == "Flask 2" and "Flask 1" not in used:
        return "Flask 1"
    for n in range(2, 9):
        candidate = f"{base_key} ({n})"
        if candidate not in used:
            return candidate
    return base_key


def _parse_skills(raw_skills: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def id_name(sid: Any) -> str:
        val = str(sid or "")
        tail = val.rsplit("/", 1)[-1]
        tail = re.sub(r"^(SkillGem|SupportGem|Gem)", "", tail)
        words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", tail)
        return words.strip() or val

    def normalize_support(entry: Any) -> dict[str, str] | None:
        if isinstance(entry, str):
            return {"id": entry, "name": id_name(entry)}
        if isinstance(entry, dict) and entry.get("id"):
            sid = str(entry["id"])
            return {"id": sid, "name": str(entry.get("name") or id_name(sid))}
        return None

    for s in raw_skills or []:
        if isinstance(s, str):
            sid = s
            supports_raw = []
        elif isinstance(s, dict):
            sid = str(s.get("id") or s.get("skill_id") or "")
            supports_raw = s.get("support_skills") or s.get("supports") or []
        else:
            continue
        if not sid:
            continue
        supports = [x for x in (normalize_support(y) for y in supports_raw) if x]
        out.append({"id": sid, "name": id_name(sid), "supports": supports})
    return out


def _stage_order_key(name: str, filename: str) -> tuple[int, str]:
    text = f"{name} {filename}".lower()
    if re.search(r"\bact\s*1\b|act1\b", text):
        group = 1
    elif re.search(r"\bact\s*2\b|act2\b", text):
        group = 2
    elif re.search(r"\bact\s*3\b|act3\b", text):
        group = 3
    elif re.search(r"\bact\s*4\b|act4\b", text):
        group = 4
    elif "early endgame" in text or "early-endgame" in text:
        group = 5
    elif "endgame" in text or "low life" in text or "maps" in text:
        group = 6
    else:
        group = 7
    return group, filename.lower()


_WEAPON_SLOT_ROLES = {
    "Weapon 1": (1, "main"),
    "Weapon 2": (2, "main"),
    "Offhand 1": (1, "off"),
    "Offhand 2": (2, "off"),
}
_DESCRIPTION_WEAPON_RE = re.compile(
    r"Weapon\s+Set\s+(?P<set>I{1,2}|1|2)\s+Weapon\s+(?P<weapon>1|2)\s*:\s*", re.I
)


def weapon_slot_role(key: str, slot: dict[str, Any] | None = None) -> tuple[int, str] | None:
    """(weapon set, main/off hand) for a target weapon slot; None for other slots."""
    if slot and slot.get("weapon_set") and slot.get("weapon_hand"):
        try:
            return int(slot["weapon_set"]), str(slot["weapon_hand"])
        except (TypeError, ValueError):
            pass
    return _WEAPON_SLOT_ROLES.get(key)


def _slot_key_for_weapon_role(weapon_set: int, hand: str) -> str:
    for key, role in _WEAPON_SLOT_ROLES.items():
        if role == (weapon_set, hand):
            return key
    return "Weapon 1"


def _parse_description_weapon_slots(description: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Extract 'Weapon Set 2 Weapon 2: ...' prose blocks as structured target weapon slots."""
    raw = _clean_markup(description)
    if not raw:
        return [], []
    matches = list(_DESCRIPTION_WEAPON_RE.finditer(raw))
    if not matches:
        return [], _split_notes(raw)
    extras: list[dict[str, Any]] = []
    leftovers: list[str] = []
    pre = raw[: matches[0].start()]
    if pre.strip():
        pre = re.sub(r"^\s*Other gear:\s*", "", pre.strip(), flags=re.I).strip()
        leftovers.extend(_split_notes(pre))
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(raw)
        body = raw[match.end():end].strip()
        set_raw = match.group("set").upper()
        weapon_set = 2 if set_raw in ("II", "2") else 1
        weapon_no = int(match.group("weapon"))
        hand = "main" if weapon_no == 1 else "off"
        key = _slot_key_for_weapon_role(weapon_set, hand)
        slot = _parse_description_weapon_block(body, key, weapon_set, hand, match.group(0))
        extras.append(slot)
    return extras, leftovers


def _parse_description_weapon_block(
    body: str, key: str, weapon_set: int, hand: str, heading: str
) -> dict[str, Any]:
    sections = _split_sections(body)
    main = sections[0] if sections else body
    other_sections = sections[1:]
    lines = [ln.strip() for ln in main.splitlines() if ln.strip()]
    notes: list[str] = []
    priorities: list[dict[str, Any]] = []
    base_hint = ""
    if lines:
        first = _clean_inline(lines[0])
        pm = re.search(r"\(([^)]+)\)", first)
        if pm and re.search(r"sceptre|scepter|wand|staff|mace|sword|axe|bow|shield|focus|quiver|talisman", pm.group(1), re.I):
            base_hint = pm.group(1).strip()
        elif len(first) < 70:
            base_hint = first.strip(" .,:")
        notes.append(first)
        stat_m = re.search(r"STAT\s+PRIORITY\b:?", main, re.I)
        if stat_m:
            pre = main[: stat_m.start()]
            post = main[stat_m.end():]
            pre_lines = [ln.strip() for ln in pre.splitlines() if ln.strip()]
            for idx, line in enumerate(pre_lines):
                if idx == 0:
                    continue
                if not _looks_like_mod_line(line):
                    notes.append(_clean_inline(line))
            priorities, leftover = _extract_numbered(post)
            if leftover:
                notes.extend(_split_notes(leftover))
        else:
            rest = "\n".join(lines[1:]) if len(lines) > 1 else ""
            numbered, leftover = _extract_numbered(rest or main)
            if numbered:
                priorities = numbered
                if leftover:
                    notes.extend(_split_notes(leftover))
            else:
                for line in lines[1:]:
                    if not _looks_like_mod_line(line):
                        notes.append(_clean_inline(line))
    for extra in other_sections:
        notes.extend(_split_notes(extra))
    notes = list(dict.fromkeys(n for n in notes if n and not re.fullmatch(r"Note:?", n.strip(), re.I)))
    return {
        "slot": key,
        "slot_label": SLOT_LABELS.get(key, key),
        "source_inventory_id": heading.replace(":", "").strip(),
        "base_hint": base_hint,
        "unique_name": None,
        "priorities": priorities,
        "notes": notes,
        "level_interval": None,
        "weapon_set": weapon_set,
        "weapon_hand": hand,
    }


def _normalize_stage(data: dict[str, Any], filename: str, order: int = 0) -> dict[str, Any]:
    slots: dict[str, dict[str, Any]] = {}
    used: set[str] = set()
    for raw_slot in data.get("inventory_slots") or []:
        if not isinstance(raw_slot, dict):
            continue
        inv_id = str(raw_slot.get("inventory_id") or "").strip()
        base_key = _normalize_slot_key(inv_id)
        key = _unique_slot_key(base_key, used)
        used.add(key)
        parsed = _parse_slot_text(
            str(raw_slot.get("additional_text") or ""),
            unique_name=str(raw_slot.get("unique_name") or "") or None,
            level_interval=raw_slot.get("level_interval"),
        )
        slots[key] = {
            "slot": key,
            "slot_label": SLOT_LABELS.get(key, key),
            "source_inventory_id": inv_id,
            **parsed,
        }

    description = _clean_markup(str(data.get("description") or ""))
    extra_slots, description_notes = _parse_description_weapon_slots(description)
    for extra in extra_slots:
        key = extra["slot"]
        if key in slots:
            existing = slots[key]
            if not existing.get("priorities") and not existing.get("unique_name") and not existing.get("base_hint"):
                slots[key] = extra
            else:
                merged_notes = list(dict.fromkeys([*(existing.get("notes") or []), *(extra.get("notes") or [])]))
                existing["notes"] = merged_notes
            continue
        slots[key] = extra
        used.add(key)

    for key, slot in slots.items():
        role = _WEAPON_SLOT_ROLES.get(key)
        slot.setdefault("weapon_set", role[0] if role else None)
        slot.setdefault("weapon_hand", role[1] if role else None)

    asc = str(data.get("ascendancy") or "").strip()
    return {
        "id": filename,
        "name": str(data.get("name") or Path(filename).stem).strip(),
        "file": filename,
        "order": order,
        "slots": slots,
        "skills": _parse_skills(data.get("skills")),
        "passives_count": len(data.get("passives") or []),
        "description_notes": description_notes,
    }


def parse_target_upload(filename: str, content: bytes) -> dict[str, Any]:
    """Parse an uploaded .zip or .build file into the normalized analyzer target."""
    if not filename or not content:
        raise ValueError("Choose a .zip or .build file to upload.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError(f"The uploaded file is too large (max {MAX_UPLOAD_BYTES // 1_000_000} MB).")

    stages: list[dict[str, Any]] = []
    common: dict[str, Any] = {}
    source = "builder_build"
    bio = io.BytesIO(content)
    if zipfile.is_zipfile(bio):
        source = "mobalytics_zip"
        try:
            with zipfile.ZipFile(bio) as zf:
                infos = [
                    info for info in zf.infolist()
                    if not info.is_dir()
                    and info.file_size <= MAX_MEMBER_BYTES
                    and info.filename.lower().endswith((".build", ".json"))
                ][:MAX_ZIP_MEMBERS]
                if not infos:
                    raise ValueError("This zip has no .build/.json build files inside.")
                for info in infos:
                    try:
                        data = json.loads(zf.read(info).decode("utf-8-sig"))
                    except Exception as exc:
                        raise ValueError(f"{info.filename} is not a valid .build JSON file: {exc}") from exc
                    if not isinstance(data, dict) or not (data.get("inventory_slots") or data.get("skills")):
                        continue
                    stage = _normalize_stage(data, info.filename)
                    stages.append((stage, data))
        except zipfile.BadZipFile as exc:
            raise ValueError("The uploaded zip could not be read.") from exc
    else:
        try:
            data = json.loads(content.decode("utf-8-sig"))
        except Exception as exc:
            raise ValueError("Upload a Mobalytics .zip or a builder .build JSON file.") from exc
        if not isinstance(data, dict) or not (data.get("inventory_slots") or data.get("skills")):
            raise ValueError("This JSON file is not a Path of Building / build-planner .build export.")
        stage = _normalize_stage(data, Path(filename).name or "target.build")
        stages.append((stage, data))

    if not stages:
        raise ValueError("No usable .build file was found in the upload.")

    stages.sort(key=lambda pair: _stage_order_key(pair[0]["name"], pair[0]["file"]))
    ordered_stages = []
    for idx, (stage, data) in enumerate(stages):
        stage["order"] = idx
        ordered_stages.append(stage)
        if not common:
            asc = str(data.get("ascendancy") or "").strip()
            common = {
                "name": stage["name"],
                "author": str(data.get("author") or "").strip(),
                "link": str(data.get("link") or "").strip(),
                "ascendancy": asc,
                "ascendancy_name": ASCENDANCY_NAMES.get(asc, asc),
                "description_notes": stage["description_notes"],
            }

    return {
        "source": source,
        "filename": Path(filename).name,
        "name": Path(filename).stem if source == "mobalytics_zip" else (common.get("name") or Path(filename).stem),
        "author": common.get("author") or "",
        "link": common.get("link") or "",
        "ascendancy": common.get("ascendancy") or "",
        "ascendancy_name": common.get("ascendancy_name") or "",
        "description_notes": common.get("description_notes") or [],
        "stages": ordered_stages,
        "selected_stage_id": None,
    }


def suggest_stage_id(target: dict[str, Any], character_level: int | float | None) -> str | None:
    stages = target.get("stages") or []
    if not stages:
        return None
    if len(stages) == 1:
        return stages[0]["id"]
    try:
        level = int(float(character_level))
    except (TypeError, ValueError):
        return stages[0]["id"]
    if level <= 15:
        want_group = 1
    elif level <= 32:
        want_group = 2
    elif level <= 44:
        want_group = 3
    elif level <= 59:
        want_group = 4
    elif level <= 80:
        want_group = 5
    else:
        want_group = 6
    scored = []
    for idx, stage in enumerate(stages):
        group, _ = _stage_order_key(stage.get("name", ""), stage.get("file", ""))
        if group == 7:
            group = idx + 1
        scored.append((abs(group - want_group), idx, stage["id"]))
    scored.sort()
    return scored[0][2]


def select_stage(target: dict[str, Any], stage_id: str | None = None) -> dict[str, Any]:
    stages = target.get("stages") or []
    if not stages:
        raise ValueError("This target has no stages.")
    chosen = None
    if stage_id:
        chosen = next((s for s in stages if s.get("id") == stage_id), None)
        if chosen is None:
            raise ValueError("The selected target stage was not found in this file.")
    else:
        chosen = stages[0]
    result = dict(target)
    result["selected_stage_id"] = chosen["id"]
    return result


def selected_stage(target: dict[str, Any] | None) -> dict[str, Any] | None:
    if not target:
        return None
    stages = target.get("stages") or []
    if not stages:
        return None
    sid = target.get("selected_stage_id")
    return next((s for s in stages if s.get("id") == sid), None) or stages[0]
