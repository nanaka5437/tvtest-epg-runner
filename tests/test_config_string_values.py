import sys
import tempfile
import unittest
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


class StringValueTests(unittest.TestCase):
    def test_urls_and_paths_must_be_strings(self):
        for option in ("[edcb]\nurl = 5510", "[addon]\nurl = 8077", "[log]\nfile = 1"):
            with self.subTest(option=option), self.assertRaises(ConfigError):
                read_config(option)

    def test_numeric_name_and_token_become_text(self):
        addon = read_config("[addon]\nname = 12\ntoken = 34").addon
        self.assertEqual((addon.name, addon.token), ("12", "34"))
