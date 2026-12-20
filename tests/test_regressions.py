import io
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from tvtest_epg_runner.config import ServerConfig
from tvtest_epg_runner.syncserver import SyncServer
from tvtest_epg_runner import capture
from tvtest_epg_runner.config import Config, DriverConfig
from tvtest_epg_runner.scheduler import Scheduler
from tvtest_epg_runner.edcb import EdcbClient, EdcbUnavailable, Reservation
from tvtest_epg_runner.channels import ChannelGroup, Service
from tvtest_epg_runner.util import format_arguments, parse_arguments


class ArgumentEditingTest(unittest.TestCase):
    def test_windows_arguments_round_trip(self):
        arguments = ['/log', '/logfile', 'C:\\TVTest Data\\capture.log',
                     'C:\\folder with spaces\\', '', 'a"quoted"value',
                     '日本語 パス', 'C:\\plain\\file.txt']
        self.assertEqual(parse_arguments(format_arguments(arguments)), arguments)

    def test_quoted_path_and_empty_editor(self):
        self.assertEqual(parse_arguments('/logfile "C:\\TVTest Data\\capture.log"'),
                         ['/logfile', 'C:\\TVTest Data\\capture.log'])
        self.assertEqual(parse_arguments(''), [])


class SchedulerRegressionTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.config = Config(exe='unused', every=3600,
                             state_dir=self.directory.name)
        with patch('tvtest_epg_runner.scheduler.supported_options',
                   return_value=set(capture.REQUIRED_OPTIONS)):
            self.scheduler = Scheduler(self.config)

    def test_adopted_captures_release_tuner_for_recording(self):
        now = datetime.now()
        reservation = Reservation('1', 'recording', now - timedelta(seconds=1),
                                  now + timedelta(hours=1), '0', 'D.dll')
        self.scheduler._reservations = lambda: ([reservation], {'D.dll': 2})
        reasons = []
        def adopt(entry, watchdog):
            reasons.append(watchdog(0))
            return capture.CaptureResult('D.dll', now, now, 0, 2400)
        self.scheduler._adoptable = [
            (Mock(state_path=f'capture-D.dll-{index}.json', adopt=adopt),
             (None, capture.CaptureRequest('D.dll', 2400, 'unused'), now))
            for index in (1, 2)
        ]
        self.scheduler.adopt_pending()
        self.assertEqual(sum(reason is not None for reason in reasons), 1)

    def test_surviving_second_capture_keeps_its_position(self):
        now = datetime.now()
        runner = Mock(state_path='capture-D.dll-2.json')
        def adopt(entry, watchdog):
            watchdog(0)
            return capture.CaptureResult('D.dll', now, now, 0, 2400)
        runner.adopt = adopt
        self.scheduler._adoptable = [(runner, (None,
            capture.CaptureRequest('D.dll', 2400, 'unused'), now))]
        with patch.object(self.scheduler, '_watchdog', return_value=None) as watchdog:
            self.scheduler.adopt_pending()
        watchdog.assert_called_once_with('D.dll', 2, 0)

    def test_capture_runs_while_edcb_is_stopped(self):
        self.config.priority.enabled = False
        self.config.edcb.required = True
        self.scheduler._reservations = Mock(side_effect=EdcbUnavailable('refused'))
        with patch.object(self.scheduler.edcb, 'is_stopped', return_value=True):
            jobs, skipped = self.scheduler._plan(DriverConfig('D.dll', timeout=2400))
        self.assertIsNone(skipped)
        self.assertEqual(jobs[0].timeout, 2400)

    def test_unreachable_running_edcb_still_blocks_when_required(self):
        self.config.edcb.required = True
        self.scheduler._reservations = Mock(side_effect=EdcbUnavailable('timeout'))
        with (patch.object(self.scheduler.edcb, 'is_stopped', return_value=False),
              self.assertLogs('tvtest_epg_runner.scheduler', 'WARNING')):
            jobs, skipped = self.scheduler._plan(DriverConfig('D.dll'))
        self.assertEqual(jobs, [])
        self.assertIsNotNone(skipped)

    def test_edcb_blip_is_retried_before_giving_up(self):
        self.config.edcb.required = True
        query = Mock(side_effect=[EdcbUnavailable('timeout'), EdcbUnavailable('timeout'),
                                  ([], {'D.dll': 1})])
        with (patch('tvtest_epg_runner.scheduler.EDCB_RETRY_SECONDS', 0),
              patch.object(self.scheduler.edcb, 'enum_tuner_reserve', query),
              patch.object(self.scheduler.edcb, 'is_stopped', return_value=False)):
            window, _ = self.scheduler.free_window('D.dll', datetime.now())
        self.assertGreater(window, 0)
        self.assertEqual(query.call_count, 3)

    def test_edcb_gives_up_after_three_attempts(self):
        self.config.edcb.required = True
        query = Mock(side_effect=EdcbUnavailable('timeout'))
        with (patch('tvtest_epg_runner.scheduler.EDCB_RETRY_SECONDS', 0),
              patch.object(self.scheduler.edcb, 'enum_tuner_reserve', query),
              patch.object(self.scheduler.edcb, 'is_stopped', return_value=False),
              self.assertLogs('tvtest_epg_runner.scheduler', 'WARNING')):
            self.assertEqual(self.scheduler.free_window('D.dll', datetime.now()), (0, None))
            # 並列のジョブはしばらく同じ答えを使い、問い合わせを繰り返さない
            self.assertEqual(self.scheduler.free_window('D.dll', datetime.now()), (0, None))
        self.assertEqual(query.call_count, 3)

    def test_stopped_edcb_is_not_retried(self):
        query = Mock(side_effect=EdcbUnavailable('refused'))
        with (patch.object(self.scheduler.edcb, 'enum_tuner_reserve', query),
              patch.object(self.scheduler.edcb, 'is_stopped', return_value=True)):
            self.assertEqual(self.scheduler.free_window('D.dll', datetime.now()), (None, None))
        self.assertEqual(query.call_count, 1)

    def test_disabled_edcb_check_never_queries(self):
        self.config.priority.enabled = False
        self.config.edcb.enabled = False
        self.scheduler._reservations = Mock(side_effect=AssertionError('queried'))
        jobs, skipped = self.scheduler._plan(
            DriverConfig('D.dll', timeout=2400, instances=2))
        self.assertIsNone(skipped)
        self.assertEqual([job.timeout for job in jobs], [2400, 2400])
        self.assertIsNone(self.scheduler._watchdog('D.dll', 2, 0))

    def test_edcb_stopped_only_judged_for_local_server(self):
        with patch('tvtest_epg_runner.edcb._process_names', return_value={'explorer.exe'}):
            self.assertTrue(EdcbClient('http://127.0.0.1:5510').is_stopped())
            self.assertFalse(EdcbClient('http://192.168.1.2:5510').is_stopped())
        with patch('tvtest_epg_runner.edcb._process_names',
                   return_value={'epgtimersrv.exe'}):
            self.assertFalse(EdcbClient('http://localhost:5510').is_stopped())
        with patch('tvtest_epg_runner.edcb._process_names', return_value=None):
            self.assertFalse(EdcbClient('http://127.0.0.1:5510').is_stopped())

    def test_older_tvtest_still_launches_fallback_capture(self):
        self.scheduler.missing_options = list(capture.REQUIRED_OPTIONS)
        self.scheduler.free_window = lambda *args, **kwargs: (2400, None)
        jobs, skipped = self.scheduler._plan(DriverConfig('D.dll', instances=2))
        self.assertIsNone(skipped)
        self.assertEqual(len(jobs), 2)
        with patch.object(jobs[0].runner, 'run', return_value=Mock(ok=False, report=[])) as run:
            self.scheduler._run_job(jobs[0])
        self.assertEqual(run.call_args.args[0].channels, '')

    def test_channel_limit_survives_disabled_priority(self):
        self.config.priority.enabled = False
        self.scheduler.free_window = lambda *args, **kwargs: (2400, None)
        jobs, skipped = self.scheduler._plan(DriverConfig('D.dll', channels='2:15'))
        self.assertIsNone(skipped)
        with patch.object(jobs[0].runner, 'run', return_value=Mock(ok=False, report=[])) as run:
            self.scheduler._run_job(jobs[0])
        self.assertEqual(run.call_args.args[0].channels, '2:15')

    def test_invalid_channel_limit_falls_back_to_all_channels(self):
        self.config.priority.enabled = False
        self.scheduler.free_window = lambda *args, **kwargs: (2400, None)
        jobs, skipped = self.scheduler._plan(DriverConfig('D.dll', channels='2:x'))
        self.assertIsNone(skipped)
        with (patch.object(jobs[0].runner, 'run', return_value=Mock(ok=False, report=[])) as run,
              self.assertLogs('tvtest_epg_runner.scheduler', 'WARNING')):
            self.scheduler._run_job(jobs[0])
        self.assertEqual(run.call_args.args[0].channels, '')

    def _check_with(self, missing, priority):
        self.config.priority.enabled = priority
        self.config.drivers = [DriverConfig('A.dll', instances=2),
                               DriverConfig('B.dll', instances=1),
                               DriverConfig('C.dll', instances=3, enabled=False)]
        options = set(capture.REQUIRED_OPTIONS) - set(missing)
        with patch('tvtest_epg_runner.scheduler.supported_options', return_value=options):
            self.scheduler._check_tvtest()

    def test_redundant_parallel_is_reported(self):
        for missing, priority in (((), False), (capture.REQUIRED_OPTIONS, True)):
            with (self.subTest(missing=missing, priority=priority),
                  self.assertLogs('tvtest_epg_runner.scheduler', 'WARNING') as logs):
                self._check_with(missing, priority)
            redundant = [line for line in logs.output if '同時 2 本以上' in line]
            self.assertEqual(len(redundant), 1)
            self.assertIn('A.dll', redundant[0])
            self.assertNotIn('B.dll', redundant[0])
            self.assertNotIn('C.dll', redundant[0])

    def test_parallel_with_priority_is_not_reported(self):
        with self.assertNoLogs('tvtest_epg_runner.scheduler', 'WARNING'):
            self._check_with((), True)

    def test_freshness_is_scoped_to_each_driver(self):
        self.config.drivers = [DriverConfig('A.dll'), DriverConfig('B.dll')]
        a = ChannelGroup(0, 0, [Service('A', 1, 1, 1)])
        b = ChannelGroup(0, 0, [Service('B', 2, 2, 2)])
        other = ChannelGroup(0, 1, [Service('other', 3, 3, 3)])
        self.scheduler._groups_for = lambda driver: [a] if driver.name == 'A.dll' else [b]
        now = datetime.now()
        old = now - timedelta(days=2)
        self.scheduler.notifier = Mock()
        self.scheduler.notifier.fetch_service_times.return_value = {
            (1, 1, 1): old, (2, 2, 2): now}
        freshness = self.scheduler._addon_freshness()
        self.assertEqual(freshness[('A.dll', '0:0')], old)
        self.assertEqual(freshness[('B.dll', '0:0')], now)
        self.scheduler.history.mark_attempted('A.dll', [other], now - timedelta(days=1))
        self.assertEqual(self.scheduler.history.order('A.dll', [a, other], freshness),
                         [a, other])

    def test_case_insensitive_bondriver_matching_protects_recording(self):
        from tvtest_epg_runner.edcb import Reservation
        now = datetime.now()
        self.scheduler.edcb.enum_tuner_reserve = Mock(return_value=(
            [Reservation(
                id="1", title="録画中", start=now - timedelta(minutes=5),
                end=now + timedelta(minutes=30), tuner_id="0",
                tuner_name="BONDRIVER_TEST.DLL",
            )],
            {"BONDRIVER_TEST.DLL": 1},
        ))
        window, blocker = self.scheduler.free_window("BonDriver_Test.dll", now)
        self.assertEqual(window, 0)
        self.assertIsNotNone(blocker)

    def test_min_window_zero_still_skips_when_window_is_zero(self):
        self.config.drivers = [DriverConfig("BonDriver_Test.dll", min_window=0)]
        self.scheduler.free_window = Mock(return_value=(0, None))
        jobs, skipped = self.scheduler._plan(self.config.drivers[0])
        self.assertEqual(jobs, [])
        self.assertIsNotNone(skipped)

    def test_reconfigure_defers_while_busy(self):
        from datetime import time as clock_time
        self.config.drivers = [DriverConfig("BonDriver_Test.dll")]
        self.scheduler.busy = True
        new_config = Config(
            exe=self.config.exe,
            drivers=[DriverConfig("BonDriver_New.dll")],
            times=[clock_time(5, 0)],
            state_dir=self.config.state_dir,
            history_file=self.config.history_file,
        )
        self.scheduler.reconfigure(new_config)
        self.assertEqual(self.scheduler.config.drivers[0].name, "BonDriver_Test.dll")
        self.scheduler.busy = False
        self.scheduler._apply_pending()
        self.assertEqual(self.scheduler.config.drivers[0].name, "BonDriver_New.dll")

    def test_adopt_pending_continues_after_single_failure(self):
        from tvtest_epg_runner.capture import CaptureRequest, CaptureResult

        bad_runner = Mock(state_path="capture-A.dll-1.json")
        bad_runner.adopt.side_effect = RuntimeError("boom")
        good_runner = Mock(state_path="capture-A.dll-2.json")
        now = datetime.now()
        good_result = CaptureResult(
            driver="A.dll", started=now, finished=now, exit_code=0,
            timeout=60, adopted=True,
        )
        good_runner.adopt.return_value = good_result
        req = CaptureRequest(driver="A.dll", timeout=60, exe="TVTest.exe")
        self.scheduler._adoptable = [
            (bad_runner, (Mock(), req, now)),
            (good_runner, (Mock(), req, now)),
        ]
        results = self.scheduler.adopt_pending()
        self.assertEqual(len(results), 2)
        self.assertIsNone(results[0].exit_code)
        self.assertEqual(results[1].exit_code, 0)

    def test_edcb_unexpected_xml_root_raises_unavailable(self):
        from tvtest_epg_runner.edcb import EdcbClient
        client = EdcbClient("http://127.0.0.1:5510")
        response = Mock(content=b"<error>bad</error>")
        response.raise_for_status = Mock()
        with patch("tvtest_epg_runner.edcb.requests.get", return_value=response):
            with self.assertRaises(EdcbUnavailable):
                client.enum_tuner_reserve()

    def test_history_apply_report_does_not_regress_timestamps(self):
        group = ChannelGroup(0, 4, [Service("NHK", 1, 1, 1)])
        newer = datetime(2026, 10, 1, 12, 0, 0)
        older = datetime(2026, 10, 1, 10, 0, 0)
        self.scheduler.history.mark_captured("A.dll", [group], newer)
        self.scheduler.history.apply_report("A.dll", [
            {"key": "0:4", "time": older, "complete": True, "seconds": 50},
        ])
        self.assertEqual(self.scheduler.history.captured_at("A.dll", group), newer)
        self.assertEqual(self.scheduler.history.attempted_at("A.dll", group), newer)

    def test_notifier_handles_non_dict_json_and_resets_warned(self):
        from tvtest_epg_runner.config import AddonConfig
        from tvtest_epg_runner.notify import AddonNotifier

        notifier = AddonNotifier(AddonConfig(url="http://example", timeout=5))
        bad_resp = Mock()
        bad_resp.raise_for_status = Mock()
        bad_resp.json.return_value = ["unexpected"]
        with patch("tvtest_epg_runner.notify.requests.get", return_value=bad_resp):
            self.assertEqual(notifier.fetch_service_times(), {})
        self.assertTrue(notifier._warned)

        good_resp = Mock()
        good_resp.raise_for_status = Mock()
        good_resp.json.return_value = {"services": []}
        with patch("tvtest_epg_runner.notify.requests.get", return_value=good_resp):
            self.assertEqual(notifier.fetch_service_times(), {})
        self.assertFalse(notifier._warned)

    def _round_interrupted_while_planning(self, action):
        self.config.drivers = [DriverConfig('A.dll'), DriverConfig('B.dll')]
        self.config.edcb.enabled = True
        self.config.priority.enabled = False     # .ch2 が無くてもジョブを作らせる

        def free_window(*_args, **_kwargs):
            self.assertTrue(self.scheduler.running)
            action()
            return None, None

        self.scheduler.free_window = Mock(side_effect=free_window)
        with patch('tvtest_epg_runner.capture.subprocess.Popen') as popen:
            results = self.scheduler.run_round()
        popen.assert_not_called()
        self.assertEqual(sorted(r.driver for r in results), ['A.dll', 'B.dll'])
        self.assertTrue(all(r.cancelled for r in results))
        self.assertFalse(self.scheduler.running)

    def test_cancel_while_planning_never_launches_tvtest(self):
        self._round_interrupted_while_planning(self.scheduler.cancel_current)

    def test_stop_while_planning_never_launches_tvtest(self):
        self._round_interrupted_while_planning(self.scheduler.stop)

    def test_cancel_does_not_carry_over_to_the_next_round(self):
        self._round_interrupted_while_planning(self.scheduler.cancel_current)
        self.scheduler.cancel_current()     # 待機中の中止は何も残さない
        now = datetime.now()
        self.scheduler.free_window = Mock(return_value=(None, None))
        done = capture.CaptureResult('A.dll', now, now, 0, 60)
        with patch.object(capture.CaptureRunner, 'run', return_value=done) as run:
            self.scheduler.run_round(['A.dll'])
        run.assert_called_once()


