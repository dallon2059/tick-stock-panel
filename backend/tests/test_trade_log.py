"""成交记录 — 校验、行映射与 MySQL 接口错误映射测试 (不依赖真实数据库)。"""
from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.custom.trade_log import routes
from app.custom.trade_log.store import (
    TradeDataError,
    TradeStoreUnavailable,
    _row_to_record,
    normalize_trade,
)


def _trade(**patch) -> dict:
    base = {
        "symbol": "601398.SH",
        "side": "buy",
        "trade_date": "2026-12-10",
        "trade_time": "09:45",
        "price": 8.9,
        "quantity": 1000,
        "fee": 5,
        "note": None,
    }
    base.update(patch)
    return base


def test_normalize_trade_fills_defaults_and_normalizes():
    record = normalize_trade(_trade(symbol=" 601398.sh ", trade_time="", fee=None, note="   "))
    assert record["symbol"] == "601398.SH"
    assert record["trade_time"] is None
    assert record["fee"] == 0
    assert record["note"] is None


@pytest.mark.parametrize("patch", [
    {"side": "hold"},
    {"price": 0},
    {"quantity": 0},
    {"fee": -1},
    {"trade_time": "9:5"},
    {"trade_date": "2026/12/10"},
    {"symbol": "ABC"},
])
def test_normalize_trade_rejects_invalid(patch):
    with pytest.raises(TradeDataError):
        normalize_trade(_trade(**patch))


def test_row_to_record_converts_types():
    row = (
        "abc123", "601398.SH", "buy", date(2026, 12, 10), time(9, 45),
        Decimal("8.9000"), 1000, Decimal("8900.0000"), Decimal("5.0000"),
        None, datetime(2026, 12, 10, 9, 46, 1),
    )
    record = _row_to_record(row)
    assert record == {
        "id": "abc123",
        "symbol": "601398.SH",
        "side": "buy",
        "trade_date": "2026-12-10",
        "trade_time": "09:45",
        "price": 8.9,
        "quantity": 1000,
        "amount": 8900.0,
        "fee": 5.0,
        "note": None,
        "created_at": "2026-12-10 09:46:01",
    }


def test_row_to_record_handles_pymysql_timedelta_time():
    from datetime import timedelta

    row = (
        "abc123", "601398.SH", "buy", date(2026, 12, 10), timedelta(hours=9, minutes=45),
        Decimal("8.9"), 100, Decimal("890"), Decimal("5"), None, datetime(2026, 12, 10, 9, 46, 1),
    )
    assert _row_to_record(row)["trade_time"] == "09:45"


class _FakeStore:
    records: list[dict] = []
    error: Exception | None = None

    def __init__(self, _data_dir) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def list_trades(self, symbol=None):
        if self.error:
            raise self.error
        return [item for item in self.records if symbol is None or item["symbol"] == symbol]

    def create(self, raw):
        if self.error:
            raise self.error
        record = {**normalize_trade(raw), "id": "t1", "created_at": "2026-12-12 10:00:00"}
        self.records.append(record)
        return record

    def update(self, trade_id, raw):
        if self.error:
            raise self.error
        record = {**normalize_trade(raw), "id": trade_id, "created_at": "2026-12-12 10:00:00"}
        self.records = [record if item["id"] == trade_id else item for item in self.records]
        return record

    def delete(self, trade_id):
        if self.error:
            raise self.error
        if not any(item["id"] == trade_id for item in self.records):
            raise TradeDataError(f"成交记录不存在: {trade_id}")
        type(self).records = [item for item in self.records if item["id"] != trade_id]


def _client(tmp_path, monkeypatch) -> TestClient:
    _FakeStore.records = []
    _FakeStore.error = None
    monkeypatch.setattr(routes, "TradeStore", _FakeStore)
    app = FastAPI()
    app.include_router(routes.build_router())
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    return TestClient(app)


def test_route_crud_roundtrip(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    created = client.post("/api/custom/trade-log/trades", json=_trade())
    assert created.status_code == 200
    assert created.json()["id"] == "t1"

    listed = client.get("/api/custom/trade-log/trades", params={"symbol": "601398.SH"}).json()
    assert len(listed["trades"]) == 1

    updated = client.put("/api/custom/trade-log/trades/t1", json=_trade(side="sell", price=9.2))
    assert updated.status_code == 200
    assert updated.json()["side"] == "sell"

    assert client.delete("/api/custom/trade-log/trades/t1").status_code == 200
    assert client.delete("/api/custom/trade-log/trades/t1").status_code == 404


def test_route_maps_mysql_unavailable_to_502(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _FakeStore.error = TradeStoreUnavailable("连接 MySQL 失败: refused")
    response = client.get("/api/custom/trade-log/trades")
    assert response.status_code == 502
    assert "连接 MySQL 失败" in response.json()["detail"]


def test_route_maps_bad_payload_to_400(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    response = client.post("/api/custom/trade-log/trades", json=_trade(trade_time="25:00"))
    assert response.status_code == 400


def test_route_contract_rejects_bad_types(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.post("/api/custom/trade-log/trades", json=_trade(side="hold")).status_code == 422
    assert client.post("/api/custom/trade-log/trades", json=_trade(price=0)).status_code == 422
    assert client.post("/api/custom/trade-log/trades", json=_trade(quantity=0)).status_code == 422
