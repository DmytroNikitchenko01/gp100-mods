# Build the Windows version of GP-100 Firmware Builder. Run in PowerShell, from the repository root.
# Needs: Python 3.10 to 3.15 for Windows (python.org; what PySide6 supports),
# and the bundled firmware in src\gp100mods\data\firmware\ (see README).
# NOTE: written without being able to run it on Windows - if a step fails, the commands are plain pip / PyInstaller calls.
param([switch]$SkipTests)       # -SkipTests: quicker trial builds
$ErrorActionPreference = "Stop"
$supported = "3.10", "3.11", "3.12", "3.13", "3.14", "3.15"
$ask = "import sys; print('%d.%d' % sys.version_info[:2])"

# Reuse an existing environment, with what is already installed in it, if its Python is suitable. Nothing is deleted.
$venv = $null
foreach ($name in ".venv-win", ".venv") {
    if (Test-Path "$name\Scripts\python.exe") {
        $version = & ".\$name\Scripts\python.exe" -c $ask
        if ($version -in $supported) { $venv = $name; break }
        Write-Host "$name uses Python $version, which is not supported; leaving it as it is."
    }
}
if (-not $venv) {
    if (Test-Path .venv-win) { throw ".venv-win exists but cannot be used: rename it and run this again." }
    # The newest suitable Python the "py" launcher knows, else "python".
    $exe = "python"
    $pyArgs = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $installed = (py -0p) -join "`n"
        foreach ($v in "3.15", "3.14", "3.13", "3.12", "3.11", "3.10") {
            if ($installed -match [regex]::Escape($v)) { $exe = "py"; $pyArgs = @("-$v"); break }
        }
    }
    $version = & $exe @pyArgs -c $ask
    if ($version -notin $supported) { throw "Python $version found: install Python 3.15 from python.org and run this again." }
    & $exe @pyArgs -m venv .venv-win
    $venv = ".venv-win"
}
Write-Host "Using $venv (Python $version)"
$py = ".\$venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install -e ".[app,dev,audition]"
& $py -m pip install pyinstaller ziglang
# The effect builder's audition engine (the pedal's own effect code as a small DLL, built with zig: no C compiler needed) and the sound output library.
& $py -m gp100mods.fxbuilder.audition build --zig
$env:QT_QPA_PLATFORM = "offscreen"
if ($SkipTests) { Write-Host "Tests skipped" } else { & $py -m pytest -q }
# Qt's web engine (tabs, downloaded later by the app) reads this file. On Windows it is in Essentials, not in the download.
$icu = & $py -c "import pathlib, PySide6; print(pathlib.Path(PySide6.__file__).parent / 'resources' / 'icudtl.dat')"
# These files of PySide6-Addons are not in that download either. Installed in the environment, all of Addons would go into the app.
$qt = & $py -c "import PySide6; print(PySide6.__version__)"
& $py -m pip install -q --no-deps --target build\addons "PySide6-Addons==$qt"
$addons = "QtWebChannel.pyd", "Qt6WebChannel.dll", "Qt6Positioning.dll" | ForEach-Object { "--add-data"; "build\addons\PySide6\$_;PySide6" }
& $py -m PyInstaller --noconfirm --windowed --name GP100FirmwareBuilder --icon packaging\gp100.ico @addons `
    --collect-all imageio_ffmpeg --add-data "$icu;PySide6\resources" --collect-all sounddevice --collect-all _sounddevice_data --add-data "src\gp100mods\fxbuilder\blocks.json;gp100mods\fxbuilder" --add-data "src\gp100mods\fxbuilder\native\gp100fxb.dll;gp100mods\fxbuilder\native" --add-data "src\gp100mods\data;gp100mods\data" --paths src `
    --paths firmware\opengp100\sources\tools --hidden-import stock_usb_update --exclude-module tkinter `
    --add-data "firmware\opengp100\sources\tools\*.py;opengp100\tools" `
    --add-data "firmware\opengp100\sources\storage\flash_layout.h;opengp100\storage" packaging\entry.py
$env:GP100_REQUIRE_FIRMWARE = "1"
$env:GP100_REQUIRE_AUDITION = "1"
.\dist\GP100FirmwareBuilder\GP100FirmwareBuilder.exe --selftest
Write-Host "`nDone: dist\GP100FirmwareBuilder\GP100FirmwareBuilder.exe (zip the whole dist\GP100FirmwareBuilder folder to share it)"
