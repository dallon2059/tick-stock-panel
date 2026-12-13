"""成交记录存储 — MySQL `tsp.st_trade` (软删除)。

设计口径见 docs/stock-trading-console-requirements.md:
  - 只存事实 (方向/日期/时间/价格/数量/费用), 不存盈亏与复权价;
  - 软删除: 删除只写 deleted_at, 消费方统一读视图 v_st_trade_active;
  - MySQL 不可用时直接报错, 不回退本地 JSON, 避免两套数据漂移。
连接参数复用 mysql_export 的配置 (data/mysql_export.json / TSP_MYSQL_PASSWORD)。
"""
from __future__ import annotations

import math
import re
import threading
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from app.custom.mysql_export.config import ConfigError, load_config

_DB = "tsp"
_TABLE = "st_trade"
_SYMBOL_RE = re.compile(r"^[0-9A-Z]{4,12}(?:\.[A-Z]{2})?$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_SIDES = {"buy", "sell"}
_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY = False

_DDL_DATABASE = f"CREATE DATABASE IF NOT EXISTS `{_DB}` DEFAULT CHARACTER SET utf8mb4"
_DDL_TABLE = f"""
CREATE TABLE IF NOT EXISTS `{_DB}`.`{_TABLE}` (
  `id`         CHAR(12)        CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT '成交记录ID(TSP生成)',
  `symbol`     VARCHAR(16)     CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT '标的代码',
  `side`       ENUM('buy','sell') NOT NULL COMMENT '买卖方向',
  `trade_date` DATE            NOT NULL COMMENT '成交日期(北京时间)',
  `trade_time` TIME            NULL COMMENT '成交时间(北京时间墙钟)',
  `price`      DECIMAL(10,4)   NOT NULL COMMENT '成交价, 真实价不复权',
  `quantity`   BIGINT UNSIGNED NOT NULL COMMENT '成交数量(股)',
  `amount`     DECIMAL(20,4)   GENERATED ALWAYS AS (`price` * `quantity`) STORED COMMENT '成交金额(元)',
  `fee`        DECIMAL(12,4)   NOT NULL DEFAULT 0 COMMENT '费用(元)',
  `note`       VARCHAR(200)    NULL COMMENT '备注',
  `source`     VARCHAR(32)     NOT NULL DEFAULT 'tsp' COMMENT '写入方标记',
  `created_at` DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `deleted_at` DATETIME        NULL COMMENT '软删除时间, NULL=有效',
  PRIMARY KEY (`id`),
  KEY `idx_symbol_date` (`symbol`, `trade_date`, `trade_time`),
  KEY `idx_date` (`trade_date`),
  CONSTRAINT `ck_trade_price` CHECK (`price` > 0),
  CONSTRAINT `ck_trade_qty`   CHECK (`quantity` > 0),
  CONSTRAINT `ck_trade_fee`   CHECK (`fee` >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='人工成交记录(TSP写入)'
"""
_DDL_VIEW = f"""
CREATE OR REPLACE VIEW `{_DB}`.`v_st_trade_active` AS
SELECT `id`,`symbol`,`side`,`trade_date`,`trade_time`,`price`,`quantity`,`amount`,
       `fee`,`note`,`source`,`created_at`,`updated_at`
FROM `{_DB}`.`{_TABLE}`
WHERE `deleted_at` IS NULL
"""

_SELECT_COLUMNS = (
    "id, symbol, side, trade_date, trade_time, price, quantity, amount, fee, note, created_at"
)


class TradeDataError(ValueError):
    """记录内容非法或记录不存在。"""


class TradeStoreUnavailable(RuntimeError):
    """MySQL 不可用或写入失败。"""


def normalize_trade(raw: dict) -> dict:
    symbol = str(raw.get("symbol") or "").strip().upper()
    if not _SYMBOL_RE.match(symbol):
        raise TradeDataError(f"symbol 格式非法: {raw.get('symbol')!r}")
    side = str(raw.get("side") or "").strip().lower()
    if side not in _SIDES:
        raise TradeDataError("side 必须是 buy 或 sell")

    trade_date = _date(raw.get("trade_date"), "成交日期")
    trade_time = raw.get("trade_time")
    if trade_time in (None, ""):
        trade_time = None
    else:
        trade_time = str(trade_time).strip()
        if not _TIME_RE.match(trade_time):
            raise TradeDataError(f"成交时间必须是 HH:MM: {trade_time!r}")

    price = _positive_float(raw.get("price"), "成交价")
    quantity = _positive_int(raw.get("quantity"), "成交数量")

    fee = raw.get("fee")
    if fee in (None, ""):
        fee = 0.0
    else:
        fee = _non_negative_float(fee, "费用")

    note = str(raw.get("note") or "").strip()
    if len(note) > 200:
        raise TradeDataError("备注最多 200 字")

    return {
        "symbol": symbol,
        "side": side,
        "trade_date": trade_date,
        "trade_time": trade_time,
        "price": price,
        "quantity": quantity,
        "fee": fee,
        "note": note or None,
    }


class TradeStore:
    """按请求创建, 用完即关; 首次连接负责建库/建表/建视图。"""

    def __init__(self, data_dir: Path | str) -> None:
        self._data_dir = Path(data_dir)
        self._conn = None

    def __enter__(self) -> "TradeStore":
        self._connect()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def list_trades(self, symbol: str | None = None) -> list[dict]:
        conn = self._ensure()
        sql = (
            f"SELECT {_SELECT_COLUMNS} FROM `{_DB}`.`v_st_trade_active`"
            + (" WHERE symbol = %s" if symbol else "")
            + " ORDER BY trade_date, COALESCE(trade_time, '00:00:00'), created_at"
        )
        params = (symbol.strip().upper(),) if symbol else ()
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return [_row_to_record(row) for row in cur.fetchall()]

    def create(self, raw: dict) -> dict:
        record = normalize_trade(raw)
        trade_id = uuid.uuid4().hex[:12]
        conn = self._ensure()
        sql = (
            f"INSERT INTO `{_DB}`.`{_TABLE}` (id, symbol, side, trade_date, trade_time, price, quantity, fee, note)\n"
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
        )
        params = (
            trade_id, record["symbol"], record["side"], record["trade_date"],
            record["trade_time"], record["price"], record["quantity"], record["fee"], record["note"],
        )
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
            conn.commit()
        except Exception as exc:  # noqa: BLE001 — 统一转成可展示的存储失败
            conn.rollback()
            raise TradeStoreUnavailable(f"写入 MySQL 失败: {exc}") from exc
        return self._get(trade_id)

    def update(self, trade_id: str, raw: dict) -> dict:
        record = normalize_trade(raw)
        conn = self._ensure()
        sql = (
            f"UPDATE `{_DB}`.`{_TABLE}` SET symbol=%s, side=%s, trade_date=%s, trade_time=%s, "
            "price=%s, quantity=%s, fee=%s, note=%s WHERE id=%s AND deleted_at IS NULL"
        )
        params = (
            record["symbol"], record["side"], record["trade_date"], record["trade_time"],
            record["price"], record["quantity"], record["fee"], record["note"], trade_id,
        )
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                affected = cur.rowcount
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            raise TradeStoreUnavailable(f"更新 MySQL 失败: {exc}") from exc
        if affected == 0:
            raise TradeDataError(f"成交记录不存在: {trade_id}")
        return self._get(trade_id)

    def delete(self, trade_id: str) -> None:
        conn = self._ensure()
        sql = f"UPDATE `{_DB}`.`{_TABLE}` SET deleted_at=NOW() WHERE id=%s AND deleted_at IS NULL"
        try:
            with conn.cursor() as cur:
                cur.execute(sql, (trade_id,))
                affected = cur.rowcount
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            raise TradeStoreUnavailable(f"删除 MySQL 记录失败: {exc}") from exc
        if affected == 0:
            raise TradeDataError(f"成交记录不存在: {trade_id}")

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def _get(self, trade_id: str) -> dict:
        conn = self._ensure()
        sql = f"SELECT {_SELECT_COLUMNS} FROM `{_DB}`.`v_st_trade_active` WHERE id = %s"
        with conn.cursor() as cur:
            cur.execute(sql, (trade_id,))
            row = cur.fetchone()
        if row is None:
            raise TradeDataError(f"成交记录不存在: {trade_id}")
        return _row_to_record(row)

    def _ensure(self):
        if self._conn is None:
            self._connect()
        return self._conn

    def _connect(self) -> None:
        try:
            cfg = load_config(self._data_dir)
        except ConfigError as exc:
            raise TradeStoreUnavailable(f"MySQL 配置不可用: {exc}") from exc
        try:
            import pymysql
        except ImportError as exc:
            raise TradeStoreUnavailable("缺少 MySQL 驱动 pymysql, 请执行: uv pip install pymysql") from exc
        try:
            conn = pymysql.connect(
                host=cfg.host,
                port=cfg.port,
                user=cfg.user,
                password=cfg.password,
                charset="utf8mb4",
                autocommit=False,
                connect_timeout=5,
            )
            with conn.cursor() as cur:
                cur.execute("SET time_zone = '+08:00'")
            self._conn = conn
        except Exception as exc:  # noqa: BLE001
            raise TradeStoreUnavailable(f"连接 MySQL 失败: {exc}") from exc
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        global _SCHEMA_READY
        if _SCHEMA_READY:
            return
        with _SCHEMA_LOCK:
            if _SCHEMA_READY:
                return
            try:
                with self._conn.cursor() as cur:
                    cur.execute(_DDL_DATABASE)
                    cur.execute(_DDL_TABLE)
                    cur.execute(_DDL_VIEW)
                self._conn.commit()
                _SCHEMA_READY = True
            except Exception as exc:  # noqa: BLE001
                raise TradeStoreUnavailable(f"初始化 tsp.st_trade 失败: {exc}") from exc


def _row_to_record(row) -> dict:
    return {
        "id": str(row[0]),
        "symbol": str(row[1]),
        "side": str(row[2]),
        "trade_date": _as_date(row[3]),
        "trade_time": _as_time(row[4]),
        "price": float(row[5]),
        "quantity": int(row[6]),
        "amount": float(row[7]) if row[7] is not None else None,
        "fee": float(row[8] or 0),
        "note": row[9],
        "created_at": _as_datetime(row[10]),
    }


def _as_date(value) -> str:
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _as_time(value) -> str | None:
    if value is None:
        return None
    # pymysql 默认把 MySQL TIME 读成 timedelta, 需显式转 HH:MM
    if isinstance(value, timedelta):
        total = int(value.total_seconds())
        return f"{total // 3600:02d}:{total % 3600 // 60:02d}"
    if hasattr(value, "strftime"):
        return value.strftime("%H:%M")
    return str(value)[:5]


def _as_datetime(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    return str(value)


def _date(value: object, label: str) -> str:
    text = str(value or "").strip()
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        raise TradeDataError(f"{label}必须是 YYYY-MM-DD: {value!r}") from None
    return parsed.isoformat()


def _positive_float(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TradeDataError(f"{label}必须是正数")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise TradeDataError(f"{label}必须是正数")
    return number


def _non_negative_float(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TradeDataError(f"{label}不能为负数")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise TradeDataError(f"{label}不能为负数")
    return number


def _positive_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise TradeDataError(f"{label}必须是正整数")
    return value
