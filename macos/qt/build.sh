#!/bin/bash
# Local build only. Does not invoke a package manager or fetch weights.
set -euo pipefail
cd "$(dirname "$0")/../.."
python="${QWENDIVE_PYTHON:-$(command -v python3)}"
prefix="$("$python" -Bs -c 'import sys; print(sys.base_prefix)')"
version="$("$python" -Bs -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
site="$("$python" -Bs -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
mkdir -p build/{cache,qt-deps}
xcrun swiftc -swift-version 5 -target arm64-apple-macos14.0 -module-cache-path "$PWD/build/cache" \
    -emit-library -module-name QwenDiveNative macos/qt/*.swift -o build/qt-deps/libQwenDiveNative.dylib
if [[ "${1:-}" == "--native-only" ]]; then exit 0; fi
for file in silero_vad.onnx 3dspeaker_campplus.onnx sense-voice-int8/{tokens.txt,model.int8.onnx}; do
    test -s "client/models/$file" || { echo "缺少 client/models/$file" >&2; exit 1; }
done
PYTHONPATH="$PWD/build/qt-deps" NO_PROXY='*' no_proxy='*' "$python" -Bs -c \
 'import av, sounddevice, sherpa_onnx, PyQt5.QtWidgets, websockets, PIL, numpy'

stage="$(mktemp -d "$PWD/build/qt-package.XXXXXX")"
dest="$PWD/build/QwenDiveQt.app"
bundle="$stage/QwenDiveQt.app"
resources="$bundle/Contents/Resources"
cleanup_stage() {
    if [[ -d "$stage/previous.app" && ! -e "$dest" ]]; then mv "$stage/previous.app" "$dest"; fi
    "$python" -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "$stage"
}
trap cleanup_stage EXIT
mkdir -p "$bundle/Contents/MacOS" "$resources"/{client/models/sense-voice-int8,macos/qt}
plutil -lint macos/qt/Info.plist
cp macos/qt/Info.plist "$bundle/Contents/"
cp LICENSE assets/qwendive.svg "$resources/"
cp client/*.py "$resources/client/"
cp client/models/{3dspeaker_campplus,silero_vad}.onnx "$resources/client/models/"
cp client/models/sense-voice-int8/{model.int8.onnx,tokens.txt} "$resources/client/models/sense-voice-int8/"
cp -R build/qt-deps "$resources/"
cp macos/qt/*.py "$resources/macos/qt/"
xcrun clang -arch arm64 -mmacosx-version-min=14.0 -I"$prefix/include/python$version" -L"$prefix/lib" \
    -Wl,-rpath,"$prefix/lib" -lpython"$version" -DPY_PREFIX="\"$prefix\"" -DPY_SITE="\"$site\"" macos/qt/main.c \
    -o "$bundle/Contents/MacOS/QwenDiveQt"
codesign --force --sign "${QWENDIVE_SIGN_ID:--}" --timestamp=none "$bundle"
codesign --verify --strict "$bundle"
if [[ -e "$dest" ]]; then
    test -f "$dest/Contents/Resources/macos/qt/launch.py"
    mv "$dest" "$stage/previous.app"
fi
mv "$bundle" "$dest"
echo "$dest"
