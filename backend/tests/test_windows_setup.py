"""Regression tests for installer/setup.ps1 (Windows PowerShell 5.1)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SETUP_PS1 = Path(__file__).resolve().parents[2] / "installer" / "setup.ps1"

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not shutil.which("powershell"),
    reason="needs Windows PowerShell",
)

# Loads one function out of setup.ps1 without running the setup itself, and
# stubs everything around it except the winget call.
HARNESS = r"""
$ErrorActionPreference = "Continue"
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:POA_SETUP, [ref]$null, [ref]$null)
$fn = $ast.Find({
    param($n)
    $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $env:POA_FUNCTION
}, $true)
. ([scriptblock]::Create($fn.Extent.Text))
function Write-Info {}
function Write-Log {}
function Write-WarnLine {}
function Update-SessionPath {}
function Invoke-WebRequest { throw "no network in tests" }
function Find-AgyExe { if ($env:POA_FOUND) { return "C:\fake\agy.exe" }; return $null }
function Find-PythonExe { if ($env:POA_FOUND) { return @{ Path = "C:\fake\python.exe"; Version = "3.12.10" } }; return $null }
$result = & $env:POA_FUNCTION
$type = if ($null -eq $result) { "null" } else { $result.GetType().Name }
$json = @{ type = $type; text = "$result" } | ConvertTo-Json -Compress
[System.IO.File]::WriteAllText($env:POA_RESULT, $json)
"""


def run_install(tmp_path, function, found):
    (tmp_path / "winget.cmd").write_text("@echo Instalado correctamente\r\n@echo Listo\r\n")
    script = tmp_path / "harness.ps1"
    script.write_text(HARNESS)
    result = tmp_path / "result.json"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "TEMP": str(tmp_path),
        "POA_SETUP": str(SETUP_PS1),
        "POA_FUNCTION": function,
        "POA_FOUND": "1" if found else "",
        "POA_RESULT": str(result),
    }
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        env=env,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert result.exists(), proc.stderr
    # winget's progress must stay visible to the user
    assert "Instalado correctamente" in proc.stdout
    return json.loads(result.read_text())


def test_agy_install_returns_only_the_path(tmp_path):
    assert run_install(tmp_path, "Install-AgyCli", found=True) == {
        "type": "String",
        "text": r"C:\fake\agy.exe",
    }


def test_python_install_returns_only_the_python_info(tmp_path):
    assert run_install(tmp_path, "Install-Python312", found=True)["type"] == "Hashtable"


@pytest.mark.parametrize("function", ["Install-AgyCli", "Install-Python312"])
def test_failed_install_returns_null(tmp_path, function):
    assert run_install(tmp_path, function, found=False)["type"] == "null"


# The questions of a first setup, with typed answers and only the listed CLIs on the PC
CHOICE_HARNESS = r"""
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:POA_SETUP, [ref]$null, [ref]$null)
$ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true) |
    Where-Object { $_.Name -in "Select-AiProvider", "Get-ConfiguredProvider", "Write-DefaultEnvFile" } |
    ForEach-Object { . ([scriptblock]::Create($_.Extent.Text)) }
