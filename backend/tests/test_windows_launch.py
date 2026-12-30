"""launch_app.ps1 finishes a setup that a silent install (winget) or a closed window left undone."""

import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

LAUNCH_PS1 = Path(__file__).resolve().parents[2] / "launch_app.ps1"

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not shutil.which("powershell"),
    reason="needs Windows PowerShell",
)

# Stands in for installer/setup.ps1: notes that it ran, and stays open until told to stop
FAKE_SETUP = r"""
param([switch]$SkipShortcuts)
$root = Split-Path -Parent $PSScriptRoot
Add-Content -Path (Join-Path $root "runs.txt") -Value "SkipShortcuts=$SkipShortcuts"
for ($i = 0; ($i -lt 300) -and -not (Test-Path (Join-Path $root "stop.txt")); $i++) { Start-Sleep -Milliseconds 100 }
"""


def launch(app):
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(app / "launch_app.ps1")],
        capture_output=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
    )


def test_missing_packages_start_the_setup_once(tmp_path):
    app = tmp_path / "Path Of Assistant"  # a user name with a space is common
    (app / "installer").mkdir(parents=True)
    # Python is there but its packages are not: the setup was closed half way
    (app / "backend" / ".venv" / "Scripts").mkdir(parents=True)
    (app / "backend" / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    # The setup opens in a window of its own, which must not pop up on the screen of whoever runs the tests
    script = LAUNCH_PS1.read_text(encoding="utf-8-sig")
    visible = 'Start-Process -FilePath "powershell.exe" '
    assert script.count(visible) == 1
    (app / "launch_app.ps1").write_text(script.replace(visible, visible + "-WindowStyle Hidden "), encoding="utf-8-sig")
    (app / "installer" / "setup.ps1").write_text(FAKE_SETUP)
    runs = app / "runs.txt"
    try:
        launch(app)
        deadline = time.monotonic() + 30
        while not runs.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert runs.exists(), "the setup was not started"
        launch(app)  # a second click while the setup still runs
        time.sleep(3)
        assert runs.read_text().split() == ["SkipShortcuts=True"]
        assert not (app / "backend" / "data" / "server_port.txt").exists()  # no server without packages
    finally:
        (app / "stop.txt").write_text("")
        time.sleep(0.5)