class ServerStartupTest(unittest.TestCase):
    def test_second_port_failure_closes_unstarted_server(self):
        with tempfile.TemporaryDirectory() as directory:
            module = Mock()
            api = Mock()
            module.make_server.side_effect = [api, OSError('port occupied')]
            server = SyncServer(ServerConfig(enabled=True, data_dir=directory))
            with patch('tvtest_epg_runner.syncserver.load_module', return_value=module):
                self.assertFalse(server.start())
            api.shutdown.assert_not_called()
            api.server_close.assert_called_once()
            self.assertFalse(server.running)

    def test_close_error_during_failed_startup_is_contained(self):
        with tempfile.TemporaryDirectory() as directory:
            module = Mock()
            api = Mock()
            api.server_close.side_effect = OSError('close failed')
            module.make_server.side_effect = [api, OSError('port occupied')]
            server = SyncServer(ServerConfig(enabled=True, data_dir=directory))
            with patch('tvtest_epg_runner.syncserver.load_module', return_value=module):
                self.assertFalse(server.start())
            api.shutdown.assert_not_called()
            api.server_close.assert_called_once()
            self.assertFalse(server.running)


class CaptureRunnerTest(unittest.TestCase):
    def test_pre_launch_cancel_skips_spawning_tvtest(self):
        from tvtest_epg_runner.capture import CaptureRequest, CaptureRunner

        runner = CaptureRunner(poll=30)
        runner.request_cancel()
        request = CaptureRequest(driver="BonDriver_Test.dll", timeout=60, exe="TVTest.exe")
        with patch("tvtest_epg_runner.capture.subprocess.Popen") as popen:
            result = runner.run(request)
        popen.assert_not_called()
        self.assertTrue(result.cancelled)
        self.assertIsNone(result.exit_code)

    def test_cancel_wakes_monitor_without_waiting_full_poll(self):
        import threading
        import time
        from tvtest_epg_runner.capture import CaptureRequest, CaptureRunner

        class FakeProcess:
            pid = 12345
            returncode = None
            closed = False

            def poll(self):
                return self.returncode

            def kill(self):
                self.returncode = 1

            def close(self):
                self.closed = True

        proc = FakeProcess()
        runner = CaptureRunner(poll=30)
        request = CaptureRequest(driver="BonDriver_Test.dll", timeout=60, exe="TVTest.exe")

        def trigger_cancel():
            time.sleep(0.05)
            runner.request_cancel()

        def fake_abort(process, reason):
            process.returncode = 3

        thread = threading.Thread(target=trigger_cancel)
        thread.start()
        started = time.monotonic()
        with patch.object(runner, "_abort", side_effect=fake_abort):
            result = runner._monitor(proc, request, datetime.now())
        elapsed = time.monotonic() - started
        thread.join(timeout=2)

        self.assertLess(elapsed, 2.0)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.exit_code, 3)
        self.assertTrue(proc.closed)

    def test_abort_handles_signal_and_kill_oserror(self):
        from tvtest_epg_runner.capture import CaptureRunner

        class StubbornProcess:
            pid = 99999
            returncode = None

            def poll(self):
                return self.returncode

            def kill(self):
                raise PermissionError("access denied")

        runner = CaptureRunner(poll=1)
        proc = StubbornProcess()
        with patch("tvtest_epg_runner.capture.winevent.signal_cancel",
                   side_effect=PermissionError("denied")), \
             patch("tvtest_epg_runner.capture.winevent.post_close",
                   return_value=False):
            runner._abort(proc, "test")

    def test_corrupt_state_file_is_removed(self):
        import os
        from tvtest_epg_runner.capture import CaptureRunner

        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(directory, "state.json")
            with open(state_path, "w", encoding="utf-8") as file:
                file.write("{broken json")
            runner = CaptureRunner(state_path=state_path)
            self.assertIsNone(runner.find_adoptable())
            self.assertFalse(os.path.exists(state_path))
