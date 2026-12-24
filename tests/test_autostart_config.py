import unittest
import os

from tvtest_epg_runner import autostart


class AutostartConfigTests(unittest.TestCase):
    def test_logon_uses_absolute_quoted_config(self):
        path = "別 設定.toml"
        self.assertEqual(autostart.command(path),
                         f'{autostart.command()} -c "{os.path.abspath(path)}"')
