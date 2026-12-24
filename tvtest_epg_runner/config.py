"""Load and validate the runner's TOML configuration."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from datetime import time as clock_time

from .util import parse_duration


class ConfigError(Exception):
    pass


@dataclass
class DriverConfig:
    name: str
    timeout: int = 40 * 60
    min_window: int = 10 * 60
    enabled: bool = True
    instances: int = 1      # 同時に走らせる本数
    channels: str = ""      # 対象の範囲 (/epgcapturech と同じ書式、空で全部)
    idle: int = 0           # 番組表が増えなくなってから次のチャンネルへ移るまで


@dataclass
class EdcbConfig:
    enabled: bool = True
    url: str = "http://127.0.0.1:5510"
    guard: int = 10 * 60
    poll: int = 30
    timeout: int = 10
    default_start_margin: int = 30
    default_end_margin: int = 30
    required: bool = True


@dataclass
class PriorityConfig:
    enabled: bool = True       # 最終取得が古い順に選ぶ
    use_addon: bool = True     # アドオンの最終更新も参照する
    reserve: int = 120         # 制限時間から差し引く余裕
    min_age: int = 6 * 3600    # これより新しいチャンネルは取り直さない


@dataclass
class ServerConfig:
    """内蔵の EPG 共有サーバ (Home Assistant が無い環境向け)"""

    enabled: bool = False
    api_port: int = 8077      # TVTest が接続するポート
    ui_port: int = 8099       # ブラウザで番組表を見るポート (0 で無効)
    token: str = ""
    data_dir: str = ""
    retention_days: int = 14


@dataclass
class AddonConfig:
    url: str = ""
    token: str = ""
    name: str = "epg-runner"
    timeout: int = 10


@dataclass
class Config:
    exe: str
    extra_args: list = field(default_factory=lambda: ["/log"])
    drivers: list = field(default_factory=list)
    times: list = field(default_factory=list)
    every: int | None = None
    run_at_start: bool = False
    edcb: EdcbConfig = field(default_factory=EdcbConfig)
    priority: PriorityConfig = field(default_factory=PriorityConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    addon: AddonConfig = field(default_factory=AddonConfig)
    log_file: str = ""
    log_level: str = "INFO"
    state_dir: str = ""
    history_file: str = ""
    path: str = ""

    @property
    def enabled_drivers(self):
        return [driver for driver in self.drivers if driver.enabled]


def default_config_path():
    override = os.environ.get("TVTEST_EPG_RUNNER_CONFIG")
    if override:
        return override
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "TVTestEpgRunner", "config.toml")


def load(path=None):
    path = path or default_config_path()
    if not os.path.isfile(path):
        raise ConfigError(f"設定ファイルがありません: {path}")

    try:
        # メモ帳などが付ける BOM は読み飛ばす
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = tomllib.loads(handle.read())
    except UnicodeDecodeError as error:
        raise ConfigError(
            f"設定ファイルの文字コードが UTF-8 ではありません: {path}") from error
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"設定ファイルを読めません: {error}") from error

    tvtest = data.get("tvtest", {})
    if not isinstance(tvtest, dict):
        raise ConfigError("[tvtest] の形式が不正です。")
    exe = tvtest.get("exe", "")
    if not isinstance(exe, str) or not exe:
        raise ConfigError("[tvtest] の exe に TVTest.exe のパスを指定してください。")
    if not os.path.isfile(exe):
        raise ConfigError(f"TVTest.exe が見つかりません: {exe}")

    raw_extra_args = tvtest.get("extra_args", ["/log"])
    if not isinstance(raw_extra_args, list) or not all(
        isinstance(arg, str) for arg in raw_extra_args
    ):
        raise ConfigError("[tvtest] の extra_args は文字列の配列で指定してください。")

    raw_drivers = data.get("driver", [])
    if not isinstance(raw_drivers, list):
        raise ConfigError("[[driver]] の形式が不正です。")
    drivers = []
    for entry in raw_drivers:
        if not isinstance(entry, dict):
            raise ConfigError("[[driver]] の形式が不正です。")
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            raise ConfigError("[[driver]] には name が必要です。")
        drivers.append(DriverConfig(
            name=name,
            timeout=_duration(entry.get("timeout"), 40 * 60, f"[[driver]] ({name}) の timeout", minimum=1),
            min_window=_duration(entry.get("min_window"), 10 * 60, f"[[driver]] ({name}) の min_window", minimum=0),
            enabled=_boolean(entry, "enabled", True, "[[driver]]"),
            instances=max(1, _integer(entry.get("instances", 1), f"[[driver]] ({name}) の instances")),
            channels=str(entry.get("channels", "")).strip(),
            idle=_duration(entry.get("idle"), 0, f"[[driver]] ({name}) の idle", minimum=0),
        ))
    active_names = set()
    for driver in drivers:
        if driver.enabled:
            if driver.name.lower() in active_names:
                raise ConfigError(f"有効なドライバーが重複しています: {driver.name}")
            active_names.add(driver.name.lower())
    if not drivers:
        raise ConfigError("[[driver]] を少なくとも1つ指定してください。")

    schedule = data.get("schedule", {})
    if not isinstance(schedule, dict):
        raise ConfigError("[schedule] の形式が不正です。")
    raw_times = schedule.get("times", [])
    if not isinstance(raw_times, list):
        raise ConfigError("[schedule] の times は配列で指定してください。")
    times = [_parse_clock(value) for value in raw_times]
    # 0 は「間隔を指定しない」と同じに扱う
    every = _duration(schedule.get("every"), None, "[schedule] の every", minimum=0)
    if not times and not every:
        raise ConfigError("[schedule] に times か every のどちらかを指定してください。")
    if times and every:
        raise ConfigError("[schedule] の times と every は同時に指定できません。")

    edcb_data = data.get("edcb", {})
    if not isinstance(edcb_data, dict):
        raise ConfigError("[edcb] の形式が不正です。")
    edcb = EdcbConfig(
        enabled=_boolean(edcb_data, "enabled", True, "[edcb]"),
        url=_string_value(edcb_data, "url", EdcbConfig.url, "[edcb]"),
        guard=_duration(edcb_data.get("guard"), EdcbConfig.guard, "[edcb] の guard", minimum=0),
        poll=_duration(edcb_data.get("poll"), EdcbConfig.poll, "[edcb] の poll", minimum=1),
        timeout=_duration(edcb_data.get("timeout"), EdcbConfig.timeout, "[edcb] の timeout", minimum=1),
        default_start_margin=_duration(
            edcb_data.get("default_start_margin"),
            EdcbConfig.default_start_margin,
            "[edcb] の default_start_margin",
            minimum=0,
        ),
        default_end_margin=_duration(
            edcb_data.get("default_end_margin"),
            EdcbConfig.default_end_margin,
            "[edcb] の default_end_margin",
            minimum=0,
        ),
        required=_boolean(edcb_data, "required", True, "[edcb]"),
    )

    priority_data = data.get("priority", {})
    if not isinstance(priority_data, dict):
        raise ConfigError("[priority] の形式が不正です。")
    priority = PriorityConfig(
        enabled=_boolean(priority_data, "enabled", True, "[priority]"),
        use_addon=_boolean(priority_data, "use_addon", True, "[priority]"),
        reserve=_duration(priority_data.get("reserve"), PriorityConfig.reserve, "[priority] の reserve", minimum=0),
        min_age=_duration(priority_data.get("min_age"), PriorityConfig.min_age, "[priority] の min_age", minimum=0),
    )

    server_data = data.get("server", {})
    if not isinstance(server_data, dict):
        raise ConfigError("[server] の形式が不正です。")
    api_port = _integer(
        server_data.get("api_port", ServerConfig.api_port),
        "[server] の api_port",
        minimum=1,
        maximum=65535,
    )
    ui_port = _integer(
        server_data.get("ui_port", ServerConfig.ui_port),
        "[server] の ui_port",
        minimum=0,
        maximum=65535,
    )
    server_enabled = _boolean(server_data, "enabled", False, "[server]")
    # 使わないサーバの設定で起動を止めない
    if server_enabled and ui_port > 0 and api_port == ui_port:
        raise ConfigError("[server] の api_port と ui_port に同じポートは指定できません。")
    server = ServerConfig(
        enabled=server_enabled,
        api_port=api_port,
        ui_port=ui_port,
        token=str(server_data.get("token", "")),
        data_dir=str(server_data.get("data_dir", "")).strip(),
        retention_days=_integer(
            server_data.get("retention_days", ServerConfig.retention_days),
            "[server] の retention_days",
            minimum=0,      # 0 は古い EPG を削除しない
        ),
    )

    addon_data = data.get("addon", {})
    if not isinstance(addon_data, dict):
        raise ConfigError("[addon] の形式が不正です。")
    addon = AddonConfig(
        url=_string_value(addon_data, "url", "", "[addon]"),
        token=str(addon_data.get("token", "")),
        name=str(addon_data.get("name", AddonConfig.name)),
        timeout=_duration(addon_data.get("timeout"), AddonConfig.timeout, "[addon] の timeout", minimum=1),
    )

    log_data = data.get("log", {})
    if not isinstance(log_data, dict):
        raise ConfigError("[log] の形式が不正です。")
    log_file = _string_value(log_data, "file", "", "[log]") or os.path.join(
        os.path.dirname(os.path.abspath(path)), "runner.log")
    log_level = str(log_data.get("level", "INFO")).upper()
    log_level = _LOG_LEVEL_ALIASES.get(log_level, log_level)
    if log_level not in _VALID_LOG_LEVELS:
        raise ConfigError(
            f"[log] の level が不正です: {log_level!r} "
            f"({', '.join(sorted(_VALID_LOG_LEVELS))})"
        )

    if not server.data_dir:
        server.data_dir = os.path.join(
            os.path.dirname(os.path.abspath(log_file)), "epg")

    return Config(
        exe=exe,
        extra_args=list(raw_extra_args),
        drivers=drivers,
        times=times,
        every=every,
        run_at_start=_boolean(schedule, "run_at_start", False, "[schedule]"),
        edcb=edcb,
        priority=priority,
        server=server,
        addon=addon,
        log_file=log_file,
        log_level=log_level,
        state_dir=os.path.dirname(os.path.abspath(log_file)),
        history_file=os.path.join(
            os.path.dirname(os.path.abspath(log_file)), "history.json"),
        path=os.path.abspath(path),
    )


_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
# logging が受け付ける別名。設定画面の選択肢に合うよう正式な名前に直す
_LOG_LEVEL_ALIASES = {"WARN": "WARNING", "FATAL": "CRITICAL"}


def _duration(value, default, label, *, minimum=0):
    try:
        seconds = parse_duration(value, default)
    except (ValueError, TypeError) as error:
        raise ConfigError(f"{label} の指定が不正です: {value!r}") from error
    if seconds is not None and seconds < minimum:
        raise ConfigError(f"{label} は {minimum} 秒以上で指定してください。")
    return seconds


def _boolean(section, key, default, label):
    value = section.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{label} の {key} は true または false で指定してください。")
    return value


def _string_value(section, key, default, label):
    value = section.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"{label} の {key} は文字列で指定してください: {value!r}")
    return value


def _integer(value, label, *, minimum=None, maximum=None):
    if isinstance(value, bool):
        raise ConfigError(f"{label} は整数で指定してください: {value!r}")
    try:
        number = int(value)
    except (ValueError, TypeError) as error:
        raise ConfigError(f"{label} は整数で指定してください: {value!r}") from error
    if minimum is not None and number < minimum:
        raise ConfigError(f"{label} は {minimum} 以上で指定してください。")
    if maximum is not None and number > maximum:
        raise ConfigError(f"{label} は {maximum} 以下で指定してください。")
    return number


def _parse_clock(value):
    text = str(value).strip()
    try:
        hour, minute = text.split(":")
        return clock_time(int(hour), int(minute))
    except ValueError as error:
        raise ConfigError(f"時刻の指定が不正です: {value!r} (HH:MM 形式)") from error


# -- 設定の書き出し --------------------------------------------------------
#
# tomllib は読み込み専用なので、値を差し込んだテンプレートを書き出す。設定
# ファイルを手で開いたときに説明が残るように、コメントごと組み立てる。

TEMPLATE = """# TVTest EPG Runner の設定
# 設定画面から保存すると、このファイルは書き換えられます。

