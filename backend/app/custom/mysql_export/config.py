"""MySQL 导出配置 — 读取 data/mysql_export.json, 环境变量优先。

口令不写进仓库: 配置文件位于 data/(不入版本库), 也可用 TSP_MYSQL_PASSWORD 覆盖。
配置缺失时 enabled=False, 模块整体保持静默, 不影响核心功能。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

CONFIG_NAME = "mysql_export.json"
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_SYMBOL_RE = re.compile(r"^[0-9A-Z]{4,12}(?:\.[A-Z]{2})?$")
_DEFAULT_SCHEDULE = "15:40"


class ConfigError(ValueError):
    """配置内容非法; 调用方必须如实报错, 不得静默用默认值顶替。"""


@dataclass(frozen=True)
class ExportConfig:
    enabled: bool
    host: str
    port: int
    user: str
    password: str
    database: str
    table: str
    symbols: tuple[str, ...]
    schedule: str | None
    lookback_days: int
    overlap_days: int
    volume_to_shares: bool
    allow_legacy_basis: bool

    def target(self) -> str:
        return f"{self.user}@{self.host}:{self.port}/{self.database}.{self.table}"


def config_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / CONFIG_NAME


def load_config(data_dir: Path | str) -> ExportConfig:
    raw: dict = {}
    path = config_path(data_dir)
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"配置文件读取失败 {path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ConfigError(f"配置文件必须是 JSON 对象: {path}")
        raw = loaded

    env = os.environ
    host = str(env.get("TSP_MYSQL_HOST") or raw.get("host") or "127.0.0.1").strip()
    port = _bounded_int(env.get("TSP_MYSQL_PORT") or raw.get("port") or 3306, "port", 1, 65535)
    user = str(env.get("TSP_MYSQL_USER") or raw.get("user") or "root").strip()
    password = env.get("TSP_MYSQL_PASSWORD")
    if password is None:
        password = str(raw.get("password") or "")
    database = _identifier(env.get("TSP_MYSQL_DATABASE") or raw.get("database") or "stock_market", "database")
    table = _identifier(env.get("TSP_MYSQL_TABLE") or raw.get("table") or "st_bar_minute", "table")

    if not host:
        raise ConfigError("host 不能为空")
    if not user:
        raise ConfigError("user 不能为空")

    symbols = raw.get("symbols") or []
    if not isinstance(symbols, list):
        raise ConfigError("symbols 必须是数组")
    normalized: list[str] = []
    for item in symbols:
        symbol = str(item or "").strip().upper()
        if not symbol:
            continue
        if not _SYMBOL_RE.match(symbol):
            raise ConfigError(f"symbol 格式非法: {item!r}")
        normalized.append(symbol)

    schedule = raw.get("schedule", _DEFAULT_SCHEDULE)
    if schedule in (None, ""):
        schedule = None
    else:
        schedule = _schedule(str(schedule))

    return ExportConfig(
        enabled=bool(raw.get("enabled", False)),
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
        table=table,
        symbols=tuple(dict.fromkeys(normalized)),
        schedule=schedule,
        lookback_days=_bounded_int(raw.get("lookback_days", 30), "lookback_days", 1, 3650),
        overlap_days=_bounded_int(raw.get("overlap_days", 2), "overlap_days", 0, 30),
        volume_to_shares=bool(raw.get("volume_to_shares", True)),
        allow_legacy_basis=bool(raw.get("allow_legacy_basis", False)),
    )


def redact(config: ExportConfig) -> dict:
    """状态接口用的摘要 — 绝不返回口令。"""
    return {
        "enabled": config.enabled,
        "target": config.target(),
        "database": config.database,
        "table": config.table,
        "symbols": list(config.symbols),
        "schedule": config.schedule,
        "lookback_days": config.lookback_days,
        "overlap_days": config.overlap_days,
        "volume_to_shares": config.volume_to_shares,
        "allow_legacy_basis": config.allow_legacy_basis,
        "password_configured": bool(config.password),
    }


def _identifier(value: object, label: str) -> str:
    text = str(value or "").strip()
    if not _IDENT_RE.match(text):
        raise ConfigError(f"{label} 必须是合法标识符 (字母/数字/下划线, 不以数字开头): {value!r}")
    return text


def _bounded_int(value: object, label: str, low: int, high: int) -> int:
    if isinstance(value, bool):
        raise ConfigError(f"{label} 必须是整数")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{label} 必须是整数: {value!r}") from exc
    if not low <= number <= high:
        raise ConfigError(f"{label} 超出范围 [{low}, {high}]: {number}")
    return number


def _schedule(value: str) -> str:
    text = value.strip()
    parts = text.split(":")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ConfigError(f"schedule 必须是 HH:MM: {value!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ConfigError(f"schedule 时间非法: {value!r}")
    return f"{hour:02d}:{minute:02d}"
