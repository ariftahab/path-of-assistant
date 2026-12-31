"""Refresh every translation file in data/ from the game's own patch server.

No game install is needed: the patch server tells the current version, and SnosMe's
`pathofexile-dat` (needs Node.js) downloads just the files we read, about 200 MB.

Usage, from backend/:
    python -m scripts.update_translations            # only after a game patch
    python -m scripts.update_translations --force    # in any case

``data/game_version.txt`` keeps the game version of the files. Nothing is written when the
result has clearly less text than what we have: then the game changed its format.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import update_gem_passive_text as texts  # noqa: E402
import update_item_translations as items  # noqa: E402

DATA_DIR = items.DATA_DIR
VERSION_PATH = DATA_DIR / "game_version.txt"
EXPORTER = "pathofexile-dat@16.1.1"
PATCH_SERVER = ("patch.pathofexile2.com", 13060)
LANGUAGES = {
    "tr": "Turkish", "de": "German", "fr": "French", "es": "Spanish", "pt": "Portuguese",
    "ru": "Russian", "ja": "Japanese", "ko": "Korean", "zh-TW": "Traditional Chinese",
}
STAT_FILES = (
    "stat_descriptions", "skill_stat_descriptions", "gem_stat_descriptions", "passive_skill_stat_descriptions",
    *texts.ENDGAME_STAT_FILES,
)
TABLES = {
    "BaseItemTypes": ["Id", "Name", "Inflection"],
    "ItemClasses": ["Id", "Name"],
    "Words": ["Wordlist", "Text", "Text2", "Inflection"],
    "ClientStrings": ["Id", "Text"],
    "ActiveSkills": ["Id", "DisplayedName", "Description"],
    "GemEffects": ["Id", "SupportText"],
    "PassiveSkills": ["Id", "Name"],
    "Characters": ["Id", "Name"],
    "Ascendancy": ["Id", "Name"],
    "Mods": ["Name", "GenerationType", "Domain"],
}
KEEP_AT_LEAST = 0.95
MAY_SHRINK = {"english_only_stats"}  # gets shorter when the game translates more


def parse_patch_reply(reply: bytes) -> str:
    """'1.0.1.2.2' from the server's answer, which holds 'https://.../1.0.1.2.2/' in UTF-16."""
    for start in (0, 1):  # the text can begin at an even or an odd byte
        match = re.search(r"/(\d+(?:\.\d+){2,})/", reply[start:].decode("utf-16-le", "ignore"))
        if match:
            return match[1]
    raise ValueError("The patch server's answer has no game version")


def current_game_version() -> str:
    with socket.create_connection(PATCH_SERVER, timeout=20) as conn:
        conn.sendall(bytes([1, 7]))
        return parse_patch_reply(conn.recv(4096))


def export(version: str, folder: Path) -> None:
    config = {
        "patch": version,
        "translations": ["English", *LANGUAGES.values()],
        "files": [f"data/statdescriptions/{name}.csd" for name in STAT_FILES],
        "tables": [{"name": name, "columns": columns} for name, columns in TABLES.items()],
    }
    (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
    npx = shutil.which("npx")
    if npx is None:
        raise SystemExit("Node.js (npx) is needed to read the game files.")
    subprocess.run([npx, "--yes", EXPORTER], cwd=folder, check=True, timeout=1200)


def build_all(folder: Path) -> dict[str, dict[str, Any]]:
    """{file name in data/: its new content}"""
    files: dict[str, dict[str, Any]] = {name: {} for name in texts.BUILDERS}
    for code, language in LANGUAGES.items():
        files[items.output_name(language)] = items.build(folder, language)
        for name, builder in texts.BUILDERS.items():
            files[name][code] = builder(folder, language)
    return files


def _sizes(data: dict[str, Any]) -> dict[str, int]:
    """Entries of every table of a file: 'stats' of an item text, 'ko/names' of the other files."""
    sizes: dict[str, int] = {}
    for key, value in data.items():
        if isinstance(value, dict) and value and all(isinstance(v, (dict, list)) for v in value.values()):
            sizes.update({f"{key}/{sub}": len(table) for sub, table in value.items()})
        elif isinstance(value, (dict, list)):
            sizes[key] = len(value)
    return sizes


def lost_text(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Tables that got clearly smaller."""
    now = _sizes(new)
    return [
        f"{path}: {before} -> {now.get(path, 0)}"
        for path, before in _sizes(old).items()
        if path not in MAY_SHRINK and before >= 20 and now.get(path, 0) < KEEP_AT_LEAST * before
    ]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="also when the game version did not change")
    ap.add_argument("--export-dir", type=Path, help="use this finished export instead of downloading one")
    args = ap.parse_args()

    version = current_game_version()
    known = VERSION_PATH.read_text(encoding="utf-8").strip() if VERSION_PATH.exists() else ""
    if version == known and not args.force:
        print(f"Translations are up to date with game version {version}")
        return 0

    with tempfile.TemporaryDirectory() as tmp:
        folder = args.export_dir or Path(tmp)
        if args.export_dir is None:
            export(version, folder)
        files = build_all(folder)

    problems = []
    for name, data in files.items():
        path = DATA_DIR / name
        if path.exists():
            problems += [f"{name} {line}" for line in lost_text(json.loads(path.read_text(encoding="utf-8")), data)]
    if problems:
        raise SystemExit("Text got lost, nothing was written:\n" + "\n".join(problems))

    for name, data in files.items():
        (DATA_DIR / name).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="\n")
    VERSION_PATH.write_text(version + "\n", encoding="utf-8", newline="\n")
    print(f"Translations of game version {version} written (before: {known or 'unknown'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
