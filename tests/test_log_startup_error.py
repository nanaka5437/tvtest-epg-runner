import unittest
from types import SimpleNamespace
from unittest import mock

from tvtest_epg_runner import __main__ as main_module


class LogStartupErrorTests(unittest.TestCase):
    def test_unwritable_log_is_reported_without_a_console(self):
        config = SimpleNamespace(log_file="Z:\\missing\\runner.log")
        with mock.patch.object(main_module.config_module, "load", return_value=config), \
                mock.patch.object(main_module, "setup_logging", side_effect=OSError("no drive")), \
                mock.patch.object(main_module.sys, "stderr", None), \
                mock.patch.object(main_module, "_show_error_dialog") as dialog:
            self.assertEqual(main_module.main([]), 1)
        self.assertIn(config.log_file, dialog.call_args.args[0])
