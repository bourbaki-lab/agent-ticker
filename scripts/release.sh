#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${1:-1.0.0}"
ARCH="$(uname -m)"
DIST_DIR="$ROOT_DIR/dist"
RELEASE_DIR="$DIST_DIR/release"

mkdir -p "$RELEASE_DIR"

echo "==> Running unit test suite..."
(cd "$ROOT_DIR" && python3 -m unittest discover -s Tests -p "test_*.py")

echo "==> Building AgentTicker.app..."
bash "$ROOT_DIR/build.sh"

APP_PATH="$DIST_DIR/AgentTicker.app"
ZIP_PATH="$RELEASE_DIR/AgentTicker-v${VERSION}-macOS-${ARCH}.zip"
DMG_PATH="$RELEASE_DIR/AgentTicker-v${VERSION}-macOS-${ARCH}.dmg"

echo "==> Packaging ZIP: $ZIP_PATH"
rm -f "$ZIP_PATH"
ditto -c -k --norsrc --noextattr --keepParent "$APP_PATH" "$ZIP_PATH"

echo "==> Packaging DMG: $DMG_PATH"
DMG_STAGE="$(mktemp -d "${TMPDIR:-/tmp}/agentticker-dmg.XXXXXX")"
trap 'rm -rf "$DMG_STAGE"' EXIT
ditto --norsrc --noextattr "$APP_PATH" "$DMG_STAGE/AgentTicker.app"
ln -s /Applications "$DMG_STAGE/Applications"
rm -f "$DMG_PATH"
hdiutil create \
  -volname "Agent Ticker ${VERSION}" \
  -srcfolder "$DMG_STAGE" \
  -ov \
  -format UDZO \
  "$DMG_PATH" >/dev/null

echo "==> Generating SHA256SUMS.txt..."
(
  cd "$RELEASE_DIR"
  shasum -a 256 "$(basename "$ZIP_PATH")" "$(basename "$DMG_PATH")" > SHA256SUMS.txt
)

echo "Release artifacts ready:"
ls -lh "$ZIP_PATH" "$DMG_PATH" "$RELEASE_DIR/SHA256SUMS.txt"
