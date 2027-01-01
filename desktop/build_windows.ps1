<#
.SYNOPSIS
    Build the LocalCode Windows desktop app (Tauri + Rust shell) and create a portable distribution + Start Menu shortcut.
.DESCRIPTION
    Bundling an isolated Python + LangGraph + FastAPI + Uvicorn + Pydantic runtime with PyInstaller on Windows
    is fragile due to native extension discovery and dynamic package hooks; instead, the generated launcher uses
    the installed Python environment cleanly.
#>
param(
    [switch]$CreateShortcut,
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"

$DesktopDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $DesktopDir
$TauriDir = Join-Path $DesktopDir "src-tauri"
$FrontendDir = Join-Path $DesktopDir "frontend"
$DistDir = Join-Path $DesktopDir "dist\localcode-desktop"

# Ensure cargo is on PATH if installed via rustup
$CargoBin = Join-Path $env:USERPROFILE ".cargo\bin"
if ((Test-Path $CargoBin) -and ($env:Path -notlike "*$CargoBin*")) {
    $env:Path = "$CargoBin;$env:Path"
}

if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    throw "cargo.exe not found. Install Rust via winget install Rustlang.Rustup and open a new terminal."
}

# Resolve Python interpreter for the launcher (prefer project .venv)
if (-not $PythonExe) {
    $VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $VenvPy) {
        $PythonExe = $VenvPy
    } else {
        $PyCmd = Get-Command python -ErrorAction SilentlyContinue
        if ($PyCmd) {
            $PythonExe = $PyCmd.Source
        } else {
            $PythonExe = "python"
        }
    }
}

# 1. Sync offline UI frontend from single source of truth
New-Item -ItemType Directory -Force -Path $FrontendDir | Out-Null
Copy-Item -Force (Join-Path $RepoRoot "src\localcode\ui_static\index.html") (Join-Path $FrontendDir "index.html")
Copy-Item -Force (Join-Path $RepoRoot "src\localcode\ui_static\app.js") (Join-Path $FrontendDir "app.js")

# 2. Build Tauri release binary offline (produces portable exe cleanly; try NSIS installer too if makensis exists)
Push-Location $TauriDir
try {
    cargo build --release --offline
    if ($LASTEXITCODE -ne 0) {
        throw "cargo build --release --offline failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

$ReleaseExe = Join-Path $TauriDir "target\release\localcode-desktop.exe"
if (-not (Test-Path $ReleaseExe)) {
    throw "Expected binary not found: $ReleaseExe"
}

# 3. Assemble portable folder
New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
Copy-Item -Force $ReleaseExe (Join-Path $DistDir "localcode-desktop.exe")
Copy-Item -Force (Join-Path $TauriDir "icons\icon.ico") (Join-Path $DistDir "localcode.ico")

$LauncherPath = Join-Path $DistDir "launch_localcode.cmd"
$LauncherContent = @"
@echo off
setlocal
set "LOCALCODE_PYTHON=$PythonExe"
start "" "%~dp0localcode-desktop.exe"
"@
Set-Content -Path $LauncherPath -Value $LauncherContent -Encoding ASCII

Write-Host "Portable desktop folder ready: $DistDir"

# Optional NSIS installer if makensis + cargo-tauri are both present
if ((Get-Command makensis -ErrorAction SilentlyContinue) -and (Get-Command cargo-tauri -ErrorAction SilentlyContinue)) {
    Push-Location $TauriDir
    try {
        cargo tauri build --bundles nsis
    } finally {
        Pop-Location
    }
} else {
    Write-Host "Note: NSIS (makensis) not detected; portable folder created at $DistDir."
}

# 4. Create Start Menu shortcut (opt-in only; never writes outside D:\Local Code Agent\ by default)
if ($CreateShortcut) {
    $StartMenuPrograms = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
    $ShortcutPath = Join-Path $StartMenuPrograms "LocalCode.lnk"
    Write-Host "Shortcut path to write outside D:\Local Code Agent\: $ShortcutPath"
    $Confirm = Read-Host "Type YES to confirm creating this Start Menu shortcut"
    if ($Confirm -ceq "YES") {
        if (-not (Test-Path $StartMenuPrograms)) {
            throw "Start Menu Programs folder does not exist: $StartMenuPrograms"
        }
        $WshShell = New-Object -ComObject WScript.Shell
        $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
        $Shortcut.TargetPath = $LauncherPath
        $Shortcut.WorkingDirectory = $DistDir
        $Shortcut.IconLocation = (Join-Path $DistDir "localcode.ico")
        $Shortcut.Description = "LocalCode — Offline Modular Coding Agent"
        $Shortcut.Save()
        Write-Host "Start Menu shortcut created: $ShortcutPath"
    } else {
        Write-Host "Start Menu shortcut skipped (confirmation not given)."
    }
} else {
    Write-Host "Skipped Start Menu shortcut (re-run with -CreateShortcut to opt in; nothing written outside D:\Local Code Agent\)."
}
