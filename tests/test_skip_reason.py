import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from tvtest_epg_runner.config import Config, DriverConfig, EdcbConfig
from tvtest_epg_runner.scheduler import Scheduler


class SkipReasonTests(unittest.TestCase):
    def reason(self, channel_file, channels=""):
        with tempfile.TemporaryDirectory() as folder:
            if channel_file:
                Path(folder, "D.ch2").write_text("A,0,1,1,1,101,4,1001,1\n", encoding="utf-8")
            driver = DriverConfig("D.dll", channels=channels)
            scheduler = Scheduler(Config(
                exe=str(Path(folder, "TVTest.exe")), drivers=[driver], every=60,
                edcb=EdcbConfig(enabled=False), state_dir=folder,
                history_file=str(Path(folder, "history.json"))))
            scheduler.missing_options = []
            groups = scheduler._groups_for(driver)
            scheduler.history.mark_attempted("D.dll", groups, datetime.now())
            return scheduler._plan(driver)[1].skipped

    def test_missing_channels_are_not_called_fresh(self):
        self.assertIn("対象のチャンネルがありません", self.reason(False))
        self.assertIn("対象のチャンネルがありません", self.reason(True, channels="5"))
        self.assertIn("新しいチャンネルばかり", self.reason(True))
