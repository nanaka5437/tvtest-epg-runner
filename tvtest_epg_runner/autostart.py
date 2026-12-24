"""Start the runner when the user logs on.

A logon entry, not a service: the tray icon needs a desktop, and the event
that cancels a capture lives in the session namespace, so the runner has to
be in the same session as the TVTest it starts.
"""

from __future__ import annotations

import logging
import os
import sys
import winreg

logger = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "TVTestEpgRunner"

# パッケージの1つ上、リポジトリのルートに置いてある入口
LAUNCHER = "run.pyw"


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def launcher_path():
    """What the logon entry runs: the exe itself, or the launcher script."""
    if is_frozen():
        return os.path.abspath(sys.executable)
    package_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(package_dir), LAUNCHER)


def interpreter_path():
    """pythonw.exe を選ぶ (コンソールを出さないため)"""
    executable = sys.executable or ""
    directory, name = os.path.split(executable)
    if name.lower() == "python.exe":
        windowed = os.path.join(directory, "pythonw.exe")
        if os.path.isfile(windowed):
            return windowed
    return executable


def command(config_path=None):
    line = f'"{launcher_path()}"'
    if not is_frozen():
        line = f'"{interpreter_path()}" {line}'
    if config_path:
        line += f' -c "{os.path.abspath(config_path)}"'
    return line


def _registered_value():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
            return str(value)
    except FileNotFoundError:
        return None
    except OSError as error:
        logger.warning("自動起動の設定を読めません: %s", error)
        return None


def is_enabled():
    """True when the logon entry points at this copy of the runner."""
    value = _registered_value()
    if value is None:
        return False
    # Python の場所が変わっただけなら登録は残っている。無効と見せると、
    # 設定を保存しただけで登録が消えてしまう。
    return launcher_path().lower() in value.lower()


def _is_current(config_path):
    """True when the entry is exactly what :func:`enable` would write."""
    value = _registered_value()
    return value is not None and value.strip().lower() == command(config_path).lower()


def enable(config_path=None):
    if not os.path.isfile(launcher_path()):
        raise OSError(f"起動用のファイルがありません: {launcher_path()}")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command(config_path))
    logger.info("ログオン時に起動するようにしました。(%s)", command(config_path))


def disable():
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.DeleteValue(key, VALUE_NAME)
    except FileNotFoundError:
        return False
    logger.info("ログオン時の起動をやめました。")
    return True


def apply(enabled, config_path=None):
    """Make the logon entry match ``enabled``; returns True when it changed."""
    if enabled:
        if _is_current(config_path):
            return False
        if config_path:
            enable(config_path)
        else:
            enable()
        return True
    return disable()
