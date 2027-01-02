#!/usr/bin/env bash
# Build a self-contained, relocatable Apple Silicon macOS Beta Client (.app + .dmg) for QwenDive.
#
# Built directly on top of `macos/qt/` (Swift ScreenCaptureKit / Quartz / AX / Vision + PyQt5),
# bundling a relocatable standalone Python 3.11 runtime + client wheels + ONNX edge models + `.env`
# so beta testers on any Apple Silicon Mac (macOS 14+) simply drag QwenDive.app into /Applications
# and paste their personal invite code on first launch — zero Python/Homebrew/Xcode needed!
#
# Usage (run on Apple Silicon macOS 14+ or GitHub Actions `macos-14`):
#   bash scripts/build_beta_macos.sh --server wss://YOUR_HOST:8151/ws/skydive-native
#   bash scripts/build_beta_macos.sh --server wss://YOUR_HOST:8151/ws/skydive-native \
#       --invite-code qd-beta-alice-xxxx --label alice
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SERVER_URL=""
INVITE_CODE=""
LABEL=""
MAX_LANES=8
CERT_SHA256=""
MODELS_DIR="${QWENDIVE_MODELS_DIR:-$ROOT/client/models}"
VERSION="$(python3 -c 'import re, pathlib; m=re.search(r"APP_VERSION\s*=\s*\"([^\"]+)\"", pathlib.Path("client/version.py").read_text(encoding="utf-8")); print(m.group(1) if m else "0.6.7")')"
PY_TAG="20240814"
PY_VER="3.11.9"
PY_SHORT="3.11"
PIP_INDEX_URL=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --server) SERVER_URL="$2"; shift 2 ;;
    --invite-code) INVITE_CODE="$2"; shift 2 ;;
    --label) LABEL="$2"; shift 2 ;;
    --max-lanes) MAX_LANES="$2"; shift 2 ;;
    --cert-sha256) CERT_SHA256="$2"; shift 2 ;;
    --models-dir) MODELS_DIR="$2"; shift 2 ;;
    --version) VERSION="$2"; shift 2 ;;
    --pip-index-url) PIP_INDEX_URL="$2"; shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "$SERVER_URL" ]]; then
  echo "Usage: bash scripts/build_beta_macos.sh --server wss://YOUR_HOST:8151/ws/skydive-native" >&2
  exit 2
fi
if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "arm64" ]]; then
  echo "[Error] macOS Beta .dmg builder must run on Apple Silicon macOS (arm64)." >&2
  exit 1
fi

for f in silero_vad.onnx 3dspeaker_campplus.onnx sense-voice-int8/tokens.txt sense-voice-int8/model.int8.onnx; do
  if [[ ! -s "$MODELS_DIR/$f" ]]; then
    echo "[Error] Missing ONNX model: $MODELS_DIR/$f (run python3 scripts/download_models.py first)" >&2
    exit 1
  fi
done

CACHE_DIR="$ROOT/build/beta_cache/macos"
mkdir -p "$CACHE_DIR" "$ROOT/dist"

PBS_ARCHIVE="cpython-${PY_VER}+${PY_TAG}-aarch64-apple-darwin-install_only_stripped.tar.gz"
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/${PBS_ARCHIVE}"
if [[ ! -s "$CACHE_DIR/$PBS_ARCHIVE" ]]; then
  echo "[Download] Relocatable Python ($PBS_ARCHIVE)..."
  curl -fL --retry 3 "$PBS_URL" -o "$CACHE_DIR/$PBS_ARCHIVE.part"
  mv "$CACHE_DIR/$PBS_ARCHIVE.part" "$CACHE_DIR/$PBS_ARCHIVE"
fi

STAGE="$(mktemp -d "$ROOT/build/macos-beta-stage.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT

SUFFIX=""
[[ -n "$LABEL" ]] && SUFFIX="-${LABEL}"
APP_NAME="QwenDive.app"
BUNDLE="$STAGE/$APP_NAME"
RES="$BUNDLE/Contents/Resources"
mkdir -p "$BUNDLE/Contents/MacOS" "$RES"/{assets,client/models/sense-voice-int8,macos/qt,qt-deps,runtime}

echo "[1/6] Extracting standalone Python runtime..."
tar -xzf "$CACHE_DIR/$PBS_ARCHIVE" -C "$RES/runtime"
BUNDLED_PY="$RES/runtime/python/bin/python3"
"$BUNDLED_PY" -s -m pip install --upgrade pip >/dev/null

