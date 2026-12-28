import shlex
import unittest
from pathlib import Path


class TestBuildReplacement(unittest.TestCase):
    def test_failed_copy_preserves_installed_app(self):
        script = (Path(__file__).resolve().parents[1] / "build.sh").read_text()
        installed = "$APP_BUNDLE"
        staged = "$BUNDLE"
        bundles = {installed: "working app", staged: "verified build"}

        # Replay the publication commands in memory. The first copy of the
        # verified bundle fails before creating anything at its destination.
        publishing = False
        for line in script.splitlines():
            if not publishing:
                if line.startswith("codesign "):
                    args = shlex.split(line)
                    publishing = "--verify" in args and staged in args
                continue

            args = shlex.split(line, comments=True)
            if not args:
                continue
            if args[0] == "rm":
                for path in args[1:]:
                    bundles.pop(path, None)
            elif args[0] == "mv":
                source, destination = args[-2:]
                bundles[destination] = bundles.pop(source)
            elif args[0] in ("ditto", "cp") and args[-2] == staged:
                break  # set -e exits on the injected copy failure.
            else:
                self.fail(f"Unexpected publication command: {line}")
        else:
            self.fail("Did not reach the staged bundle copy")

        self.assertEqual(
            bundles.get(installed), "working app",
            "The previous app is missing from its launch path after the copy fails",
        )
