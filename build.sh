#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
DIST_DIR="$ROOT_DIR/dist"
APP_BUNDLE="$DIST_DIR/AgentTicker.app"
ARCH="$(uname -m)"

mkdir -p "$DIST_DIR"
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/agentticker-build.XXXXXX")"
PUBLISH_DIR=""
trap 'rm -rf "$STAGE" ${PUBLISH_DIR:+"$PUBLISH_DIR"}' EXIT

BUNDLE="$STAGE/AgentTicker.app"
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources"

# Exclude macOS AppleDouble metadata files (._*.swift) on external volumes
SWIFT_FILES=()
for f in "$ROOT_DIR"/Sources/*.swift; do
  base="$(basename "$f")"
  case "$base" in
    ._*) continue ;;
  esac
  SWIFT_FILES+=("$f")
done

echo "[1/4] Compiling Swift sources ($ARCH)..."
xcrun swiftc \
  -swift-version 5 \
  -O \
  -file-prefix-map "$ROOT_DIR=." \
  -target "$ARCH-apple-macosx13.0" \
  -framework AppKit \
  -framework WebKit \
  -framework Carbon \
  -framework ApplicationServices \
  -Xlinker -weak_framework -Xlinker SwiftUI \
  -Xlinker -weak_framework -Xlinker Translation \
  "${SWIFT_FILES[@]}" \
  -o "$BUNDLE/Contents/MacOS/AgentTicker"

echo "[2/4] Bundling Info.plist and Resources..."
cp "$ROOT_DIR/Resources/Info.plist" "$BUNDLE/Contents/Info.plist"
cp "$ROOT_DIR/Resources/ticker.html" "$BUNDLE/Contents/Resources/ticker.html"
cp "$ROOT_DIR/Resources/settings.html" "$BUNDLE/Contents/Resources/settings.html"
cp "$ROOT_DIR/Resources/collector.py" "$BUNDLE/Contents/Resources/collector.py"
if [[ -f "$ROOT_DIR/Resources/AppIcon.icns" ]]; then
  cp "$ROOT_DIR/Resources/AppIcon.icns" "$BUNDLE/Contents/Resources/AppIcon.icns"
fi
chmod +x "$BUNDLE/Contents/Resources/collector.py"

echo "[3/4] Codesigning bundle..."
SIGN_ID="${AGENT_TICKER_SIGN_IDENTITY:--}"
codesign --force --timestamp=none --sign "$SIGN_ID" "$BUNDLE"
PUBLISH_DIR="$(mktemp -d "$DIST_DIR/.publish.XXXXXX")"
REPLACEMENT="$PUBLISH_DIR/AgentTicker.app"
codesign --verify --strict --deep "$BUNDLE"

ditto --norsrc --noextattr "$BUNDLE" "$REPLACEMENT"
# Atomic swap on destination volume so a failed copy never deletes an existing working app
xcrun swift - "$REPLACEMENT" "$APP_BUNDLE" <<'SWIFT'
import Darwin

let source = CommandLine.arguments[1]
let destination = CommandLine.arguments[2]
if renamex_np(source, destination, UInt32(RENAME_SWAP)) != 0 {
    if errno != ENOENT || rename(source, destination) != 0 {
        perror("Publishing AgentTicker.app")
        exit(1)
    }
}
SWIFT

echo "[4/4] Installing CLI helper ~/.local/bin/agent-ticker..."
mkdir -p "$HOME/.local/bin"
{
  printf '#!/bin/bash\nset -euo pipefail\nAPP_DEFAULT=%q\n' "$APP_BUNDLE"
  cat <<'EOF'
if [[ -n "${AGENT_TICKER_APP:-}" && -d "$AGENT_TICKER_APP" ]]; then
  APP="$AGENT_TICKER_APP"
elif [[ -d "/Applications/AgentTicker.app" ]]; then
  APP="/Applications/AgentTicker.app"
elif [[ -d "$HOME/Applications/AgentTicker.app" ]]; then
  APP="$HOME/Applications/AgentTicker.app"
elif [[ -d "$APP_DEFAULT" ]]; then
  APP="$APP_DEFAULT"
else
  echo "AgentTicker.app not found in /Applications, ~/Applications, or $APP_DEFAULT" >&2
  exit 1
fi
COLLECTOR="$APP/Contents/Resources/collector.py"

case "${1:-open}" in
  open|start)
    open -a "$APP"
    ;;
  settings)
    open -n -a "$APP" --args --settings
    ;;
  stop|quit)
    osascript -e 'tell application id "io.github.agentticker.app" to quit' 2>/dev/null || pkill -x AgentTicker || true
    ;;
  restart)
    osascript -e 'tell application id "io.github.agentticker.app" to quit' 2>/dev/null || pkill -x AgentTicker || true
    sleep 0.4
    open -a "$APP"
    ;;
  push)
    shift
    TAG="NEWS"
    TONE="amber"
    STATE="INFO"
    TTL="1800"
    MSG_PARTS=()
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --tag)
          TAG="${2:?missing value for --tag}"
          shift 2
          ;;
        --tone)
          TONE="${2:?missing value for --tone}"
          shift 2
          ;;
        --state)
          STATE="${2:?missing value for --state}"
          shift 2
          ;;
        --ttl)
          TTL="${2:?missing value for --ttl}"
          shift 2
          ;;
        --)
          shift
          MSG_PARTS+=("$@")
          break
          ;;
        *)
          MSG_PARTS+=("$1")
          shift
          ;;
      esac
    done
    if [[ ${#MSG_PARTS[@]} -eq 0 ]]; then
      echo "Usage: agent-ticker push [--tag TAG] [--tone amber|green|cyan|red|gold] [--state INFO|RUN|APPROVAL|DONE|WARN|ERR] [--ttl SEC] <headline>" >&2
      exit 1
    fi
    MSG="${MSG_PARTS[*]}"
    python3 "$COLLECTOR" --push "$MSG" --tag "$TAG" --tone "$TONE" --state "$STATE" --ttl "$TTL"
    ;;
  hook)
    python3 "$COLLECTOR" --hook "${2:-claude}"
    ;;
  hooks)
    python3 "$COLLECTOR" --hooks-action "${2:-status}" | python3 -m json.tool
    ;;
  status|feed)
    python3 "$COLLECTOR" --once | python3 -m json.tool
    ;;
  *)
    echo "Usage: agent-ticker [open|settings|stop|restart|status|hooks <status|install|uninstall>|push [--tag TAG] [--tone TONE] [--state STATE] [--ttl SEC] <headline>]"
    exit 1
    ;;
esac
EOF
} > "$HOME/.local/bin/agent-ticker"
chmod +x "$HOME/.local/bin/agent-ticker"

echo "Built: $APP_BUNDLE"