PIP_ARGS=(-s -m pip install --cache-dir "$CACHE_DIR/pip" -r "$ROOT/requirements-macos.txt")
[[ -n "$PIP_INDEX_URL" ]] && PIP_ARGS+=(-i "$PIP_INDEX_URL")
echo "[2/6] Installing macOS client dependencies into bundled Python..."
"$BUNDLED_PY" "${PIP_ARGS[@]}"

# Trim PyQt5 bloat
rm -rf "$RES/runtime/python/lib/python${PY_SHORT}/site-packages/PyQt5/Qt5/translations" \
       "$RES/runtime/python/lib/python${PY_SHORT}/site-packages/PyQt5/Qt5/qml" || true

echo "[3/6] Compiling Swift native helper (libQwenDiveNative.dylib)..."
mkdir -p "$ROOT/build/cache"
xcrun swiftc -swift-version 5 -target arm64-apple-macos14.0 \
  -module-cache-path "$ROOT/build/cache" \
  -emit-library -module-name QwenDiveNative \
  "$ROOT/macos/qt/"*.swift \
  -o "$RES/qt-deps/libQwenDiveNative.dylib"

echo "[4/6] Copying QwenDive client, macOS adapters, ONNX models & config..."
plutil -lint "$ROOT/macos/qt/Info.plist"
cp "$ROOT/macos/qt/Info.plist" "$BUNDLE/Contents/"
/usr/libexec/PlistBuddy -c "Set :CFBundleDisplayName QwenDive" "$BUNDLE/Contents/Info.plist" || true
/usr/libexec/PlistBuddy -c "Set :CFBundleName QwenDive" "$BUNDLE/Contents/Info.plist" || true
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString ${VERSION}" "$BUNDLE/Contents/Info.plist" || true
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion ${VERSION}" "$BUNDLE/Contents/Info.plist" || true

# Generate native macOS .icns icon from official master logo (matches Windows/Ubuntu/Android)
LOGO_SRC=""
if [[ -f "$ROOT/assets/qwendive_logo.png" ]]; then
  LOGO_SRC="$ROOT/assets/qwendive_logo.png"
elif [[ -f "$ROOT/assets/qwendive.ico" ]]; then
  LOGO_SRC="$ROOT/assets/qwendive.ico"
fi
if [[ -n "$LOGO_SRC" ]]; then
  ICONSET="$STAGE/QwenDive.iconset"
  mkdir -p "$ICONSET"
  "$BUNDLED_PY" - "$LOGO_SRC" "$ICONSET" <<'PY' || true
import sys
from pathlib import Path
from PIL import Image

src = Image.open(sys.argv[1]).convert("RGBA")
out = Path(sys.argv[2])
for sz in (16, 32, 128, 256, 512):
    src.resize((sz, sz), Image.Resampling.LANCZOS).save(out / f"icon_{sz}x{sz}.png")
    src.resize((sz * 2, sz * 2), Image.Resampling.LANCZOS).save(out / f"icon_{sz}x{sz}@2x.png")
PY
  if iconutil -c icns "$ICONSET" -o "$RES/QwenDive.icns" 2>/dev/null; then
    /usr/libexec/PlistBuddy -c "Add :CFBundleIconFile string QwenDive" "$BUNDLE/Contents/Info.plist" 2>/dev/null || \
      /usr/libexec/PlistBuddy -c "Set :CFBundleIconFile QwenDive" "$BUNDLE/Contents/Info.plist" || true
  fi
fi

cp "$ROOT/LICENSE" "$ROOT/assets/qwendive.svg" "$RES/"
[[ -f "$ROOT/assets/qwendive_logo.png" ]] && cp "$ROOT/assets/qwendive_logo.png" "$RES/assets/"
[[ -f "$ROOT/assets/qwendive.ico" ]] && cp "$ROOT/assets/qwendive.ico" "$RES/assets/"
cp "$ROOT/client/"*.py "$RES/client/"
cp "$ROOT/macos/runtime.py" "$RES/macos/"
cp "$ROOT/macos/qt/"*.py "$RES/macos/qt/"
cp "$MODELS_DIR/silero_vad.onnx" "$MODELS_DIR/3dspeaker_campplus.onnx" "$RES/client/models/"
cp "$MODELS_DIR/sense-voice-int8/model.int8.onnx" "$MODELS_DIR/sense-voice-int8/tokens.txt" "$RES/client/models/sense-voice-int8/"