[tvtest]
# 番組表取得専用の TVTest。視聴用とは別のフォルダを使ってください。
exe = {exe}
extra_args = {extra_args}

{drivers}
[schedule]
{schedule}
# 起動直後にも1回実行する場合は true。
run_at_start = {run_at_start}

[priority]
# 最終取得が古いチャンネルから順に取得します。
enabled = {priority_enabled}
# 他の TVTest が更新した分も踏まえるため、アドオンの最終更新時刻も見ます。
use_addon = {priority_use_addon}
# 1回の取得に詰め込みすぎないよう、制限時間から差し引く余裕。
reserve = {priority_reserve}
# これより新しいチャンネルは取り直しません。空き枠が余っても取りに行かないので、
# 短い間隔で実行しても同じチャンネルを繰り返し取得することがありません。
min_age = {priority_min_age}

[edcb]
# false にすると、EDCB の予約や空きチューナー数を確認せずに取得します。
enabled = {edcb_enabled}
# EpgTimerSrv の HTTP サーバ (EnableHttpSrv=1 / HttpPort)。
url = {edcb_url}
# 予約のこれだけ手前で取得をやめます。EDCB の NGEpgCapTime と同じ考え方です。
guard = {edcb_guard}
# 実行中に予約を確認する間隔。
poll = {edcb_poll}
timeout = {edcb_timeout}
# 予約に個別マージンがないときに使う既定値。
default_start_margin = {edcb_start_margin}
default_end_margin = {edcb_end_margin}
# true にすると、EDCB に問い合わせできないときは取得しません。
# (このPCの EpgTimerSrv が起動していないときは録画も無いので、そのまま取得します)
required = {edcb_required}