function Write-Info { param($m) Write-Host $m }
function Write-Ok { param($m) Write-Host $m }
function Write-WarnLine { param($m) Write-Host $m }
function Update-SessionPath {}
function Start-Process { param($u) Write-Host "OPENED $u" }
function Find-AiCli { $found = @{}; $env:POA_CLIS -split "," | Where-Object { $_ } | ForEach-Object { $found[$_] = $_ }; return $found }
$script:answers = [System.Collections.Queue]@($env:POA_ANSWERS -split ",")
function Read-Host { if ($script:answers.Count -eq 0) { Write-Host "ASKED TOO OFTEN"; exit 9 }; return $script:answers.Dequeue() }
$EnvExampleFile = $env:POA_EXAMPLE
$RootDir = Split-Path (Split-Path $env:POA_SETUP)
$EnvFile = $env:POA_ENV
Write-Host "BEFORE=[$(Get-ConfiguredProvider)]"
Write-DefaultEnvFile -Provider (Select-AiProvider)
Write-Host "AFTER=[$(Get-ConfiguredProvider)]"
"""


@pytest.mark.parametrize(
    ("answers", "clis", "chosen", "said"),
    [
        ("", "", "agy", "recommended"),
        ("1", "codex", "agy", ""),
        ("2", "codex", "codex", "codex login"),
        ("3", "opencode", "opencode", "With a local model no sign-in is needed"),
        ("4,y", "claude", "claude", "may"),
        ("4,,", "claude", "agy", "suspend accounts"),  # Enter does not accept the warning
        ("2,", "", "agy", "Codex was not found"),
        ("9,2", "codex", "codex", "Please type a number from 1 to 5"),
        ("5,3", "opencode", "opencode", "OPENED https://github.com/ariftahab/path-of-assistant/blob/main/LOCAL-AI-GUIDE.md#"),
        ("5,", "", "agy", "The guide opens in your browser"),
    ],
)
def test_first_setup_asks_for_the_ai(tmp_path, answers, clis, chosen, said):
    script = tmp_path / "choice.ps1"
    script.write_text(CHOICE_HARNESS)
    env_file = tmp_path / ".env"
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        env={
            **os.environ,
            "POA_SETUP": str(SETUP_PS1),
            "POA_ANSWERS": answers,
            "POA_CLIS": clis,
            "POA_EXAMPLE": str(SETUP_PS1.parents[1] / "backend" / ".env.example"),
            "POA_ENV": str(env_file),
        },
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert "BEFORE=[]" in proc.stdout, proc.stderr
    assert f"AFTER=[{chosen}]" in proc.stdout, proc.stdout
    assert said in proc.stdout
    assert "Guide:      https://github.com/" in proc.stdout
    assert f"Guide file: {SETUP_PS1.parents[1] / 'LOCAL-AI-GUIDE.md'}" in proc.stdout
    text = env_file.read_text(encoding="utf-8")
    assert f"CLI_PROVIDER={chosen}\n" in text.replace("\r\n", "\n")
    assert "AGY_AUTO_MODEL=gemini-4-hydrogen-medium" in text


FIND_HARNESS = r"""
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:POA_SETUP, [ref]$null, [ref]$null)
$fn = $ast.Find({
    param($n)
    $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Find-AiCli"
}, $true)
. ([scriptblock]::Create($fn.Extent.Text))
function Write-Log {}
$BackendDir = Join-Path (Split-Path (Split-Path $env:POA_SETUP)) "backend"
$found = (Find-AiCli -Python $env:POA_PYTHON -Names "codex", "opencode", "claude")
[System.IO.File]::WriteAllText($env:POA_RESULT, ($found | ConvertTo-Json -Compress))
"""

WINGET = "AppData/Local/Microsoft/WinGet/Packages"


@pytest.mark.parametrize(
    ("installed", "found"),
    [
        ("AppData/Local/Programs/OpenAI/Codex/bin/codex.exe", "codex"),
        (f"{WINGET}/OpenAI.Codex_Microsoft.Winget.Source_8wekyb3d8bbwe/codex-x86_64-pc-windows-msvc.exe", "codex"),
        (".local/bin/claude.exe", "claude"),
        (f"{WINGET}/Anthropic.ClaudeCode_Microsoft.Winget.Source_8wekyb3d8bbwe/claude.exe", "claude"),
        ("AppData/Roaming/npm/opencode.cmd", "opencode"),
    ],
)
def test_setup_finds_a_cli_where_its_installer_puts_it(tmp_path, installed, found):
    """A CLI that works in the user's terminal was "not installed" in Setup."""
    home = tmp_path / "Bülbül"
    exe = home / installed
    result = tmp_path / "found.json"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    script = tmp_path / "find.ps1"
    script.write_text(FIND_HARNESS)
    system = Path(os.environ["SYSTEMROOT"]) / "System32"
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        env={
            **os.environ,
            "PATH": f"{system};{system / 'WindowsPowerShell' / 'v1.0'}",
            "USERPROFILE": str(home),
            "APPDATA": str(home / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(home / "AppData" / "Local"),
            "POA_SETUP": str(SETUP_PS1),
            "POA_RESULT": str(result),
            "POA_PYTHON": sys.executable,
        },
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert result.exists(), proc.stdout + proc.stderr
    command = json.loads(result.read_text(encoding="utf-8")).get(found, "")
    # A name alone: the PC that runs the test has this CLI on its own PATH
    assert command in (found, f'& "{exe}"') or command.lower() == f'& "{exe}"'.lower()
