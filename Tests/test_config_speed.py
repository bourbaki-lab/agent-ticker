import unittest
from pathlib import Path


class TestConfigSpeed(unittest.TestCase):
    def test_invalid_speed_cannot_abort_blind_mode_decoding(self):
        source = Path(__file__).resolve().parents[1] / "Sources" / "Config.swift"
        self.assertNotRegex(
            source.read_text(encoding="utf-8"),
            r"\btry\s+\w+\.decode(?:IfPresent)?\(\s*Double\.self,\s*forKey:\s*\.speed\s*\)",
            'With {"blindMode":true,"speed":"fast"}, the speed type mismatch '
            "must fall back to 1.0 and preserve blind mode.",
        )