TOK="${INVITE_CODE:-ENTER_YOUR_INVITE_CODE}"
cat > "$RES/.env" <<EOF
# QwenDive Beta macOS Client Configuration
QWENDIVE_SERVER=${SERVER_URL}
QWENDIVE_TOKEN=${TOK}
QWENDIVE_MAX_LANES=${MAX_LANES}
QWENDIVE_MODELS_DIR=./client/models
QWENDIVE_ASR_BACKEND=sherpa
QWENDIVE_VAD_BACKEND=silero
QWENDIVE_DEV_MODE=1
QWENDIVE_DEV_CAPTURE_MEDIA=0
QWENDIVE_SHOW_SCREEN_INTRO=0
QWENDIVE_AUTO_UPDATE=1
QWENDIVE_LANG=en
EOF
[[ -n "$CERT_SHA256" ]] && echo "QWENDIVE_CERT_SHA256=${CERT_SHA256}" >> "$RES/.env"

echo "[5/6] Compiling relocatable native launcher (Contents/MacOS/QwenDiveQt)..."
PY_INC="$RES/runtime/python/include/python${PY_SHORT}"
PY_LIB="$RES/runtime/python/lib"
xcrun clang -arch arm64 -mmacosx-version-min=14.0 \
  -I"$PY_INC" -L"$PY_LIB" \
  -Wl,-rpath,@executable_path/../Resources/runtime/python/lib \
  -lpython"${PY_SHORT}" \
  -DQWENDIVE_BUNDLED_PYTHON=1 \
  -DPY_VER="\"${PY_SHORT}\"" \
  "$ROOT/macos/qt/main.c" \
  -o "$BUNDLE/Contents/MacOS/QwenDiveQt"

SIGN_ID="${QWENDIVE_SIGN_ID:--}"
codesign --force --deep --sign "$SIGN_ID" --timestamp=none "$BUNDLE"
codesign --verify --strict "$BUNDLE"

echo "[6/6] Packaging DMG installer..."
DMG_SRC="$STAGE/dmg_root"
mkdir -p "$DMG_SRC"
cp -R "$BUNDLE" "$DMG_SRC/"
ln -s /Applications "$DMG_SRC/Applications"
cat > "$DMG_SRC/README_INSTALL.txt" <<'TXT'
QwenDive Beta for macOS (Apple Silicon / macOS 14+) — Quick Start
=================================================================
1. Drag QwenDive.app into the Applications folder.
2. On first launch, if macOS says the developer cannot be verified,
   right-click QwenDive.app -> Open, or run in Terminal:
     xattr -dr com.apple.quarantine /Applications/QwenDive.app
3. Paste your Beta invite code in the activation dialog (or click
   Advanced Settings to configure your own DashScope / OpenAI API key).
4. Grant Screen Recording, Microphone, and Accessibility permissions
   when prompted. User settings persist in ~/.qwendive/.env across updates.

中文说明：
1. 将左侧 QwenDive.app 拖入右侧 Applications（应用程序）文件夹。
2. 首次打开若提示「无法验证开发者」，右键 QwenDive.app -> 打开，或在终端执行：
     xattr -dr com.apple.quarantine /Applications/QwenDive.app
3. 首次启动会自动弹出体验码激活窗口，粘贴体验码点击验证即可（默认英文，可在顶部栏一键切换中文）。
4. 后续有新版时会自动后台下载 .dmg，拖动覆盖安装不会丢失已保存的体验码和配置。
TXT

OUT_DMG="$ROOT/dist/QwenDive-Beta-v${VERSION}-macOS-arm64${SUFFIX}.dmg"
rm -f "$OUT_DMG"
for attempt in 1 2 3; do
  if hdiutil create -volname "QwenDive Beta v${VERSION}" -srcfolder "$DMG_SRC" -ov -format UDZO "$OUT_DMG"; then
    break
  fi
  echo "[Warn] hdiutil create failed (attempt ${attempt}/3), retrying in 4s..."
  rm -f "$OUT_DMG"
  sleep 4
done
test -s "$OUT_DMG"
SIZE_MB="$(du -m "$OUT_DMG" | awk '{print $1}')"
echo "[DONE] macOS Beta DMG ready: $OUT_DMG (${SIZE_MB} MB)"
