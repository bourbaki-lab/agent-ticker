# Agent Ticker

> A stock-exchange-style floating LED ticker bar for macOS that streams privacy-safe, single-line headlines of your local AI coding agents (**Antigravity**, **Claude Code**, **Codex**), **Mac system metrics**, and custom **webhook/CLI alerts** across any of your monitors.

[한국어 문서 (README.ko.md)](README.ko.md) · [Download v1.1.2 DMG](https://github.com/bourbaki-lab/agent-ticker/releases/tag/v1.1.2)

![Agent Ticker macOS Demo](docs/demo.webp)

<sub>35s real macOS usage capture — hover pause, Blind Mode, Settings & 4 themes, Apple On-Device Translation, and live Push API · Full 1080p 60fps MP4: [`docs/demo.mp4`](docs/demo.mp4)</sub>

---

## Why Agent Ticker?

When running multiple AI coding agents across terminals and IDEs, you want ambient, glanceable awareness without exposing full prompts, secrets, or sensitive paths on your screen. **Agent Ticker** pins a razor-sharp, 34px glowing ticker tape to the edge of your display(s) that compresses live agent activity into concise 28-character news headlines.

### Key Features

- **Native macOS Floating Panel (`NSPanel` + `WKWebView`)**: Always-on-top across Spaces and full-screen apps, never steals keyboard focus, zero external runtime dependencies.
- **Live Reasoning Stream (`💭` Mode — Default ON) + Apple On-Device Translation**: Goes beyond static `Working / Done` badges by streaming concise, privacy-filtered single-line reasoning updates (up to ~110 chars) from active sessions (Antigravity `thinking` & focus, Codex `reasoning.summary` & interim progress thoughts, Claude Code `thinking`, mid-turn narration, and tool descriptions). Toggleable anytime between **Live Reasoning** and **Compact Status**, with optional 100% offline **Apple On-Device Translation (`EN → KO`, macOS 15+)** built in — zero API keys, zero cloud requests.
- **Remaining Quota Ticker (`⚡ QUOTA`)**: Periodically scrolls remaining limits across **Antigravity** (`agy usage --json`, 5m cache), **Codex** (passive local JSONL `rate_limits`), and **Claude Code** (passive hook or 15m cached OAuth), color-coded green/amber/red (`<15%` alert).
- **Unified Desktop + CLI Tracking & One-Click Jump**: Automatically detects and distinguishes both Desktop app and terminal CLI sessions across Antigravity (`AGY` / `AGY CLI`), Claude Code (`CLAUDE` / `CLAUDE CLI`), and Codex (`CODEX` / `CODEX CLI`). Clicking a desktop session jumps straight to Codex (`codex://threads/<uuid>`), Claude (`claude://resume?session=<uuid>`), or Antigravity; clicking a CLI session focuses your active terminal (`Ghostty`, `cmux`, `iTerm`, `Warp`, `WezTerm`, `Alacritty`, `Kitty`, `Terminal`) first.
- **Privacy Firewall (Always On)**: Automatically redacts API keys (`sk-`, `sk_live_`, `ghp_`, `AIza`, `AKIA`, `xox*`), JWTs, PEM private keys, bearer tokens, emails, IPs, URLs, Korean RRNs, phone numbers, HTML tags, and file paths (including macOS paths with spaces) before text ever reaches the UI.
- **Instant Blind Mode (`⌃⌥⌘B`)**: One keypress (or clicking the left `LIVE` badge) anonymizes all project and session names into neutral placeholders (`Session #1 active`, `Codex 3 workers active`, `CPU 42% · RAM 68%`) for screen sharing, streaming, or office desks.
- **Interactive Multi-Monitor Settings Window**: Renders a scaled mini-map of all connected displays in their real physical layout — click any display to move the ticker, or switch to **Multi-Display** mode to run across multiple monitors simultaneously.
- **4 Switchable Exchange Themes**:
  - **D+ High-Contrast Slim Amber** *(Default)* — crisp warm amber LED typography + subtle scanlines
  - **A. Exchange LED Dot Matrix** — dot-matrix pitch + vivid neon bloom + specular glint sweep
  - **B. Bloomberg Breaking Bar** — pinned amber `LIVE` anchor + broadcast sans-serif
  - **C. macOS Glass Neon Dock** — translucent floating pill + twinkling separators
- **Bilingual UI (Auto EN / KO)**: Automatically matches macOS system language, or switch live between **English** and **한국어** in Settings / Menu Bar.
- **Zero-Jump Smooth Scrolling**: Continuous `requestAnimationFrame` scroll engine with gentle ease-out braking on hover, in-place DOM updates (no stutter on 3s refresh), and click-to-jump to the active agent app.
- **Built-in Local Push & Webhook API**: Push headlines from any script, CI job, or automation via CLI (`agent-ticker push`) or localhost-only HTTP (`POST http://127.0.0.1:18745/api/push`) with strict `Host`/`Origin` CSRF/DNS-rebinding protection and parent-PID auto-exit.

---

## Quick Start

### Requirements
- macOS 13.0+ (Apple Silicon or Intel)
- Xcode Command Line Tools (`xcrun swiftc`)
- Python 3 (built-in or Homebrew)

### Build & Run
```bash
git clone https://github.com/bourbaki-lab/agent-ticker.git
cd agent-ticker
bash build.sh
open dist/AgentTicker.app
```

> **Note for `.dmg` / `.zip` downloads**: Pre-built releases are ad-hoc signed. If macOS Gatekeeper warns on first launch, right-click `AgentTicker.app` → **Open** (or run `xattr -cr /Applications/AgentTicker.app`), or build directly from source with `bash build.sh`.
>
> **Note on macOS Keychain prompt (Claude Quota)**: Because releases and local builds are ad-hoc signed, enabling the optional **Remaining Quota** source may trigger a one-time macOS Keychain prompt when reading Claude Code's OAuth credentials (`Claude Code-credentials`) via `/usr/bin/security` (or after rebuilding the app). Click **Allow** if you want Claude remaining `%`, disable **Remaining Quota** in Settings, or provide passive hook data in `~/.agent-ticker/claude-quota.json`.

A CLI helper is automatically installed to `~/.local/bin/agent-ticker`:
```bash
agent-ticker open        # Launch the floating ticker
agent-ticker settings    # Open visual multi-monitor Settings window
agent-ticker status      # Print live redacted feed JSON
agent-ticker restart     # Restart the app
agent-ticker stop        # Quit cleanly
agent-ticker push --tag BUILD --tone green "Release build passed all checks"
```

---

## Global Shortcuts & Interactions

| Shortcut / Action | Behavior |
|---|---|
| `⌃⌥⌘B` or click left `LIVE` badge | Toggle **Blind Mode** (instant privacy shield) |
| `⌃⌥⌘H` | Show / Hide ticker bar |
| `⌃⌥⌘T` | Toggle **Click-Through Mode** (mouse passes through to apps below) |
| Hover over ticker | Smooth ease-out pause (`⏸ PAUSED`) |
| Click a headline | Activate the corresponding app (`Antigravity`, `Claude`, `ChatGPT`, `Activity Monitor`, or `http/https` URL) |
| Click `⚙` on right edge / Right-click bar | Open Settings window or quick menu |

---

## Data Sources

| Source | Where It Reads | What It Shows |
|---|---|---|
| **Antigravity** | `$ANTIGRAVITY_APP_DATA_DIR/brain` (`~/.gemini/antigravity/brain`) + `$ANTIGRAVITY_CLI_DATA_DIR/brain` (`~/.gemini/antigravity-cli/brain`) | Both Desktop (`AGY`) & `agy` CLI (`AGY CLI`) — active step, live reasoning, tool phase |
| **Claude Code** | `$CLAUDE_CONFIG_DIR/projects` or `~/.claude/projects/*/*.jsonl` (+ `~/.claude-accounts/*/projects`) | Both Desktop (`CLAUDE`) & terminal CLI (`CLAUDE CLI`) — title, live reasoning & tool phase |
| **Codex** | `$CODEX_HOME/sessions` or `~/.codex/sessions/YYYY/MM/DD/*.jsonl` | Both Desktop (`CODEX`) & CLI (`CODEX CLI`) — workspace grouping (`×N`), live reasoning, completion/abort |
| **Remaining Quota** | Local Codex JSONL + `agy usage --json` (5m cache) + Claude hook / 15m OAuth | Remaining `%` across Antigravity, Codex, and Claude (toggleable) |
| **Local Mac** | Native `ps`, `vm_stat`, `sysctl`, `pmset` | Instant CPU %, RAM %, battery % (on MacBooks), and Apple Silicon/CPU chip |
| **Custom Push** | `~/.agent-ticker/custom.json` & `127.0.0.1:18745/api/push` | Any custom breaking headline with TTL expiration |

---

## Custom Push / Webhook API

When Agent Ticker is running, a strictly localhost-only HTTP server listens on `127.0.0.1:18745` (cross-origin browser requests and non-localhost `Host` headers are rejected with `403`, payloads > 16 KB return `413`, and the daemon auto-exits when the app terminates).

```bash
curl -sS -X POST http://127.0.0.1:18745/api/push \
  -H "Content-Type: application/json" \
  -d '{
    "id": "deploy-42",
    "tag": "DEPLOY",
    "title": "Production rollout healthy (0 errors)",
    "meta": "just now",
    "tone": "green",
    "blindTitle": "Deployment job complete",
    "ttlSeconds": 1800
  }'
```

Supported `tone` values: `amber`, `green`, `cyan`, `red`, `gold` (use `"state": "APPROVAL"` for sparkling approval-waiting highlights; optional real-time Claude/Codex `PermissionRequest` hooks can be toggled in Settings or via `agent-ticker hooks install`).

---

## Testing & Release Packaging

```bash
# Run full unit & regression test suite
python3 -m unittest discover -s Tests -p "test_*.py"

# Strict Swift compiler check (zero warnings)
xcrun swiftc -swift-version 5 -O -warnings-as-errors \
  -target "$(uname -m)-apple-macosx13.0" \
  -framework AppKit -framework WebKit -framework Carbon \
  -framework ApplicationServices \
  -Xlinker -weak_framework -Xlinker SwiftUI \
  -Xlinker -weak_framework -Xlinker Translation \
  Sources/*.swift -o /tmp/agent-ticker-check && rm -f /tmp/agent-ticker-check

# Build macOS DMG + ZIP + SHA256SUMS.txt
bash scripts/release.sh 1.1.0
```

---

## Security & Privacy Architecture

See [SECURITY.md](SECURITY.md) for the full threat model (redaction pipeline, blind-mode non-fallback guarantee, URL scheme allowlist, `0o600` atomic writes, and localhost DNS-rebinding defenses).

## License

[MIT](LICENSE)
