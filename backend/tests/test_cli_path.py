"""Finding an installed AI CLI whose folder is not on the server's PATH."""

import os
import sys

import pytest

from app import cli_path


@pytest.fixture
def pc(monkeypatch, tmp_path):
    """A PC with an empty home, an empty PATH and nothing in the registry."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(tmp_path)  # Windows also looks in the current folder
    monkeypatch.setattr(cli_path.Path, "home", lambda: home)
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(cli_path, "_SYSTEM_DIRS", ())
    monkeypatch.setattr(cli_path, "_registry_dirs", lambda: [])
    return home


def _install(folder, name="claude"):
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / (f"{name}.exe" if sys.platform == "win32" else name)
    exe.write_bytes(b"")
    exe.chmod(0o755)
    return exe


def _same(found, exe):
    return found is not None and os.path.normcase(found) == os.path.normcase(str(exe))


def test_claude_is_found_where_its_installer_puts_it(pc):
    """Claude Code's Windows installer uses ~/.local/bin and can leave it off PATH."""
    assert cli_path.find_cli("claude") is None
    exe = _install(pc / ".local" / "bin")
    assert _same(cli_path.find_cli("claude"), exe)


def test_a_folder_added_to_the_registry_after_the_start_is_found(pc, monkeypatch, tmp_path):
    exe = _install(tmp_path / "custom", "codex")
    monkeypatch.setattr(cli_path, "_registry_dirs", lambda: [str(exe.parent)])
    assert _same(cli_path.find_cli("codex"), exe)


def test_the_users_own_path_order_wins(pc, monkeypatch, tmp_path):
    _install(pc / ".local" / "bin")
    first = _install(tmp_path / "first")
    monkeypatch.setenv("PATH", str(first.parent))
    cli_path.refresh_path()
    assert _same(cli_path.find_cli("claude"), first)


def test_refreshing_twice_adds_a_folder_once(pc):
    _install(pc / ".local" / "bin")
    cli_path.refresh_path()
    once = os.environ["PATH"]
    cli_path.refresh_path()
    assert os.environ["PATH"] == once
    assert once.split(os.pathsep).count(str(pc / ".local" / "bin")) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="WinGet is on Windows only")
def test_a_winget_package_without_a_link_is_found(pc):
    packages = pc / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    exe = _install(packages / "Anthropic.ClaudeCode_Microsoft.Winget.Source_8wekyb3d8bbwe")
    assert _same(cli_path.find_cli("claude"), exe)


@pytest.mark.skipif(sys.platform != "win32", reason="the registry is on Windows only")
def test_the_real_registry_can_be_read():
    dirs = cli_path._registry_dirs()
    assert any(os.path.normcase(d).endswith("system32") for d in dirs), dirs
    assert not any("%" in d for d in dirs if "SystemRoot" in d)


def test_settings_offer_a_cli_installed_while_the_app_runs(pc, monkeypatch):
    from app import app_settings
    from app.config import Settings

    monkeypatch.setattr(app_settings, "get_settings", lambda: Settings(_env_file=None))
    assert app_settings._cli_installed("claude") is False
    _install(pc / ".local" / "bin")
    assert app_settings._cli_installed("claude") is True
