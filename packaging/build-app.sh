#!/usr/bin/env bash
# Builds dist/GP100FirmwareBuilder on GitHub's Linux and Windows machines. Needs: pip install -e ".[app,dev,audition]" ziglang
set -euo pipefail

echo "$GITHUB_REPOSITORY" > src/gp100mods/data/repository     # where the app looks for a newer version

if [ "$RUNNER_OS" = Windows ]; then
  python -m gp100mods.fxbuilder.audition build --zig
  sep=";"
  icu=$(python -c "import pathlib, PySide6; print((pathlib.Path(PySide6.__file__).parent / 'resources/icudtl.dat').as_posix())")
  addons=(PySide6/QtWebChannel.pyd PySide6/Qt6{WebChannel,Positioning}.dll)
  system=(--collect-all _sounddevice_data             # PortAudio
          --add-data "$icu;PySide6/resources")        # the tab support reads it, but its download does not have it
else
  python -m gp100mods.fxbuilder.audition build
  sep=":"
  addons=(PySide6/QtWebChannel.abi3.so PySide6/Qt/lib/libQt6{WebChannel,Positioning}.so.6)
  system=(--add-binary "$(ldconfig -p | awk '/libportaudio\.so\.2 /{print $NF; exit}'):.")
fi

# The tab support needs these files of PySide6-Addons, which its download does not have. Installed in the environment, all of Addons would go in.
pip install -q --no-deps --target build/addons "PySide6-Addons==$(python -c 'import PySide6; print(PySide6.__version__)')"
for file in "${addons[@]}"; do system+=(--add-data "build/addons/$file$sep$(dirname "$file")"); done

pyinstaller --noconfirm --windowed --name GP100FirmwareBuilder --icon packaging/gp100.ico \
  --paths src --paths firmware/opengp100/sources/tools --hidden-import stock_usb_update --exclude-module tkinter \
  --collect-all imageio_ffmpeg --collect-all sounddevice \
  --add-data "src/gp100mods/data${sep}gp100mods/data" \
  --add-data "src/gp100mods/fxbuilder/blocks.json${sep}gp100mods/fxbuilder" \
  --add-data "src/gp100mods/fxbuilder/native/*gp100fxb.*${sep}gp100mods/fxbuilder/native" \
  --add-data "firmware/opengp100/sources/tools/*.py${sep}opengp100/tools" \
  --add-data "firmware/opengp100/sources/storage/flash_layout.h${sep}opengp100/storage" \
  "${system[@]}" packaging/entry.py
