#!/usr/bin/env bash
# Build self-contained Ubuntu x64 (X11) Beta Client packages (.deb + portable .tar.gz) for QwenDive.
#
# Built directly on top of `client/linux_x11.py` + `client/start_qwendive_ubuntu.sh`,
# bundling a relocatable standalone Python 3.11 runtime + client wheels + ONNX edge models + `.env`
# + desktop application menu entry (`qwendive.desktop`) so Ubuntu users install via `sudo apt install ./qwendive-beta_*.deb`
# or unpack `.tar.gz` and run `./install.sh` — zero Conda/pip setup needed!
#
# Usage (run on Ubuntu x86_64 or GitHub Actions `ubuntu-22.04`):
#   bash scripts/build_beta_ubuntu.sh --server wss://YOUR_HOST:8151/ws/skydive-native
#   bash scripts/build_beta_ubuntu.sh --server wss://YOUR_HOST:8151/ws/skydive-native \
#       --invite-code qd-beta-alice-xxxx --label alice
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SERVER_URL=""
INVITE_CODE=""
LABEL=""
MAX_LANES=8
MODELS_DIR="${QWENDIVE_MODELS_DIR:-$ROOT/client/models}"
VERSION="0.7.3"
PY_TAG="20240814"
PY_VER="3.11.9"
PIP_INDEX_URL=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --server) SERVER_URL="$2"; shift 2 ;;
    --invite-code) INVITE_CODE="$2"; shift 2 ;;
    --label) LABEL="$2"; shift 2 ;;
    --max-lanes) MAX_LANES="$2"; shift 2 ;;
    --models-dir) MODELS_DIR="$2"; shift 2 ;;
    --version) VERSION="$2"; shift 2 ;;
    --pip-index-url) PIP_INDEX_URL="$2"; shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "$SERVER_URL" ]]; then
  echo "Usage: bash scripts/build_beta_ubuntu.sh --server wss://YOUR_HOST:8151/ws/skydive-native" >&2
  exit 2
fi
if [[ "$(uname -s)" != "Linux" || "$(uname -m)" != "x86_64" ]]; then
  echo "[Error] Ubuntu Beta builder must run on Linux x86_64." >&2
  exit 1
fi

for f in silero_vad.onnx 3dspeaker_campplus.onnx sense-voice-int8/tokens.txt sense-voice-int8/model.int8.onnx; do
  if [[ ! -s "$MODELS_DIR/$f" ]]; then
    echo "[Error] Missing ONNX model: $MODELS_DIR/$f (run python3 scripts/download_models.py first)" >&2
    exit 1
  fi
done

CACHE_DIR="$ROOT/build/beta_cache/ubuntu"
mkdir -p "$CACHE_DIR" "$ROOT/dist"

PBS_ARCHIVE="cpython-${PY_VER}+${PY_TAG}-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/${PBS_ARCHIVE}"
if [[ ! -s "$CACHE_DIR/$PBS_ARCHIVE" ]]; then
  echo "[Download] Relocatable Python ($PBS_ARCHIVE)..."
  curl -fL --retry 3 "$PBS_URL" -o "$CACHE_DIR/$PBS_ARCHIVE.part"
  mv "$CACHE_DIR/$PBS_ARCHIVE.part" "$CACHE_DIR/$PBS_ARCHIVE"
fi

STAGE="$(mktemp -d "$ROOT/build/ubuntu-beta-stage.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT

SUFFIX=""
[[ -n "$LABEL" ]] && SUFFIX="-${LABEL}"
APP_DIR="$STAGE/QwenDive-Beta-Ubuntu-x64${SUFFIX}"
mkdir -p "$APP_DIR"/{runtime,bin,client/models/sense-voice-int8,assets}

echo "[1/5] Extracting standalone Python runtime..."
tar -xzf "$CACHE_DIR/$PBS_ARCHIVE" -C "$APP_DIR/runtime"
BUNDLED_PY="$APP_DIR/runtime/python/bin/python3"
"$BUNDLED_PY" -s -m pip install --upgrade pip >/dev/null

