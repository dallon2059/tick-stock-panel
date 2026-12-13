"""分钟K多周期聚合 — 交易时段切桶与页窗口测试。"""
from __future__ import annotations

from datetime import date, datetime

import polars as pl
import pytest

from app.custom.minute_kline.aggregate import (
    aggregate_minute_bars,
    bars_per_day,
    bucket_end,
    match_price_bars,
    page_window,
)


def _frame(times: list[tuple[str, float, float]]) -> pl.DataFrame:
    return pl.DataFrame({
        "symbol": ["601398.SH"] * len(times),
        "datetime": [datetime.fromisoformat(value) for value, _, _ in times],
        "open": [price for _, price, _ in times],
        "high": [price + 0.01 for _, price, _ in times],
        "low": [price - 0.01 for _, price, _ in times],
        "close": [price for _, price, _ in times],
        "volume": [volume for _, _, volume in times],
        "amount": [price * volume * 100 for _, price, volume in times],
    })


def test_bucket_end_respects_sessions_and_period_boundaries():
    assert bucket_end(datetime(2026, 12, 11, 9, 30), 5) == datetime(2026, 12, 11, 9, 35)
    assert bucket_end(datetime(2026, 12, 11, 9, 35), 5) == datetime(2026, 12, 11, 9, 35)
    assert bucket_end(datetime(2026, 12, 11, 10, 30), 60) == datetime(2026, 12, 11, 10, 30)
    assert bucket_end(datetime(2026, 12, 11, 11, 30), 60) == datetime(2026, 12, 11, 11, 30)
    assert bucket_end(datetime(2026, 12, 11, 13, 1), 60) == datetime(2026, 12, 11, 14, 0)
    assert bucket_end(datetime(2026, 12, 11, 15, 0), 120) == datetime(2026, 12, 11, 15, 0)
    assert bucket_end(datetime(2026, 12, 11, 12, 0), 5) is None


def test_aggregate_5m_merges_auction_and_sums_volume():
    frame = _frame([
        ("2026-12-11 09:30", 10.0, 100),
        ("2026-12-11 09:31", 10.1, 100),
        ("2026-12-11 09:35", 10.2, 100),
        ("2026-12-11 09:36", 10.3, 100),
    ])
    bars = aggregate_minute_bars(frame, 5)
    assert [bar["datetime"] for bar in bars] == [
        "2026-12-11 09:35:00",
        "2026-12-11 09:40:00",
    ]
    first = bars[0]
    assert first["open"] == 10.0
    assert first["close"] == 10.2
    assert first["high"] == pytest.approx(10.21)
    assert first["low"] == pytest.approx(9.99)
    assert first["volume"] == 300


def test_aggregate_60m_four_bars_per_day():
    times = [
        ("2026-12-11 09:31", 10.0, 10), ("2026-12-11 10:30", 10.1, 10),
        ("2026-12-11 10:31", 10.2, 10), ("2026-12-11 11:30", 10.3, 10),
        ("2026-12-11 13:01", 10.4, 10), ("2026-12-11 14:00", 10.5, 10),
        ("2026-12-11 14:01", 10.6, 10), ("2026-12-11 15:00", 10.7, 10),
    ]
    bars = aggregate_minute_bars(_frame(times), 60)
    assert [bar["datetime"] for bar in bars] == [
        "2026-12-11 10:30:00",
        "2026-12-11 11:30:00",
        "2026-12-11 14:00:00",
        "2026-12-11 15:00:00",
    ]
    assert bars[0]["volume"] == 20


def test_aggregate_120m_two_bars_per_day():
    times = [("2026-12-11 10:00", 10.0, 10), ("2026-12-11 14:00", 10.2, 10)]
    bars = aggregate_minute_bars(_frame(times), 120)
    assert [bar["datetime"] for bar in bars] == [
        "2026-12-11 11:30:00",
        "2026-12-11 15:00:00",
    ]


def test_aggregate_rejects_unknown_period():
    with pytest.raises(ValueError):
        aggregate_minute_bars(_frame([]), 7)


def test_page_window_covers_requested_bars():
    start, days = page_window(1, 300, date(2026, 12, 11))
    assert days >= 2
    assert (date(2026, 12, 11) - start).days == days
    assert bars_per_day(120) == 2


def test_match_price_bars_only_returns_covering_minutes():
    frame = _frame([
        ("2026-12-11 09:31", 8.90, 100),
        ("2026-12-11 09:32", 8.95, 100),
    ])
    hits = match_price_bars(frame, 8.90)
    assert [item["time"] for item in hits] == ["09:31"]
    assert match_price_bars(frame, 8.93) == []


def test_match_price_bars_respects_tolerance():
    frame = _frame([("2026-12-11 09:31", 8.90, 100)])
    assert match_price_bars(frame, 8.912, tolerance=0.001) == []
    assert match_price_bars(frame, 8.911, tolerance=0.001) != []

