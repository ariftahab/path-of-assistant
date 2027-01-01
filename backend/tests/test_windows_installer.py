"""Setup.exe starts setup.ps1, and through it the app: what Windows forbids Setup.exe, it forbids them too."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ISS = ROOT / "installer" / "PathOfAssistant.iss"

sys.path.insert(0, str(ROOT / "installer"))
from build_release import find_iscc  # noqa: E402


def _setup_section() -> str:
    return re.search(r"^\[Setup\]\n(.*?)^\[", ISS.read_text(encoding="utf-8"), re.S | re.M).group(1)


def test_setup_exe_may_follow_the_links_ai_clis_are_installed_as():
    assert re.search(r"^RedirectionGuard=no$", _setup_section(), re.M)


@pytest.mark.skipif(sys.platform != "win32" or not find_iscc(), reason="needs Windows and Inno Setup")
def test_a_cli_behind_a_junction_is_found_from_setup_exe(tmp_path):
    """Codex's own installer makes Programs/OpenAI/Codex/bin a junction."""
    target = tmp_path / "release"
    target.mkdir()
    (target / "codex.exe").write_bytes(b"")
    link = tmp_path / "local" / "Programs" / "OpenAI" / "Codex" / "bin"
    link.parent.mkdir(parents=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)

    seen = tmp_path / "seen.txt"
    probe = tmp_path / "probe.py"
    probe.write_text(
        f"import os, pathlib\npathlib.Path({str(seen)!r}).write_text(str(os.path.isfile({str(link / 'codex.exe')!r})))\n",
        encoding="utf-8",
    )
    # The real settings, but under another id, and nothing is installed or registered
    settings = re.sub(r"^AppId=.*$", "AppId=poa-installer-test", _setup_section(), flags=re.M)
    settings = settings.replace("..\\assets", str(ROOT / "assets"))
    script = tmp_path / "test.iss"
    script.write_text(
        f'#define MyAppVersion "0"\n#define OutputDir "{tmp_path}"\n[Setup]\n{settings}\n'
        "CreateAppDir=no\nUninstallable=no\n[Run]\n"
        f'Filename: "{sys.executable}"; Parameters: """{probe}"""; Flags: runhidden\n',
        encoding="utf-8-sig",
    )
    subprocess.run([find_iscc(), "/Q", str(script)], check=True, capture_output=True, timeout=120)
    subprocess.run(
        [str(tmp_path / "PathOfAssistant-Setup.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
        check=True,
        timeout=120,
    )
    assert seen.read_text() == "True"