[server]
# Home Assistant が無い環境向けに、EPG 共有サーバをこのアプリの中で動かします。
# LAN の TVTest からは http://<このPC>:<api_port> を指定します。
enabled = {server_enabled}
api_port = {server_api_port}
# ブラウザで番組表を見るポート (0 で無効)。
ui_port = {server_ui_port}
# 空にすると、ポートに届く相手は誰でも読み書きできます。
token = {server_token}
# EPG の保管先 (空ならログと同じ場所の epg)。
data_dir = {server_data_dir}
retention_days = {server_retention_days}

[addon]
# Home Assistant の TVTest EPG Sync アドオン。空にすると通知しません。
url = {addon_url}
token = {addon_token}
name = {addon_name}
timeout = {addon_timeout}

[log]
{log_file}level = {log_level}
"""

DRIVER_TEMPLATE = """[[driver]]
name = {name}
# 取得の制限時間。EDCB の予約が近ければ自動で短くなります。
timeout = {timeout}
# 予約までこれ未満しか空きがなければスキップします。
min_window = {min_window}
# 同時に走らせる本数。EDCB の空きチューナー数まで自動で下がります。
instances = {instances}
# 対象にするチャンネル (/epgcapturech と同じ書式、空で全部)。
channels = {channels}
# 番組表が増えなくなってから次のチャンネルへ移るまでの時間。完了と判定できない
# ストリーム(4K/8K など)で、チャンネルごとの上限まで待たずに済みます。0 で無効。
idle = {idle}
enabled = {enabled}
"""


def duration_text(seconds):
    """Render seconds the way the configuration file writes them."""
    seconds = int(seconds)
    if seconds <= 0:
        return "0s"
    parts = []
    for unit, size in (("h", 3600), ("m", 60), ("s", 1)):
        amount, seconds = divmod(seconds, size)
        if amount:
            parts.append(f"{amount}{unit}")
    return "".join(parts)


def values_from(config):
    """The editable values of a loaded configuration, as the dialog wants them."""
    return {
        "exe": config.exe,
        "extra_args": list(config.extra_args),
        "drivers": [
            {
                "name": driver.name,
                "timeout": duration_text(driver.timeout),
                "min_window": duration_text(driver.min_window),
                "instances": driver.instances,
                "channels": driver.channels,
                "idle": duration_text(driver.idle) if driver.idle else "0s",
                "enabled": driver.enabled,
            }
            for driver in config.drivers
        ],
        "times": [f"{entry:%H:%M}" for entry in config.times],
        "every": duration_text(config.every) if config.every else "",
        "run_at_start": config.run_at_start,
        "priority": {
            "enabled": config.priority.enabled,
            "use_addon": config.priority.use_addon,
            "reserve": duration_text(config.priority.reserve),
            "min_age": duration_text(config.priority.min_age),
        },
        "edcb": {
            "enabled": config.edcb.enabled,
            "url": config.edcb.url,
            "guard": duration_text(config.edcb.guard),
            "poll": duration_text(config.edcb.poll),
            "timeout": duration_text(config.edcb.timeout),
            "default_start_margin": duration_text(config.edcb.default_start_margin),
            "default_end_margin": duration_text(config.edcb.default_end_margin),
            "required": config.edcb.required,
        },
        "server": {
            "enabled": config.server.enabled,
            "api_port": config.server.api_port,
            "ui_port": config.server.ui_port,
            "token": config.server.token,
            "data_dir": "" if _is_default_data_dir(config) else config.server.data_dir,
            "retention_days": config.server.retention_days,
        },
        "addon": {
            "url": config.addon.url,
            "token": config.addon.token,
            "name": config.addon.name,
            "timeout": duration_text(config.addon.timeout),
        },
        "log_file": "" if _is_default_log(config) else config.log_file,
        "log_level": config.log_level,
    }


def _is_default_data_dir(config):
    default = os.path.join(
        os.path.dirname(os.path.abspath(config.log_file)), "epg")
    return os.path.normcase(config.server.data_dir) == os.path.normcase(default)


def _is_default_log(config):
    default = os.path.join(
        os.path.dirname(os.path.abspath(config.path)), "runner.log")
    return os.path.normcase(config.log_file) == os.path.normcase(default)


def render(values):
    drivers = "".join(
        DRIVER_TEMPLATE.format(
            name=_string(driver["name"]),
            timeout=_string(driver["timeout"]),
            min_window=_string(driver["min_window"]),
            instances=int(driver["instances"]),
            channels=_string(driver["channels"]),
            idle=_string(driver["idle"]),
            enabled=_bool(driver["enabled"]),
        ) + "\n"
        for driver in values["drivers"]
    )

    if values.get("every"):
        schedule = (
            "# 前回の実行からこの間隔で繰り返します。\n"
            f"every = {_string(values['every'])}\n"
        )
    else:
        times = ", ".join(_string(entry) for entry in values["times"])
        schedule = f"# 毎日この時刻に実行します。\ntimes = [{times}]\n"

    log_file = ""
    if values.get("log_file"):
        log_file = f"file = {_string(values['log_file'])}\n"

    edcb = values["edcb"]
    priority = values["priority"]
    server = values["server"]
    addon = values["addon"]
    return TEMPLATE.format(
        priority_enabled=_bool(priority["enabled"]),
        priority_use_addon=_bool(priority["use_addon"]),
        priority_reserve=_string(priority["reserve"]),
        priority_min_age=_string(priority["min_age"]),
        server_enabled=_bool(server["enabled"]),
        server_api_port=int(server["api_port"]),
        server_ui_port=int(server["ui_port"]),
        server_token=_string(server["token"]),
        server_data_dir=_string(server["data_dir"]),
        server_retention_days=int(server["retention_days"]),
        exe=_string(values["exe"]),
        extra_args="[" + ", ".join(_string(a) for a in values["extra_args"]) + "]",
        drivers=drivers,
        schedule=schedule,
        run_at_start=_bool(values["run_at_start"]),
        edcb_enabled=_bool(edcb.get("enabled", True)),
        edcb_url=_string(edcb["url"]),
        edcb_guard=_string(edcb["guard"]),
        edcb_poll=_string(edcb["poll"]),
        edcb_timeout=_string(edcb["timeout"]),
        edcb_start_margin=_string(edcb["default_start_margin"]),
        edcb_end_margin=_string(edcb["default_end_margin"]),
        edcb_required=_bool(edcb["required"]),
        addon_url=_string(addon["url"]),
        addon_token=_string(addon["token"]),
        addon_name=_string(addon["name"]),
        addon_timeout=_string(addon["timeout"]),
        log_file=log_file,
        log_level=_string(values["log_level"]),
    )


def save(values, path):
    """Write the values and load them back, so a bad edit never lands.

    Returns the freshly loaded configuration.
    """
    text = render(values)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)

    temporary = path + ".new"
    with open(temporary, "w", encoding="utf-8", newline="\r\n") as file:
        file.write(text)
    try:
        load(temporary)
        os.replace(temporary, path)
    except Exception:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise
    return load(path)


_BASIC_ESCAPES = {
    "\\": "\\\\",
    '"': '\\"',
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}


def _string(value):
    text = "" if value is None else str(value)
    needs_basic = any(
        ch == "'" or ord(ch) < 0x20 or ord(ch) == 0x7F
        for ch in text
    )
    if needs_basic:
        parts = []
        for ch in text:
            if ch in _BASIC_ESCAPES:
                parts.append(_BASIC_ESCAPES[ch])
            elif ord(ch) < 0x20 or ord(ch) == 0x7F:
                parts.append(f"\\u{ord(ch):04x}")
            else:
                parts.append(ch)
        return '"' + "".join(parts) + '"'
    # Windows のパスをそのまま書けるようリテラル文字列を使う
    return f"'{text}'"


def _bool(value):
    return "true" if value else "false"
