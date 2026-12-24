import unittest
import sys
import tempfile
from pathlib import Path

from tvtest_epg_runner.config import ConfigError, load


def read_config(extra):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "test.toml")
        path.write_text(f"""[tvtest]
exe = '{sys.executable}'
[[driver]]
name = "D.dll"
[schedule]
every = 60
{extra}
""", encoding="utf-8")
        return load(path)


class BooleanTests(unittest.TestCase):
    def test_quoted_false_never_enables_a_feature(self):
        for option in ('run_at_start = "false"', '[server]\nenabled = "false"',
                       '[edcb]\nrequired = 0', '[priority]\nuse_addon = []'):
            with self.subTest(option=option), self.assertRaises(ConfigError):
                read_config(option)
        self.assertFalse(read_config('[server]\nenabled = false').server.enabled)
