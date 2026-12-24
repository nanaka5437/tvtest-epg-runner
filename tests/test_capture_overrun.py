import unittest
from datetime import datetime, timedelta
from unittest import mock

from tvtest_epg_runner import capture
from tvtest_epg_runner.capture import OVERRUN_GRACE, CaptureRequest, CaptureRunner


class HungProcess:
    pid = 1
    code = None

    def poll(self):
        return self.code


class OverrunTests(unittest.TestCase):
    def stopped_after(self, already=0):
        """Seconds a TVTest that never exits is given before it is aborted."""
        clock = [1000.0]
        process = HungProcess()
        runner = CaptureRunner()
        aborted = []

        def wait(timeout):
            clock[0] += timeout
            if clock[0] > 5000:
                raise AssertionError("hung TVTest was never aborted")

        def abort(_process, _reason):
            aborted.append(clock[0] - 1000)
            process.code = 1

        started = datetime.now() - timedelta(seconds=already)
        with mock.patch.object(capture.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(runner._stop, "wait", wait), \
                mock.patch.object(runner, "_abort", abort):
            result = runner._monitor(process, CaptureRequest("D.dll", 60, "x"), started)
        self.assertFalse(result.cancelled)
        self.assertFalse(result.ok)
        self.assertEqual(len(aborted), 1)
        return aborted[0]

    def test_hung_capture_is_aborted_after_the_grace(self):
        self.assertAlmostEqual(self.stopped_after(), 60 + OVERRUN_GRACE, delta=2)

    def test_adopted_capture_counts_the_time_already_spent(self):
        self.assertAlmostEqual(self.stopped_after(100), OVERRUN_GRACE - 40, delta=2)
