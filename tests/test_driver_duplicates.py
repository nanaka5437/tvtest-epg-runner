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


class DriverTests(unittest.TestCase):
    def test_duplicate_enabled_driver(self):
        extra = '[[driver]]\nname = "d.dll"'
        with self.assertRaises(ConfigError):
            read_config(extra)
        self.assertEqual(len(read_config(extra + "\nenabled = false").enabled_drivers), 1)
