"""Finding the AI CLIs installed on this PC, also when their folder is not on the server's PATH.

An installer can leave its folder off PATH: Claude Code's on Windows puts ``claude.exe`` in
``~/.local/bin``. And a process keeps the PATH it was started with, so a CLI installed while the
server runs stays unseen until a restart. Version managers (fnm, nvm) change PATH in the shell's
profile only, so the user's own shell is asked for its PATH too.

Setup runs this file by itself, before the app's packages are installed, so that it finds the same
CLIs as the app: ``python cli_path.py codex claude`` prints each one it found, a tab and the
command that starts it in a terminal. Keep it free of imports from the app or its packages.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

# Under the user's home: Claude Code, Antigravity, OpenCode and tools built with Cargo
_HOME_DIRS = (".local/bin", ".antigravity/bin", ".opencode/bin", ".cargo/bin")
_SYSTEM_DIRS = () if sys.platform == "win32" else ("/opt/homebrew/bin", "/usr/local/bin")
_WINGET_PACKAGES = ("Anthropic.ClaudeCode*", "Google.AntigravityCLI*", "OpenAI.Codex*")
# WinGet keeps the name of the downloaded file and adds the short name as a link, which needs rights
# many accounts lack. Without the link only the long name is there.
_WINGET_LONG_NAMES = {"codex": "OpenAI.Codex*/codex-*-pc-windows-msvc.exe"}

_MARK = "__POA_PATH__"
_SHELL_TIMEOUT_S = 10
_shell_dirs: list[str] = []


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


def _shell_commands() -> list[list[str]]:
    """Commands that start the user's shells with their profile and print PATH between two marks."""
    if sys.platform == "win32":
        script = (
            "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
            f"[Console]::Out.Write('{_MARK}' + $env:PATH + '{_MARK}')"
        )
        shells = filter(None, map(shutil.which, ("powershell", "pwsh")))
        return [[shell, "-NoLogo", "-NonInteractive", "-Command", script] for shell in shells]
    shell = os.environ.get("SHELL") or ("/bin/zsh" if sys.platform == "darwin" else "/bin/bash")
    return [[shell, "-ilc", f'printf "%s%s%s" {_MARK} "$PATH" {_MARK}']]


def _path_of_shell(command: list[str]) -> list[str]:
    """The folders on PATH in the user's terminal; empty when its profile fails or hangs."""
    options = (
        {"creationflags": subprocess.CREATE_NO_WINDOW}
        if sys.platform == "win32"
        # An interactive shell would otherwise take over the terminal Setup runs in
        else {"start_new_session": True}
    )
    try:
        out = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=_SHELL_TIMEOUT_S,
            **options,
        ).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return []
    parts = out.split(_MARK)
    return [folder for folder in parts[1].split(os.pathsep) if folder] if len(parts) == 3 else []


def load_shell_dirs() -> None:
    """Ask the user's shells for their PATH. Takes a second or more: the server does it in the background."""
    global _shell_dirs
    _shell_dirs = [folder for command in _shell_commands() for folder in _path_of_shell(command)]


def _winget_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Microsoft" / "WinGet"


def _install_dirs() -> list[str]:
    """Where the CLIs' own installers, npm and WinGet put them."""
    home = Path.home()
    dirs = [home / folder for folder in _HOME_DIRS]
    if sys.platform == "win32":
        dirs.append(Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / "npm")
        winget = _winget_dir()
        dirs.append(winget.parents[1] / "Programs" / "OpenAI" / "Codex" / "bin")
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
    for folder in [*_registry_dirs(), *_shell_dirs, *_install_dirs()]:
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
    if not found and sys.platform == "win32" and name in _WINGET_LONG_NAMES:
        found = next(map(str, (_winget_dir() / "Packages").glob(_WINGET_LONG_NAMES[name])), None)
    return found


def terminal_command(name: str, found: str) -> str:
    """What the user types to start a CLI: its name, or its full path where a new terminal does not know the name."""
    if shutil.which(name, path=os.pathsep.join([*_registry_dirs(), *_shell_dirs])):
        return name
    return f'& "{found}"' if sys.platform == "win32" else f'"{found}"'


if __name__ == "__main__":
    load_shell_dirs()
    sys.stdout.reconfigure(encoding="utf-8")
    for cli in sys.argv[1:]:
        if cli_file := find_cli(cli):
            print(f"{cli}\t{terminal_command(cli, cli_file)}")
