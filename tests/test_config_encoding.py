import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tvtest_epg_runner.config import ConfigError, load

TEXT = f"""# 日本語の説明
[tvtest]
exe = '{sys.executable}'
[[driver]]
name = "D.dll"
[schedule]
every = 60
"""


class ConfigEncodingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name, "config.toml")

    def test_utf8_with_and_without_bom(self):
        for encoding in ("utf-8", "utf-8-sig"):
            with self.subTest(encoding=encoding):
                self.path.write_text(TEXT, encoding=encoding)
                self.assertEqual(load(self.path).drivers[0].name, "D.dll")

    def test_other_encoding_is_a_config_error(self):
        self.path.write_text(TEXT, encoding="cp932")
        with self.assertRaisesRegex(ConfigError, "UTF-8"):
            load(self.path)

    def test_unreadable_file_is_a_config_error(self):
        self.path.write_text(TEXT, encoding="utf-8")
        with mock.patch("builtins.open", side_effect=PermissionError("denied")), \
                self.assertRaises(ConfigError):
            load(self.path)