PIP_ARGS=(
  -s -m pip install --cache-dir "$CACHE_DIR/pip"
  "PyQt5>=5.15.7"
  "websockets>=12.0"
  "sounddevice>=0.4.6"
  "numpy>=1.24.0,<2.3"
  "Pillow>=10.0.0"
  "sherpa-onnx>=1.10.0"
  "mss>=9.0.0"
  "python-xlib>=0.33"
)
[[ -n "$PIP_INDEX_URL" ]] && PIP_ARGS+=(-i "$PIP_INDEX_URL")
echo "[2/5] Installing Ubuntu X11 client wheels into bundled Python..."
"$BUNDLED_PY" "${PIP_ARGS[@]}"

rm -rf "$APP_DIR/runtime/python/lib/python3.11/site-packages/PyQt5/Qt5/translations" \
       "$APP_DIR/runtime/python/lib/python3.11/site-packages/PyQt5/Qt5/qml" || true

echo "[3/5] Copying QwenDive client, ONNX models & launchers..."
for f in "$ROOT/client/"*.py "$ROOT/client/start_qwendive_ubuntu.sh"; do
  [[ -f "$f" ]] || continue
  base="$(basename "$f")"
  [[ "$base" == "mac_desktop.py" || "$base" == "win_ocr.py" ]] && continue
  cp "$f" "$APP_DIR/client/"
done
chmod +x "$APP_DIR/client/start_qwendive_ubuntu.sh" || true
cp "$MODELS_DIR/silero_vad.onnx" "$MODELS_DIR/3dspeaker_campplus.onnx" "$APP_DIR/client/models/"
cp "$MODELS_DIR/sense-voice-int8/model.int8.onnx" "$MODELS_DIR/sense-voice-int8/tokens.txt" "$APP_DIR/client/models/sense-voice-int8/"
cp "$ROOT/assets/qwendive.svg" "$APP_DIR/assets/"
[[ -f "$ROOT/assets/qwendive_logo.png" ]] && cp "$ROOT/assets/qwendive_logo.png" "$APP_DIR/assets/"
[[ -f "$ROOT/assets/qwendive.ico" ]] && cp "$ROOT/assets/qwendive.ico" "$APP_DIR/assets/"
cp "$ROOT/LICENSE" "$ROOT/.env.example" "$APP_DIR/"

TOK="${INVITE_CODE:-ENTER_YOUR_INVITE_CODE}"
cat > "$APP_DIR/.env" <<EOF
# QwenDive Beta Ubuntu X11 Client Configuration
QWENDIVE_SERVER=${SERVER_URL}
QWENDIVE_TOKEN=${TOK}
QWENDIVE_MAX_LANES=${MAX_LANES}
QWENDIVE_MODELS_DIR=./client/models
QWENDIVE_ASR_BACKEND=sherpa
QWENDIVE_VAD_BACKEND=silero
QWENDIVE_DEV_MODE=1
QWENDIVE_DEV_CAPTURE_MEDIA=1
QWENDIVE_SHOW_SCREEN_INTRO=0
QWENDIVE_AUTO_UPDATE=1
QWENDIVE_LANG=en
EOF

cat > "$APP_DIR/bin/qwendive" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONUTF8=1
export PYTHONNOUSERSITE=1
export PYTHONPATH="${APP_DIR}:${APP_DIR}/client"
exec "${APP_DIR}/runtime/python/bin/python3" -s "${APP_DIR}/client/qwendive_app.py" "$@"
SH
chmod +x "$APP_DIR/bin/qwendive"

cat > "$APP_DIR/bin/qwendive-settings" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONUTF8=1
export PYTHONNOUSERSITE=1
export PYTHONPATH="${APP_DIR}:${APP_DIR}/client"
exec "${APP_DIR}/runtime/python/bin/python3" -s "${APP_DIR}/client/settings_ui.py" "$@"
SH
chmod +x "$APP_DIR/bin/qwendive-settings"

cat > "$APP_DIR/install.sh" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="${HOME}/.local/share/qwendive"
mkdir -p "${HOME}/.local/bin" "${HOME}/.local/share/applications" "${HOME}/.local/share/icons/hicolor/512x512/apps"
rm -rf "${TARGET_DIR}"
cp -a "${SRC_DIR}" "${TARGET_DIR}"
ln -sf "${TARGET_DIR}/bin/qwendive" "${HOME}/.local/bin/qwendive"
ln -sf "${TARGET_DIR}/bin/qwendive-settings" "${HOME}/.local/bin/qwendive-settings"
if [[ -f "${TARGET_DIR}/assets/qwendive_logo.png" ]]; then
  cp "${TARGET_DIR}/assets/qwendive_logo.png" "${HOME}/.local/share/icons/hicolor/512x512/apps/qwendive.png"
  rm -f "${HOME}/.local/share/icons/hicolor/scalable/apps/qwendive.svg"
