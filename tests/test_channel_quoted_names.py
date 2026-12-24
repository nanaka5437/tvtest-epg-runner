import tempfile
import unittest
from pathlib import Path

from tvtest_epg_runner.channels import load_groups


class QuotedNameTests(unittest.TestCase):
    def test_names_tvtest_quotes_are_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "D.ch2")
            path.write_text(
                '"A,B",0,1,1,1,101,4,1001,1\n'
                '"say ""hi""",0,2,1,1,102,4,1002,1\n'
                'Plain "x",0,3,1,1,103,4,1003,1\n', encoding="utf-8")
            groups = load_groups(str(path))
        self.assertEqual([(g.key, g.name) for g in groups],
                         [("0:1", "A,B"), ("0:2", 'say "hi"'), ("0:3", 'Plain "x"')])
