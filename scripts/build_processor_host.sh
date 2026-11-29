#!/bin/sh
set -eu
if [ "$#" -ne 1 ] || [ ! -d "$1/pluginterfaces" ]; then
  echo 'Usage: sh scripts/build_processor_host.sh /path/to/vst3sdk' >&2
  exit 2
fi
repo=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
mkdir -p "$repo/.venv/libexec"
xcrun clang++ -std=c++17 -O2 -I "$1" -framework CoreFoundation "$repo/tools/serum_host.cpp" -o "$repo/.venv/libexec/serum-host"
xcrun clang++ -std=c++17 -fobjc-arc -O2 -framework AudioToolbox -framework Foundation -framework CoreFoundation "$repo/tools/serum_au_preset.mm" -o "$repo/.venv/libexec/serum-au-preset"
