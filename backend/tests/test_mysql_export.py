"""MySQL 分钟导出 — 配置、归一化、fail-closed 与批量 upsert 契约测试。"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from types import SimpleNamespace

from app.custom.mysql_export.config import ConfigError, ExportConfig, load_config
from app.custom.mysql_export.errors import ExportError
from app.custom.mysql_export.exporter import read_state, run_export
from app.custom.mysql_export.reader import normalize_minute_rows
from app.custom.mysql_export.routes import build_router
from app.custom.mysql_export.writer import MySQLWriter


def _config(**patch) -> ExportConfig:
    base = dict(
        enabled=True,
        host="127.0.0.1",
        port=3306,
        user="root",
        password="",
        database="stock_market",
        table="st_bar_minute",
        symbols=("601398.SH",),
        schedule="15:40",
        lookback_days=30,
        overlap_days=2,
        volume_to_shares=True,
        allow_legacy_basis=False,
    )
    base.update(patch)
    return ExportConfig(**base)


def _write_config(data_dir: Path, payload: dict) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "mysql_export.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _minute_frame() -> pl.DataFrame:
    return pl.DataFrame({
        "symbol": ["601398.SH"] * 4,
        "datetime": [
            datetime(2026, 12, 11, 9, 30),
            datetime(2026, 12, 11, 9, 30),
            datetime(2026, 12, 11, 9, 31),
            datetime(2026, 12, 11, 9, 32),
        ],
        "open": [8.95, 8.95, 8.9, 8.93],
        "high": [8.95, 8.96, 8.8, 8.94],
        "low": [8.95, 8.94, 8.95, 8.91],
        "close": [8.95, 8.96, 8.9, 8.93],
        "volume": [10.0, 11.0, 3.0, 5.0],
        "amount": [8950.0, 9856.0, 2670.0, 4465.0],
    })


def test_config_env_password_overrides_file(tmp_path, monkeypatch):
    _write_config(tmp_path, {
        "enabled": True,
        "password": "file-secret",
        "symbols": ["601398.SH"],
        "table": "st_bar_minute",
    })
    monkeypatch.setenv("TSP_MYSQL_PASSWORD", "env-secret")
    config = load_config(tmp_path)
    assert config.password == "env-secret"
    assert config.symbols == ("601398.SH",)
    assert config.table == "st_bar_minute"


def test_config_rejects_invalid_identifier_and_schedule(tmp_path):
    _write_config(tmp_path, {"enabled": True, "table": "st_bar_minute; drop table x"})
    with pytest.raises(ConfigError):
        load_config(tmp_path)
    _write_config(tmp_path, {"enabled": True, "table": "ok_table", "schedule": "25:00"})
    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_config_missing_file_is_disabled(tmp_path):
    config = load_config(tmp_path)
    assert config.enabled is False
    assert config.symbols == ()


def test_normalize_minute_rows_validates_and_converts_lots_to_shares():
    rows, dropped = normalize_minute_rows(_minute_frame(), volume_to_shares=True)
    assert dropped == 2  # 1 行 high<low + 1 行重复
    assert len(rows) == 2
    assert rows[0][0] == "601398.SH"
    assert rows[0][6] == 1100  # 重复行保留最后一条, 11 手 -> 1100 股
    assert rows[1][6] == 500


def test_normalize_minute_rows_can_keep_lots():
    rows, _ = normalize_minute_rows(_minute_frame(), volume_to_shares=False)
    assert rows[0][6] == 11


class _FakeSink:
    def __init__(self) -> None:
        self.rows: list[tuple] = []
        self.ensured = False
        self.closed = False

    def ensure_table(self) -> None:
        self.ensured = True

    def max_datetime(self, symbols):
        return {}

    def upsert(self, rows, *, updated_at):
        self.rows.extend(rows)
        return len(rows)

    def close(self) -> None:
        self.closed = True


def _write_minute_partition(data_dir: Path, frame: pl.DataFrame, day: str) -> None:
    part = data_dir / "kline_minute" / f"date={day}"
    part.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(part / "part.parquet")


def test_run_export_fails_closed_on_legacy_basis(tmp_path):
    data_dir = tmp_path / "data"
    (data_dir / "kline_minute").mkdir(parents=True)
    with pytest.raises(ExportError, match="minute-migrate"):
        run_export(data_dir, config=_config(), writer=_FakeSink(), today=date(2026, 12, 12))


def test_run_export_reads_partitions_and_writes_rows(tmp_path):
    data_dir = tmp_path / "data"
    _write_minute_partition(data_dir, _minute_frame(), "2026-12-11")
    (data_dir / "kline_minute" / ".raw_basis").touch()
    sink = _FakeSink()

    stats = run_export(
        data_dir,
        config=_config(),
        writer=sink,
        start=date(2026, 12, 1),
        end=date(2026, 12, 11),
    )

    assert sink.ensured is True
    assert sink.closed is False  # 外部注入的 writer 由调用方关闭
    assert stats["rows_written"] == 2
    assert stats["rows_dropped"] == 2
    assert stats["basis"] == "raw"
    assert [row[6] for row in sink.rows] == [1100, 500]
    assert len(sink.rows) == 2
    assert read_state(data_dir)["last_run"]["rows_written"] == 2
    assert (data_dir / "mysql_export" / "state.json").exists()


class _FakeCursor:
    def __init__(self, log: list) -> None:
        self.log = log

    def execute(self, sql, params=None):
        self.log.append(("execute", sql, params))

    def executemany(self, sql, payload):
        self.log.append(("executemany", sql, list(payload)))

    def fetchall(self):
        return []

    def close(self):
        pass


class _FakeConn:
    def __init__(self) -> None:
        self.log: list = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return _FakeCursor(self.log)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


class _CapturingWriter(MySQLWriter):
    def _connect(self) -> None:
        self._conn = _FakeConn()


def test_writer_batches_and_upserts_idempotently():
    writer = _CapturingWriter(_config(), batch_size=2)
    rows = [
        ("601398.SH", datetime(2026, 12, 11, 9, 30 + index), 8.9, 9.0, 8.8, 8.95, 100, 8950.0)
        for index in range(5)
    ]
    written = writer.upsert(rows, updated_at=datetime(2026, 12, 12, 8, 0))
    assert written == 5
    operations = [item for item in writer._conn.log if item[0] == "executemany"]  # noqa: SLF001
    assert [len(item[2]) for item in operations] == [2, 2, 1]
    assert all("ON DUPLICATE KEY UPDATE" in item[1] for item in operations)
    assert all(len(item[2][0]) == 10 for item in operations)  # 8 列 + source + updated_at
    assert writer._conn.commits == 3  # noqa: SLF001


def _client(tmp_path: Path) -> TestClient:
    app = FastAPI()
    app.include_router(build_router())
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    return TestClient(app)


def test_status_masks_password_and_reports_basis(tmp_path):
    _write_config(tmp_path, {
        "enabled": True,
        "password": "super-secret",
        "symbols": ["601398.SH"],
    })
    response = _client(tmp_path).get("/api/custom/mysql-export/status")
    assert response.status_code == 200
    body = response.json()
    assert body["config"]["password_configured"] is True
    assert "super-secret" not in json.dumps(body, ensure_ascii=False)
    assert body["minute_basis_raw"] is False


def test_run_endpoint_returns_400_when_symbols_missing(tmp_path):
    _write_config(tmp_path, {"enabled": True, "symbols": []})
    response = _client(tmp_path).post("/api/custom/mysql-export/run", json={})
    assert response.status_code == 400
    assert "未指定标的" in response.json()["detail"]
