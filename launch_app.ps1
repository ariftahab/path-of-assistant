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
    Start-Process -FilePath $PythonwExe `
        -ArgumentList "`"$DesktopApp`"", "$Url" `
        -WorkingDirectory $BackendDir
    exit 0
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

if ($Browser) {
    Start-Process -FilePath $Browser -ArgumentList "--app=$Url", "--window-size=1180,820"
} else {
    Start-Process $Url
}
