# Contributing to Agent Ticker

Contributions are welcome!

## Development Setup
1. Clone the repo on macOS 13+.
2. Run tests before and after changes:
   ```bash
   python3 -m unittest discover -s Tests -p "test_*.py"
   ```
3. Verify strict Swift compilation with zero warnings:
   ```bash
   xcrun swiftc -swift-version 5 -O -warnings-as-errors \
     -target "$(uname -m)-apple-macosx13.0" \
     -framework AppKit -framework WebKit -framework Carbon \
     Sources/*.swift -o /tmp/agent-ticker-dev && rm -f /tmp/agent-ticker-dev
   ```
4. Build and test the full `.app` bundle:
   ```bash
   bash build.sh
   ```

## Guidelines
- Keep runtime dependencies at zero (native Swift/AppKit/WebKit + Python 3 standard library).
- Never bypass or weaken the privacy redaction firewall or Blind Mode isolation.
- Include deterministic unit tests in `Tests/test_*.py` for every bug fix or new source parser.
