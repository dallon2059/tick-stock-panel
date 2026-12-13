"""MySQL 写入 — 幂等 upsert, 不持有长事务。

驱动按需导入: 未安装时给出明确安装提示, 不让整个后端启动失败。
表名/库名在配置层已做标识符校验, 这里仍用反引号包裹, 避免拼进 SQL 结构。
"""
from __future__ import annotations

import importlib.util
from datetime import datetime

from app.custom.mysql_export.config import ExportConfig
from app.custom.mysql_export.errors import MissingDriver, MySqlUnavailable

_DDL = """
CREATE TABLE IF NOT EXISTS `{table}` (
  `symbol`     VARCHAR(16)  CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT '标的代码',
  `dt`         DATETIME     NOT NULL COMMENT '北京时间墙钟, 分钟K结束时刻',
  `open`       DECIMAL(10,4) NOT NULL COMMENT '开盘价, 存储价(原始价)',
  `high`       DECIMAL(10,4) NOT NULL COMMENT '最高价',
  `low`        DECIMAL(10,4) NOT NULL COMMENT '最低价',
  `close`      DECIMAL(10,4) NOT NULL COMMENT '收盘价',
  `volume`     BIGINT UNSIGNED NULL COMMENT '成交量(股), 源为手时已乘100',
  `amount`     DECIMAL(20,4) NULL COMMENT '成交额(元)',
  `source`     VARCHAR(32)  NULL COMMENT '写入方标记',
  `updated_at` DATETIME     NOT NULL COMMENT '写入时间',
  PRIMARY KEY (`symbol`, `dt`),
  KEY `idx_dt` (`dt`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='分钟K线 (tick-stock-panel 导出)'
"""

_UPSERT = """
INSERT INTO `{table}` (symbol, dt, open, high, low, close, volume, amount, source, updated_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
  open = VALUES(open), high = VALUES(high), low = VALUES(low), close = VALUES(close),
  volume = VALUES(volume), amount = VALUES(amount), source = VALUES(source), updated_at = VALUES(updated_at)
"""


def driver_available() -> bool:
    return importlib.util.find_spec("pymysql") is not None


class MySQLWriter:
    def __init__(self, config: ExportConfig, *, source: str = "tickstock-panel", batch_size: int = 1000) -> None:
        self.config = config
        self.source = source
        self.batch_size = max(1, batch_size)
        self._conn = None

    def __enter__(self) -> "MySQLWriter":
        self._connect()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _connect(self) -> None:
        if not driver_available():
            raise MissingDriver("缺少 MySQL 驱动 pymysql, 请在后端环境执行: uv pip install pymysql")
        import pymysql

        try:
            self._conn = pymysql.connect(
                host=self.config.host,
                port=self.config.port,
                user=self.config.user,
                password=self.config.password,
                database=self.config.database,
                charset="utf8mb4",
                autocommit=False,
                connect_timeout=5,
            )
        except Exception as exc:  # noqa: BLE001 — 统一转成可展示的连接失败
            raise MySqlUnavailable(f"连接 MySQL 失败 ({self.config.target()}): {exc}") from exc

    def ensure_table(self) -> None:
        with self._cursor() as cur:
            cur.execute(_DDL.format(table=self.config.table))
        self._conn.commit()

    def max_datetime(self, symbols: list[str]) -> dict[str, datetime]:
        if not symbols:
            return {}
        placeholders = ", ".join(["%s"] * len(symbols))
        sql = f"SELECT symbol, MAX(dt) FROM `{self.config.table}` WHERE symbol IN ({placeholders}) GROUP BY symbol"
        with self._cursor() as cur:
            cur.execute(sql, symbols)
            return {str(row[0]): row[1] for row in cur.fetchall() if row[1] is not None}

    def upsert(self, rows: list[tuple], *, updated_at: datetime) -> int:
        if not rows:
            return 0
        sql = _UPSERT.format(table=self.config.table)
        payload = [(*row, self.source, updated_at) for row in rows]
        written = 0
        with self._cursor() as cur:
            for start in range(0, len(payload), self.batch_size):
                batch = payload[start:start + self.batch_size]
                try:
                    cur.executemany(sql, batch)
                    self._conn.commit()
                except Exception as exc:  # noqa: BLE001 — 写入失败必须显式上报
                    self._conn.rollback()
                    raise MySqlUnavailable(f"写入 MySQL 失败 (已写入 {written} 行): {exc}") from exc
                written += len(batch)
        return written

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def _cursor(self):
        if self._conn is None:
            self._connect()
        return _CursorContext(self._conn)


class _CursorContext:
    """薄包装: 复用同一连接, 用完关闭游标 (连接由 writer 持有)。"""

    def __init__(self, conn) -> None:
        self._conn = conn
        self._cursor = conn.cursor()

    def __enter__(self):
        return self._cursor

    def __exit__(self, *_exc) -> None:
        self._cursor.close()
