import unittest
from types import SimpleNamespace

from tvtest_epg_runner.scheduler import Scheduler


class DriverPathsTests(unittest.TestCase):
    def test_distinct_driver_paths(self):
        scheduler = SimpleNamespace(config=SimpleNamespace(state_dir="data"))
        for path in (Scheduler._state_path, Scheduler._report_path):
            names = ["BonDriver_地上.dll", "BonDriver_衛星.dll", "BonDriver___.dll"]
            with self.subTest(path=path.__name__):
                self.assertEqual(len({path(scheduler, name, 1) for name in names}), 3)
                self.assertIn("BonDriver___.dll-1", path(scheduler, names[-1], 1))
