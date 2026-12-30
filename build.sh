#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
BUILD_DIR="$ROOT_DIR/build"
APP_BUNDLE="$BUILD_DIR/FrameCommander.app"
INSTALL_APP="$HOME/Applications/FrameCommander.app"

rm -rf "$BUILD_DIR"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"

ARCH="$(uname -m)"
echo "Compiling FrameCommander ($ARCH)..."
swiftc \
  -O \
  -target "${ARCH}-apple-macos12.0" \
  -framework Cocoa \
  -framework CoreImage \
  -framework ImageIO \
  -framework AVFoundation \
  -framework CoreMedia \
  -framework UniformTypeIdentifiers \
  "$ROOT_DIR/Sources/Models.swift" \
  "$ROOT_DIR/Sources/ImageResizer.swift" \
  "$ROOT_DIR/Sources/VideoTranscoder.swift" \
  "$ROOT_DIR/Sources/ADBClient.swift" \
  "$ROOT_DIR/Sources/PreviewPanelViewController.swift" \
  "$ROOT_DIR/Sources/FilePaneViewController.swift" \
  "$ROOT_DIR/Sources/MainWindowController.swift" \
  "$ROOT_DIR/Sources/main.swift" \
  -o "$APP_BUNDLE/Contents/MacOS/FrameCommander"

echo "Generating AppIcon.icns..."
ICONSET="$BUILD_DIR/AppIcon.iconset"
swift "$ROOT_DIR/make_icon.swift" "$ICONSET"
iconutil -c icns "$ICONSET" -o "$APP_BUNDLE/Contents/Resources/AppIcon.icns"
rm -rf "$ICONSET"

cp "$ROOT_DIR/Info.plist" "$APP_BUNDLE/Contents/Info.plist"

echo "Ad-hoc signing app bundle..."
codesign --force --deep --sign - "$APP_BUNDLE" >/dev/null 2>&1 || true

echo "Installing to $INSTALL_APP..."
mkdir -p "$HOME/Applications"
rm -rf "$INSTALL_APP"
cp -R "$APP_BUNDLE" "$INSTALL_APP"

echo "Done! Installed at: $INSTALL_APP"
