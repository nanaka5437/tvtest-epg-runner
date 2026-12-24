import unittest
import json
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from tvtest_epg_runner.history import CaptureHistory, DISTANT_PAST


class HistoryValidationTests(unittest.TestCase):
    def test_invalid_root(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "history.json")
            path.write_text("[]", encoding="utf-8")
            self.assertEqual(CaptureHistory(str(path)).summary("D", []), (0, 0))

    def test_keep_valid_siblings_and_allow_new_reports(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "history.json")
            data = {"drivers": {"D": {"a": None, "b": {"seconds": 42},
                                      "c": {"captured_at": 7}}, "E": []}}
            path.write_text(json.dumps(data), encoding="utf-8")
            history = CaptureHistory(str(path))
            group = SimpleNamespace(key="a", satellite=False)
            self.assertEqual(history.estimate_seconds("D", group), 42)
            self.assertEqual(history.attempted_at("E", group), DISTANT_PAST)
            group.key = "c"
            now = datetime.now().replace(microsecond=0)
            history.mark_captured("D", [group], now)
            self.assertEqual(CaptureHistory(str(path)).captured_at("D", group), now)
