import unittest
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from tvtest_epg_runner.capture import CaptureRequest, CaptureRunner


class CaptureIdentityTests(unittest.TestCase):
    def test_same_pid_and_image_require_matching_creation_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "state.json")
            runner = CaptureRunner(state_path=str(path))
            request = CaptureRequest("D.dll", 60, sys.executable)
            runner._write_state(request, os.getpid(), datetime.now())
            process, _, _ = runner.find_adoptable()
            process.close()
            state = json.loads(path.read_text(encoding="utf-8"))
            for creation in (1, None):
                if creation is None:
                    state.pop("creation_time", None)
                else:
                    state["creation_time"] = creation
                path.write_text(json.dumps(state), encoding="utf-8")
                with self.subTest(creation=creation):
                    self.assertIsNone(runner.find_adoptable())
                    self.assertFalse(path.exists())
