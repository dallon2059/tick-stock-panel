"""导出编排 — 水位增量、校验、幂等写入、运行状态落盘。

水位以 MySQL 的 MAX(dt) 为准 (不是本地状态文件), 因此换机器、重装、
手工清表后都能自动重新对齐; overlap_days 覆盖数据源事后修正。
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from app.custom.mysql_export.config import ExportConfig, load_config
from app.custom.mysql_export.errors import ExportBusy, ExportError
from app.custom.mysql_export.reader import normalize_minute_rows, read_minute_bars
from app.custom.mysql_export.writer import MySQLWriter
from app.market_time import CN_TZ, cn_today
from app.services.fs_utils import atomic_write_text
from app.services.minute_adjust import minute_basis_is_raw

logger = logging.getLogger(__name__)

_STATE_DIR = "mysql_export"
_STATE_FILE = "state.json"
_LOCK = threading.Lock()


def run_export(
    data_dir: Path | str,
    *,
    config: ExportConfig | None = None,
    symbols: list[str] | None = None,
    start: date | None = None,
    end: date | None = None,
    writer: MySQLWriter | None = None,
    today: date | None = None,
) -> dict:
    """执行一次导出并返回统计。同一时刻只允许一个任务。"""
    if not _LOCK.acquire(blocking=False):
        raise ExportBusy("已有导出任务在运行, 请稍后重试")
    try:
        return _run(data_dir, config=config, symbols=symbols, start=start, end=end, writer=writer, today=today)
    finally:
        _LOCK.release()


def _run(
    data_dir: Path | str,
    *,
    config: ExportConfig | None,
    symbols: list[str] | None,
    start: date | None,
    end: date | None,
    writer: MySQLWriter | None,
    today: date | None,
) -> dict:
    cfg = config or load_config(data_dir)
    chosen = _normalize_symbols(symbols or list(cfg.symbols))
    if not chosen:
        raise ExportError("未指定标的: 请在 data/mysql_export.json 的 symbols 填写, 或在请求体传 symbols")

    basis_raw = minute_basis_is_raw(data_dir)
    if not basis_raw and not cfg.allow_legacy_basis:
        raise ExportError(
            "分钟分区仍是旧的复权基准 (缺少 .raw_basis)。"
            "请先执行 POST /api/kline/minute-migrate 完成原始基准迁移再导出; "
            "若只是临时验证, 可在配置里设 allow_legacy_basis=true。"
        )

    end_date = end or today or cn_today()
    if start is not None and start > end_date:
        raise ExportError("开始日期不能晚于结束日期")

    own_writer = writer is None
    target = writer or MySQLWriter(cfg)
    try:
        target.ensure_table()
        watermark = target.max_datetime(chosen)
        starts = {
            symbol: start or _incremental_start(watermark.get(symbol), end_date, cfg)
            for symbol in chosen
        }
        read_start = min(starts.values())
        frame = read_minute_bars(data_dir, chosen, read_start, end_date)
        rows, dropped = normalize_minute_rows(frame, volume_to_shares=cfg.volume_to_shares)
        updated_at = datetime.now(CN_TZ).replace(tzinfo=None)
        written = target.upsert(rows, updated_at=updated_at)

        stats = {
            "symbols": chosen,
            "start": read_start.isoformat(),
            "end": end_date.isoformat(),
            "rows_read": frame.height,
            "rows_written": written,
            "rows_dropped": dropped,
            "target": cfg.target(),
            "basis": "raw" if basis_raw else "legacy_forward",
            "volume_to_shares": cfg.volume_to_shares,
            "watermark": {
                symbol: value.isoformat(sep=" ", timespec="seconds")
                for symbol, value in watermark.items()
            },
            "finished_at": updated_at.isoformat(sep=" ", timespec="seconds"),
        }
        write_state(data_dir, {"last_run": stats})
        logger.info(
            "mysql export: %s 行 (%s ~ %s) -> %s, 水位 %s",
            written, read_start, end_date, cfg.target(), stats["watermark"],
        )
        return stats
    finally:
        if own_writer:
            target.close()


def _normalize_symbols(values: list[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        symbol = str(value or "").strip().upper()
        if symbol and symbol not in seen:
            seen.append(symbol)
    return seen


def _incremental_start(watermark: datetime | None, end: date, config: ExportConfig) -> date:
    if watermark is None:
        return end - timedelta(days=config.lookback_days)
    return min(end, watermark.date() - timedelta(days=config.overlap_days))


def state_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / _STATE_DIR / _STATE_FILE


def read_state(data_dir: Path | str) -> dict:
    path = state_path(data_dir)
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def write_state(data_dir: Path | str, payload: dict) -> None:
    path = state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2))


def record_failure(data_dir: Path | str, message: str) -> None:
    """定时任务失败也留痕, 让状态接口能看到原因。"""
    state = read_state(data_dir)
    state["last_error"] = {
        "at": datetime.now(CN_TZ).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds"),
        "message": message[:500],
    }
    write_state(data_dir, state)
