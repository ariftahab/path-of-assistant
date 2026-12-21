param([switch]$NoBrowser)
$ErrorActionPreference = "SilentlyContinue"
$Port = 8765
$Url = "http://127.0.0.1:$Port"
$HealthUrl = "$Url/api/health"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $RootDir "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"

# Refresh PATH from the registry so tools installed by winget (e.g. agy) are found
# immediately without signing out of Windows.
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
$MachinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
$ExtraPaths = @(
    (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links")
)
$WinGetPackages = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages"
if (Test-Path $WinGetPackages) {
    $AgyPkgDirs = Get-ChildItem -Path $WinGetPackages -Directory -Filter "Google.AntigravityCLI*" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending |
        Select-Object -ExpandProperty FullName
    if ($AgyPkgDirs) { $ExtraPaths += $AgyPkgDirs }
}
$CombinedPaths = @($UserPath, $MachinePath) + $ExtraPaths + @($env:PATH) |
    Where-Object { $_ } |
    ForEach-Object { $_ -split ';' } |
    Where-Object { $_ -and (Test-Path $_) } |
    Select-Object -Unique
if ($CombinedPaths) {
    $env:PATH = ($CombinedPaths -join ';')
}

function Test-ServerReady {
    try {
        $r = Invoke-WebRequest -Uri $HealthUrl -UseBasicParsing -TimeoutSec 2
        return ($r.StatusCode -eq 200)
    } catch {
        return $false
    }
}

# Give the server a moment to finish sending the restart response before stopping it.
if ($NoBrowser) { Start-Sleep -Milliseconds 800 }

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

if (-not $NoBrowser) {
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
        # Launch in standalone desktop app mode (no address bar, no tabs)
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
}
