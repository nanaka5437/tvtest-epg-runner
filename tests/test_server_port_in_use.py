import socket
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from tvtest_epg_runner import syncserver
from tvtest_epg_runner.config import ServerConfig


class PortInUseTests(unittest.TestCase):
    def test_occupied_port_is_refused(self):
        module = SimpleNamespace(Store=mock.Mock(), Context=mock.Mock(), EventBus=mock.Mock(),
                                 make_server=mock.Mock(), purge_loop=mock.Mock())
        with socket.create_server(("127.0.0.1", 0)) as other, \
                tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(syncserver, "load_module", return_value=module):
            port = other.getsockname()[1]
            server = syncserver.SyncServer(ServerConfig(
                enabled=True, api_port=port, ui_port=0, data_dir=folder))
            with self.assertLogs(syncserver.logger, "ERROR"):
                self.assertFalse(server.start())
        module.make_server.assert_not_called()
