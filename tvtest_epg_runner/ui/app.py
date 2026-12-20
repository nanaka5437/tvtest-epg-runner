"""The tray application.

The scheduler runs on its own thread and reports state changes through a Qt
signal, which is how those changes reach the GUI thread safely.
"""

from __future__ import annotations

import logging
import logging.handlers
import os

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from ..util import format_duration
from .icons import FAILED, IDLE, RUNNING, make_icon
from .settings import SettingsDialog

logger = logging.getLogger(__name__)


class SchedulerBridge(QObject):
    """Carries the scheduler thread's notifications into the GUI thread."""

    changed = Signal()


class TrayApplication:
    def __init__(self, scheduler, config, server=None):
        self.scheduler = scheduler
        self.config = config
        self.server = server
        self.dialog = None
        self._quitting = False

        self.app = QApplication.instance() or QApplication([])
        self.app.setApplicationName("TVTest EPG Runner")
        self.app.setQuitOnLastWindowClosed(False)

        self._icons = {
            "idle": make_icon(IDLE),
            "running": make_icon(RUNNING),
            "failed": make_icon(FAILED),
        }
        # 設定画面やメッセージにも同じ印を使う
        self.app.setWindowIcon(self._icons["idle"])

        self.tray = QSystemTrayIcon(self._icons["idle"])
        self.tray.setToolTip("TVTest EPG Runner")
        self.tray.activated.connect(self._on_activated)

        self.menu = QMenu()
        self.menu.aboutToShow.connect(self._update_menu)
        self._build_menu()
        self.tray.setContextMenu(self.menu)

        self.bridge = SchedulerBridge()
        self.bridge.changed.connect(self._refresh, Qt.QueuedConnection)
        scheduler.on_change = self.bridge.changed.emit

    def run(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            QMessageBox.critical(
                None, "TVTest EPG Runner", "通知領域を利用できません。")
            return 1

        self.tray.show()
        self.scheduler.start()
        self._refresh()
        return self.app.exec()

    # -- メニュー ----------------------------------------------------------

    def _build_menu(self):
        # 親を持たない QAction は関数を抜けると解放され、メニューから消える
        self.status_action = QAction("", self.menu)
        self.status_action.setEnabled(False)
        self.menu.addAction(self.status_action)
        self.menu.addSeparator()

        self.run_action = QAction("今すぐ取得", self.menu)
        self.run_action.triggered.connect(lambda: self.scheduler.request_round())
        self.menu.addAction(self.run_action)

        self.driver_menu = self.menu.addMenu("ドライバを指定して取得")
        self.cancel_action = QAction("取得を中止", self.menu)
        self.cancel_action.triggered.connect(self.scheduler.cancel_current)
        self.menu.addAction(self.cancel_action)

        self.menu.addSeparator()
        self.results_menu = self.menu.addMenu("前回の結果")

        self.guide_action = QAction("番組表を開く", self.menu)
        self.guide_action.triggered.connect(self._open_guide)
        self.menu.addAction(self.guide_action)

        settings_action = QAction("設定…", self.menu)
        settings_action.triggered.connect(self.open_settings)
        self.menu.addAction(settings_action)

        log_action = QAction("ログを開く", self.menu)
        log_action.triggered.connect(lambda: self._open(self.config.log_file))
        self.menu.addAction(log_action)

        self.menu.addSeparator()
        quit_action = QAction("終了", self.menu)
        quit_action.triggered.connect(self._quit)
        self.menu.addAction(quit_action)

    def _update_menu(self):
        busy = self.scheduler.running
        self.guide_action.setVisible(
            self.server is not None
            and self.server.running
            and bool(getattr(self.server, "ui_url", None))
        )
        self.status_action.setText(self._status_text())
        self.run_action.setEnabled(not busy)
        self.cancel_action.setEnabled(busy)

        self.driver_menu.clear()
        enabled_drivers = [driver for driver in self.config.drivers if driver.enabled]
        self.driver_menu.setEnabled(not busy and bool(enabled_drivers))
        for driver in enabled_drivers:
            action = self.driver_menu.addAction(driver.name)
            action.triggered.connect(
                lambda _checked=False, name=driver.name:
                self.scheduler.request_round([name]))

        self.results_menu.clear()
        results = self.scheduler.last_round
        if not results:
            self.results_menu.addAction("まだ実行していません").setEnabled(False)
            return
        if self.scheduler.last_finished is not None:
            header = self.results_menu.addAction(
                f"{self.scheduler.last_finished:%m/%d %H:%M} 実行")
            header.setEnabled(False)
        for result in results:
            label = f"{result.driver}: {result.text}"
            if not result.skipped:
                label += f" ({format_duration(result.elapsed)})"
            self.results_menu.addAction(label).setEnabled(False)

    def _status_text(self):
        scheduler = self.scheduler
        if scheduler.running:
            return scheduler.state
        if scheduler.next_run is not None:
            return f"待機中 (次回 {scheduler.next_run:%m/%d %H:%M})"
        return scheduler.state

    def _open_guide(self):
        if self.server is not None and self.server.running and self.server.ui_url:
            QDesktopServices.openUrl(QUrl(self.server.ui_url))

    def _on_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.open_settings()

    # -- 設定 --------------------------------------------------------------

    def open_settings(self):
        if self._quitting:
            return
        if self.dialog is not None and self.dialog.isVisible():
            self.dialog.raise_()
            self.dialog.activateWindow()
            return

        previous = self.config
        self.dialog = SettingsDialog(self.config, server=self.server)
        try:
            accepted = self.dialog.exec() == SettingsDialog.Accepted
            saved = self.dialog.saved_config if accepted else None
        finally:
            self.dialog = None

        if self._quitting or not saved:
            return

        self.config = saved
        self._apply_logging(previous, self.config)
        self.scheduler.reconfigure(self.config)
        server_ok = True
        if self.server is not None:
            server_ok = self.server.reconfigure(self.config.server) is not False
        if server_ok:
            self.tray.showMessage(
                "TVTest EPG Runner", "設定を保存しました。",
                QSystemTrayIcon.Information, 3000)
        else:
            self.tray.showMessage(
                "TVTest EPG Runner",
                "設定を保存しましたが、EPG 共有サーバを開始できませんでした。ログを確認してください。",
                QSystemTrayIcon.Warning, 5000)
        self._refresh()

    @staticmethod
    def _apply_logging(previous, current):
        root = logging.getLogger()
        level = getattr(logging, str(current.log_level).upper(), None)
        if isinstance(level, int):
            root.setLevel(level)

        if os.path.normcase(os.path.abspath(previous.log_file)) == os.path.normcase(
            os.path.abspath(current.log_file)
        ):
            return

        formatter = logging.Formatter(
            "%(asctime)s %(levelname)-7s %(message)s", datefmt="%Y/%m/%d %H:%M:%S")
        try:
            os.makedirs(os.path.dirname(os.path.abspath(current.log_file)), exist_ok=True)
            new_handler = logging.handlers.RotatingFileHandler(
                current.log_file, maxBytes=1024 * 1024, backupCount=3, encoding="utf-8")
            new_handler.setFormatter(formatter)
        except OSError as error:
            logger.warning("ログの保存先を切り替えられません: %s", error)
            return

        for existing in list(root.handlers):
            if isinstance(existing, logging.handlers.RotatingFileHandler):
                root.removeHandler(existing)
                try:
                    existing.close()
                except Exception:
                    pass
        root.addHandler(new_handler)

    # -- 状態 --------------------------------------------------------------

    def _refresh(self):
        scheduler = self.scheduler
        if scheduler.running:
            key = "running"
        elif any(not r.skipped and not r.ok for r in scheduler.last_round):
            key = "failed"
        else:
            key = "idle"

        self.tray.setIcon(self._icons[key])
        self.tray.setToolTip(f"TVTest EPG Runner - {self._status_text()}")

    def _open(self, path):
        if not os.path.exists(path):
            QMessageBox.information(
                self.dialog, "TVTest EPG Runner", f"まだありません: {path}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(path)))

    def _quit(self):
        if self._quitting:
            return
        if self.scheduler.running:
            # 長い取得を誤って打ち切らないよう、取得中だけ確かめる
            answer = QMessageBox.question(
                self.dialog, "TVTest EPG Runner",
                "番組表の取得中です。終了すると取得を中止します。\n\n終了しますか？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self._quitting = True
        if self.dialog is not None:
            self.dialog.reject()
        logger.info("終了します。")
        self.scheduler.on_change = lambda: None
        try:
            self.bridge.changed.disconnect(self._refresh)
        except (RuntimeError, TypeError):
            pass
        self.tray.hide()
        self.scheduler.stop()
        self.app.quit()
