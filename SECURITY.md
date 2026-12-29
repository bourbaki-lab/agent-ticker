# Security Policy

## Privacy & Security Guarantees

Agent Ticker is designed with **local-first privacy** and zero telemetry:

- Core monitoring (Antigravity, Claude Code, Codex, Local Mac, Custom Push) and **Apple On-Device Translation** (`macOS 15+`, weak-linked `Translation.framework`) perform **zero external network calls**.
- The optional **Remaining Quota** source reads Codex quotas passively from local JSONL files, caches official `agy usage --json` locally for 5 minutes, and reads Claude quota either from a passive local hook file (`~/.agent-ticker/claude-quota.json`) or via a 15-minute cached query to `https://api.anthropic.com/api/oauth/usage` using Claude Code's local macOS Keychain entry (the token is held strictly in memory for that single request and is never logged, written to cache, or exposed to the UI; disabling `Quota` in Settings restores 100% offline operation).

1. **Redaction Firewall (`Resources/collector.py`)**:
   - File paths (including macOS paths containing spaces), API keys (`sk-`, `sk_live_`, `ghp_`, `AIza`, `AKIA`, `xox*`), PEM private keys, JWTs, Bearer tokens, credentials, emails, IP addresses, URLs, and HTML tags are stripped before headline compression.
2. **Blind Mode Non-Fallback Guarantee**:
   - When Blind Mode is enabled, `ticker.html` strictly renders anonymized `blindTitle` / `blindMeta` placeholders and never falls back to raw `title` or `meta`.
   - `Config.swift` decodes each preference independently so a malformed field in `config.json` never resets `blindMode: true`.
3. **Localhost-Only Push API (`127.0.0.1:18745`)**:
   - Binds strictly to `127.0.0.1`, sets a 5-second per-connection socket timeout, sets no wildcard CORS header, rejects any request with an `Origin` header (`403`), rejects non-localhost `Host` headers (`403`, blocking DNS rebinding), caps payloads at 16 KB (`413`), writes `~/.agent-ticker/config.json`, `~/.agent-ticker/custom.json`, and `~/.agent-ticker/quota-cache.json` atomically with `0o600` permissions (`0o700` directory, `fcntl.flock` on shared collector files), and monitors `--parent-pid` so no orphan server remains after app exit.
4. **Action Allowlist & Strict UUID Session Deep-Linking (`Sources/AppDelegate.swift`)**:
   - External URL actions strictly allow `http://` and `https://` schemes only.
   - Session deep-links (`codex://threads/<uuid>`, `claude://resume?session=<uuid>`) are constructed exclusively from validated 36-character UUIDs inside `type == "session"` actions, blocking arbitrary query/prompt injection.
   - App actions reject path traversal characters (`..`, `/`, `\`).

## Reporting a Vulnerability

Please open a private security advisory on GitHub or report details without posting live secrets or personal logs.