class MainAndAutostartTest(unittest.TestCase):
    def test_run_once_prefers_failure_exit_code_over_skipped(self):
        from tvtest_epg_runner import __main__ as main_module
        from tvtest_epg_runner.capture import CaptureResult

        now = datetime.now()
        scheduler = Mock()
        scheduler.config = Config(exe="TVTest.exe", drivers=[DriverConfig("A.dll"), DriverConfig("B.dll")])
        scheduler.adopt_pending.return_value = []
        scheduler.run_round.return_value = [
            CaptureResult(driver="A.dll", started=now, finished=now, exit_code=None, timeout=0, skipped="予約あり"),
            CaptureResult(driver="B.dll", started=now, finished=now, exit_code=3, timeout=60),
        ]
        # CI の標準出力は日本語を書けない文字コードなので、ここで受け取る
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main_module.run_once(scheduler, []), 3)
        self.assertIn("A.dll: スキップ: 予約あり", output.getvalue())

    def test_setup_logging_handles_none_stderr(self):
        import logging
        import os
        from tvtest_epg_runner import __main__ as main_module

        with tempfile.TemporaryDirectory() as directory:
            cfg = Config(exe="TVTest.exe", log_file=os.path.join(directory, "runner.log"), log_level="BASIC_FORMAT")
            root = logging.getLogger()
            old_handlers = list(root.handlers)
            old_level = root.level
            try:
                with patch.object(main_module.sys, "stderr", None):
                    main_module.setup_logging(cfg, console=True)
                self.assertEqual(root.level, logging.INFO)
                self.assertEqual(len(root.handlers), 1)
            finally:
                for handler in list(root.handlers):
                    root.removeHandler(handler)
                    handler.close()
                for handler in old_handlers:
                    root.addHandler(handler)
                root.setLevel(old_level)

    def test_autostart_apply_false_deletes_stale_entry(self):
        from tvtest_epg_runner import autostart

        with patch.object(autostart, "disable", return_value=True) as disable:
            self.assertTrue(autostart.apply(False))
            disable.assert_called_once()

    def test_autostart_with_an_old_interpreter_is_kept_and_refreshed(self):
        from tvtest_epg_runner import autostart

        old = f'"C:\\OldPython\\pythonw.exe" "{autostart.launcher_path()}"'
        with patch.object(autostart, "_registered_value", return_value=old), \
             patch.object(autostart, "enable") as enable:
            self.assertTrue(autostart.is_enabled())
            self.assertTrue(autostart.apply(True))
            enable.assert_called_once_with()

        with patch.object(autostart, "_registered_value",
                          return_value=autostart.command()), \
             patch.object(autostart, "enable") as enable:
            self.assertFalse(autostart.apply(True))
            enable.assert_not_called()
