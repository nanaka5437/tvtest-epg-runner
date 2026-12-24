import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from tvtest_epg_runner.capture import EXIT_INCOMPLETE, CaptureResult
from tvtest_epg_runner.channels import ChannelGroup
from tvtest_epg_runner.config import Config, DriverConfig
from tvtest_epg_runner.history import DISTANT_PAST, CaptureHistory
from tvtest_epg_runner.scheduler import Job, Scheduler


class UnvisitedChannelTests(unittest.TestCase):
    def attempted_after(self, exit_code, cancelled, reported):
        """attempted_at of an old, a new and a third channel after one capture."""
        now = datetime.now().replace(microsecond=0)
        self.old = now - timedelta(days=1)
        groups = [ChannelGroup(0, index) for index in range(3)]
        report = [{"key": groups[index].key, "time": now, "seconds": 60, "complete": True}
                  for index in reported]
        result = CaptureResult("D.dll", now, now, exit_code, 60,
                               cancelled=cancelled, report=report)
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder, "history.json"))
            driver = DriverConfig("D.dll")
            scheduler = Scheduler(Config(
                exe=sys.executable, drivers=[driver], every=60,
                state_dir=folder, history_file=path))
            scheduler.history.mark_attempted("D.dll", groups[:1], self.old)
            runner = SimpleNamespace(run=lambda request, watchdog: result)
            scheduler._run_job(Job(driver, 1, 1, 60, runner, groups))
            history = CaptureHistory(path)
            return [history.attempted_at("D.dll", group) for group in groups]

    def test_failed_launch_visits_nothing(self):
        self.assertEqual(self.attempted_after(None, False, []),
                         [self.old, DISTANT_PAST, DISTANT_PAST])

    def test_cancel_keeps_only_the_visited(self):
        first, second, third = self.attempted_after(EXIT_INCOMPLETE, True, [1])
        self.assertEqual((first, third), (self.old, DISTANT_PAST))
        self.assertGreater(second, self.old)

    def test_untunable_channels_do_not_stay_first(self):
        self.assertNotIn(DISTANT_PAST, self.attempted_after(EXIT_INCOMPLETE, False, [1]))
