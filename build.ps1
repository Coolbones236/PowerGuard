<#
.SYNOPSIS
    Build a standalone Windows executable for Guard Sentinel (PowerGuard) via PyInstaller.
#>
[CmdletBinding()]
param(
    [switch]$OneDir,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"

if ($Clean) {
    foreach ($dir in @("build", "dist")) {
        if (Test-Path $dir) {
            Remove-Item -Recurse -Force $dir
        }
    }
}

$pyinstallerCheck = python -m PyInstaller --version 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Error "PyInstaller is not installed. Run: pip install pyinstaller"
}

New-Item -ItemType Directory -Force -Path build | Out-Null

# Generate a multi-size .ico from assets/icon.png for Windows Explorer branding
$icoPath = Join-Path "build" "icon.ico"
if (Test-Path "assets/icon.png") {
    python -c "from PIL import Image; img = Image.open('assets/icon.png').convert('RGBA'); img.save(r'$icoPath', format='ICO', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])"
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Could not generate .ico file; building without executable icon."
        $icoPath = $null
    }
} else {
    $icoPath = $null
}

$modeFlag = if ($OneDir) { "--onedir" } else { "--onefile" }
$argsList = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--windowed",
    $modeFlag,
    "--name", "GuardSentinel",
    "--add-data", "assets;assets",
    "--collect-data", "customtkinter",
    "--hidden-import", "pystray._win32",
    "--hidden-import", "pycaw",
    "--hidden-import", "comtypes",
    "--hidden-import", "PIL._tkinter_finder"
)

if ($icoPath -and (Test-Path $icoPath)) {
    $argsList += @("--icon", $icoPath)
}

$argsList += "main.py"

Write-Host "Building GuardSentinel ($modeFlag)..."
& python @argsList
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "Build complete! Output is in dist\GuardSentinel$(if ($OneDir) { '\GuardSentinel.exe' } else { '.exe' })"
Write-Host "Place your .env file next to the executable before launching."
