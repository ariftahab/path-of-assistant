$ErrorActionPreference = "SilentlyContinue"
$Port = 8765
$Url = "http://127.0.0.1:$Port"
$HealthUrl = "$Url/api/health"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $RootDir "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"

function Test-ServerReady {
    try {
        $r = Invoke-WebRequest -Uri $HealthUrl -UseBasicParsing -TimeoutSec 2
        return ($r.StatusCode -eq 200)
    } catch {
        return $false
    }
}

# An in-app update leaves this file: the running server still has the old code, so stop it first.
# "pip" means the Python packages changed too; they can only be replaced while the server is stopped.
$UpdateFlag = Join-Path $BackendDir "data\update_pending.txt"
if (Test-Path $UpdateFlag) {
    if (Test-ServerReady) {
        & (Join-Path $RootDir "stop_app.ps1") | Out-Null
        for ($i = 0; ($i -lt 25) -and (Test-ServerReady); $i++) { Start-Sleep -Milliseconds 200 }
    }
    if ((Get-Content -Path $UpdateFlag -Raw).Trim() -eq "pip") {
        & $PythonExe -m pip install -r (Join-Path $BackendDir "requirements.txt") | Out-Null
        if ($LASTEXITCODE -eq 0) { Remove-Item -Path $UpdateFlag -Force }
    }
}

if (-not (Test-ServerReady)) {
    Start-Process -FilePath $PythonExe `
        -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$Port" `
        -WorkingDirectory $BackendDir `
        -WindowStyle Hidden

    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 400
        if (Test-ServerReady) { break }
    }
}

# Respect the "Open in standalone window" choice from backend/data/app_settings.json (default on)
$OpenInAppWindow = $true
$AppSettingsPath = Join-Path $BackendDir "data\app_settings.json"
if (Test-Path $AppSettingsPath) {
    try {
        $AppSettings = Get-Content -Path $AppSettingsPath -Raw | ConvertFrom-Json
        if ($AppSettings.open_in_app_window -eq $false) {
            $OpenInAppWindow = $false
        }
    } catch {}
}

if ($OpenInAppWindow) {
    # Prefer native WebView2 window via pywebview (already in requirements.txt):
    # lighter than a full Chrome/Edge profile and opens external links in the default browser.
    $PythonwExe = Join-Path $BackendDir ".venv\Scripts\pythonw.exe"
    $DesktopApp = Join-Path $BackendDir "desktop_app.py"
    $PyWebViewPkg = Join-Path $BackendDir ".venv\Lib\site-packages\webview"
    $WebView2Keys = @(
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
        "HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
        "HKCU:\SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    )
    $HasWebView2 = ($WebView2Keys | Where-Object { Test-Path $_ } | Select-Object -First 1) -ne $null

    if ($HasWebView2 -and (Test-Path $PythonwExe) -and (Test-Path $DesktopApp) -and (Test-Path $PyWebViewPkg)) {
        $DesktopProc = Start-Process -FilePath $PythonwExe `
            -ArgumentList "`"$DesktopApp`"", "$Url" `
            -WorkingDirectory $BackendDir `
            -PassThru

        if ($DesktopProc) {
            # Cache the process handle so ExitCode is always populated on Windows PowerShell 5.1.
            $null = $DesktopProc.Handle
            # Wait briefly to catch early startup failures (.NET/WebView2/import errors)
            # and fall back to Chrome/Edge --app if desktop_app.py exits non-zero.
            $ExitedEarly = $DesktopProc.WaitForExit(2500)
            if (-not $ExitedEarly) {
                exit 0
            }
            if ($DesktopProc.ExitCode -eq 0) {
                # Focused an existing instance (or closed cleanly)
                exit 0
            }
            $DesktopLog = Join-Path $BackendDir "data\desktop_app.log"
            $Stamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
            Add-Content -Path $DesktopLog -Value "$Stamp [launcher] desktop_app.py exited early with code $($DesktopProc.ExitCode); falling back to browser."
        }
    }

    # Fallback: launch in standalone browser app mode (no address bar, no tabs)
    $BrowserPaths = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LocalAppData\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
    )
    $Browser = $BrowserPaths | Where-Object { Test-Path $_ } | Select-Object -First 1
} else {
    $Browser = $null
}

if ($Browser) {
    Start-Process -FilePath $Browser -ArgumentList "--app=$Url", "--window-size=1180,820"
} else {
    Start-Process $Url
}