else
  mkdir -p "${HOME}/.local/share/icons/hicolor/scalable/apps"
  cp "${TARGET_DIR}/assets/qwendive.svg" "${HOME}/.local/share/icons/hicolor/scalable/apps/qwendive.svg"
fi
cat > "${HOME}/.local/share/applications/qwendive.desktop" <<DESK
[Desktop Entry]
Name=QwenDive
Comment=QwenDive Full-Duplex Voice Desktop Assistant
Exec=${TARGET_DIR}/bin/qwendive
Icon=qwendive
Terminal=false
Type=Application
Categories=Utility;Accessibility;
DESK
echo "[OK] 已安装到 ${TARGET_DIR}！请从应用菜单打开「QwenDive 体验版」，或终端运行 ~/.local/bin/qwendive"
echo "     若缺少系统工具，请运行：sudo apt install -y ffmpeg xdotool xclip libportaudio2 libxcb-xinerama0"
SH
chmod +x "$APP_DIR/install.sh"

echo "[4/5] Packaging portable .tar.gz..."
OUT_TGZ="$ROOT/dist/QwenDive-Beta-Ubuntu-x64${SUFFIX}.tar.gz"
tar -czf "$OUT_TGZ" -C "$STAGE" "$(basename "$APP_DIR")"
echo "[DONE] Ubuntu portable tar.gz ready: $OUT_TGZ ($(du -m "$OUT_TGZ" | awk '{print $1}') MB)"

if command -v dpkg-deb >/dev/null 2>&1; then
  echo "[5/5] Building .deb installer package..."
  DEB_ROOT="$STAGE/deb_pkg"
  mkdir -p "$DEB_ROOT/DEBIAN" "$DEB_ROOT/opt/qwendive" "$DEB_ROOT/usr/local/bin" \
           "$DEB_ROOT/usr/share/applications" "$DEB_ROOT/usr/share/icons/hicolor/512x512/apps"
  cp -a "$APP_DIR/." "$DEB_ROOT/opt/qwendive/"
  ln -sf "/opt/qwendive/bin/qwendive" "$DEB_ROOT/usr/local/bin/qwendive"
  ln -sf "/opt/qwendive/bin/qwendive-settings" "$DEB_ROOT/usr/local/bin/qwendive-settings"
  if [[ -f "$APP_DIR/assets/qwendive_logo.png" ]]; then
    cp "$APP_DIR/assets/qwendive_logo.png" "$DEB_ROOT/usr/share/icons/hicolor/512x512/apps/qwendive.png"
  else
    mkdir -p "$DEB_ROOT/usr/share/icons/hicolor/scalable/apps"
    cp "$APP_DIR/assets/qwendive.svg" "$DEB_ROOT/usr/share/icons/hicolor/scalable/apps/qwendive.svg"
  fi
  cat > "$DEB_ROOT/usr/share/applications/qwendive.desktop" <<'DESK'
[Desktop Entry]
Name=QwenDive
Comment=QwenDive Full-Duplex Voice Desktop Assistant
Exec=/opt/qwendive/bin/qwendive
Icon=qwendive
Terminal=false
Type=Application
Categories=Utility;Accessibility;
DESK
  cat > "$DEB_ROOT/DEBIAN/control" <<CTRL
Package: qwendive-beta
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: amd64
Depends: ffmpeg, xdotool, xclip, libportaudio2, libxcb-xinerama0
Maintainer: QwenDive Maintainers <noreply@github.com>
Description: QwenDive (千跃) Full-Duplex Voice Desktop Agent (Beta Client)
 Self-contained Ubuntu X11 client with bundled Python 3.11 runtime and edge ONNX ASR/VAD models.
CTRL
  OUT_DEB="$ROOT/dist/qwendive-beta_${VERSION}_amd64${SUFFIX}.deb"
  dpkg-deb --build --root-owner-group "$DEB_ROOT" "$OUT_DEB"
  echo "[DONE] Ubuntu .deb ready: $OUT_DEB ($(du -m "$OUT_DEB" | awk '{print $1}') MB)"
else
  echo "[Skip] dpkg-deb not installed; produced portable .tar.gz only."
fi
