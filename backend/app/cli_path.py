"""Finding the AI CLIs installed on this PC, also when their folder is not on the server's PATH.

An installer can leave its folder off PATH: Claude Code's on Windows puts ``claude.exe`` in
``~/.local/bin``. And a process keeps the PATH it was started with, so a CLI installed while the
server runs stays unseen until a restart.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

# Under the user's home: Claude Code, Antigravity, OpenCode and tools built with Cargo
_HOME_DIRS = (".local/bin", ".antigravity/bin", ".opencode/bin", ".cargo/bin")
_SYSTEM_DIRS = () if sys.platform == "win32" else ("/opt/homebrew/bin", "/usr/local/bin")
_WINGET_PACKAGES = ("Anthropic.ClaudeCode*", "Google.AntigravityCLI*")


def _registry_dirs() -> list[str]:
    """The folders on PATH for programs started now, which can be newer than our own PATH."""
    if sys.platform != "win32":
        return []
    import winreg

    dirs: list[str] = []
    for root, key in (
        (winreg.HKEY_CURRENT_USER, "Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ):
        try:
            with winreg.OpenKey(root, key) as handle:
                value = str(winreg.QueryValueEx(handle, "Path")[0])
        except OSError:
            continue
        dirs += [os.path.expandvars(part.strip().strip('"')) for part in value.split(";")]
    return [folder for folder in dirs if folder]


def _install_dirs() -> list[str]:
    """Where the CLIs' own installers, npm and WinGet put them."""
    home = Path.home()
    dirs = [home / folder for folder in _HOME_DIRS]
    if sys.platform == "win32":
        dirs.append(Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / "npm")
        winget = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "Microsoft" / "WinGet"
        dirs.append(winget / "Links")
        for package in _WINGET_PACKAGES:
            dirs += (winget / "Packages").glob(package)
    return [*map(str, dirs), *_SYSTEM_DIRS]


def refresh_path() -> None:
    """Add the missing folders to this process's PATH, after the ones already there.

    Changing PATH itself, not only the lookup, also lets a CLI started by us find its own tools (npm's need node).
    """
    path = [part for part in os.environ.get("PATH", "").split(os.pathsep) if part]
    seen = {os.path.normcase(os.path.normpath(part)) for part in path}
    for folder in [*_registry_dirs(), *_install_dirs()]:
        key = os.path.normcase(os.path.normpath(folder))
        if key not in seen and os.path.isdir(folder):
            seen.add(key)
            path.append(folder)
    os.environ["PATH"] = os.pathsep.join(path)


def find_cli(name: str) -> str | None:
    """The full path of a CLI installed on this PC, or None."""
    found = shutil.which(name)
    if not found:
        refresh_path()
        found = shutil.which(name)
    return found
