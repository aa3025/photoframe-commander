#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
BUILD_DIR="$ROOT_DIR/build"
STAGE_DIR="$BUILD_DIR/frame-commander"

INSTALL_SHARE="$HOME/.local/share/frame-commander"
INSTALL_BIN="$HOME/.local/bin"
INSTALL_ICONS="$HOME/.local/share/icons/hicolor"
INSTALL_APPS="$HOME/.local/share/applications"

if [[ "${1:-}" == "--install-adb" ]]; then
  echo "Downloading Google Android Platform-Tools (adb) for Linux x86_64..."
  mkdir -p "$HOME/.local/share" "$INSTALL_BIN"
  TMP_ZIP="$(mktemp /tmp/platform-tools-XXXXXX.zip)"
  curl -fsSL "https://dl.google.com/android/repository/platform-tools-latest-linux.zip" -o "$TMP_ZIP"
  rm -rf "$HOME/.local/share/platform-tools"
  unzip -qo "$TMP_ZIP" -d "$HOME/.local/share"
  rm -f "$TMP_ZIP"
  ln -sf "$HOME/.local/share/platform-tools/adb" "$INSTALL_BIN/adb"
  echo "  Installed adb to $INSTALL_BIN/adb"
fi

echo "Checking Linux runtime dependencies..."
python3 - <<'PY'
import sys
try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Gtk, GdkPixbuf  # noqa: F401
except Exception as exc:
    print(f"ERROR: Python GTK 4 bindings (PyGObject / gtk4) are required: {exc}", file=sys.stderr)
    sys.exit(1)
try:
    import cairo  # noqa: F401
except Exception as exc:
    print(f"ERROR: pycairo is required to generate app icons: {exc}", file=sys.stderr)
    sys.exit(1)
print("  Python 3 + GTK 4 + GdkPixbuf + pycairo: OK")
PY

if command -v adb >/dev/null 2>&1; then
  echo "  adb: OK ($(command -v adb))"
elif [ -x "$HOME/.local/bin/adb" ]; then
  echo "  adb: OK ($HOME/.local/bin/adb)"
else
  echo "  WARNING: 'adb' not found in PATH."
  echo "           Install via distro package (Fedora: 'sudo dnf install android-tools',"
  echo "           Ubuntu/Debian: 'sudo apt install adb', Arch: 'sudo pacman -S android-tools'),"
  echo "           or run './build.sh --install-adb' to install Google's official Linux Platform-Tools."
fi

if command -v ffmpeg >/dev/null 2>&1; then
  echo "  ffmpeg: OK ($(command -v ffmpeg))"
else
  echo "  NOTE: 'ffmpeg' not found (optional; needed for H.264 video transcoding and HEIC/WebP preview/conversion)."
fi

echo "Staging FrameCommander..."
rm -rf "$BUILD_DIR"
mkdir -p "$STAGE_DIR"
cp -R "$ROOT_DIR/frame_commander" "$STAGE_DIR/frame_commander"
find "$STAGE_DIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
cp "$ROOT_DIR/frame-commander" "$STAGE_DIR/frame-commander"
chmod +x "$STAGE_DIR/frame-commander"

echo "Generating hicolor PNG app icons..."
python3 "$ROOT_DIR/make_icon.py" "$STAGE_DIR/icons/hicolor"

echo "Installing to $INSTALL_SHARE..."
rm -rf "$INSTALL_SHARE"
mkdir -p "$INSTALL_SHARE" "$INSTALL_BIN" "$INSTALL_ICONS" "$INSTALL_APPS"
cp -R "$STAGE_DIR/frame_commander" "$INSTALL_SHARE/"
cp -R "$STAGE_DIR/icons" "$INSTALL_SHARE/"
cp "$STAGE_DIR/frame-commander" "$INSTALL_SHARE/frame-commander"
chmod +x "$INSTALL_SHARE/frame-commander"

ln -sf "$INSTALL_SHARE/frame-commander" "$INSTALL_BIN/frame-commander"

echo "Installing desktop icons and launcher..."
cp -R "$STAGE_DIR/icons/hicolor/"* "$INSTALL_ICONS/"

cat > "$INSTALL_APPS/frame-commander.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=FrameCommander
GenericName=Photo Frame File Manager
Comment=Total Commander-style dual-pane file manager for Android digital photo frames (USB & Wi-Fi ADB)
Exec=$INSTALL_BIN/frame-commander
Icon=frame-commander
Terminal=false
Categories=Utility;FileTools;FileManager;Graphics;
StartupWMClass=frame-commander
EOF

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$INSTALL_ICONS" >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$INSTALL_APPS" >/dev/null 2>&1 || true
fi

# Don't leave a second copy of the app inside the repo
rm -rf "$BUILD_DIR"

echo ""
echo "Done! Installed FrameCommander for Linux x86_64:"
echo "  Executable:   $INSTALL_BIN/frame-commander"
echo "  App files:    $INSTALL_SHARE"
echo "  Desktop file: $INSTALL_APPS/frame-commander.desktop"
echo ""
echo "Run with: frame-commander  (or ./frame-commander directly from this repo)"
