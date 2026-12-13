"""分钟K多周期聚合 — 按交易时段切桶, 供图表与游标分页共用。

口径:
  - 上午 09:30–11:30、下午 13:00–15:00 各自独立计时, 午休不占交易时间;
  - 09:30 集合竞价那根并入当日第一桶 (open 取 09:30);
  - 只做 OHLCV 聚合, 不做复权 (输入已由仓库按读取口径投影)。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import polars as pl

PERIODS = (1, 5, 15, 30, 60, 120)
MORNING_START = 9 * 60 + 30
MORNING_END = 11 * 60 + 30
AFTERNOON_START = 13 * 60
AFTERNOON_END = 15 * 60
BARS_PER_DAY = 240


def bars_per_day(period: int) -> int:
    return max(1, BARS_PER_DAY // period)


def bucket_end(value: datetime, period: int) -> datetime | None:
    """返回该分钟所属周期的结束时刻; 非交易时段返回 None。"""
    minutes = value.hour * 60 + value.minute
    if MORNING_START <= minutes <= MORNING_END:
        session_start, session_end = MORNING_START, MORNING_END
    elif AFTERNOON_START <= minutes <= AFTERNOON_END:
        session_start, session_end = AFTERNOON_START, AFTERNOON_END
    else:
        return None
    elapsed = minutes - session_start
    # 分钟K时间戳是「结束时刻」: 09:31~09:35 属于 09:35 那根; 09:30 竞价并入第一根。
    index = 1 if elapsed <= 0 else (elapsed + period - 1) // period
    end_minutes = min(session_start + index * period, session_end)
    hour, minute = divmod(end_minutes, 60)
    return value.replace(hour=hour, minute=minute, second=0, microsecond=0)

def aggregate_minute_bars(df: pl.DataFrame, period: int) -> list[dict]:
    """把 1m 帧聚合为 period 分钟 K, 按时间升序。"""
    if period not in PERIODS:
        raise ValueError(f"不支持的周期: {period}")
    if df.is_empty():
        return []
    frame = df.sort("datetime")
    buckets: dict[datetime, dict] = {}
    for row in frame.iter_rows(named=True):
        moment = row.get("datetime")
        if not isinstance(moment, datetime):
            continue
        end = bucket_end(moment, period)
        if end is None:
            continue
        price = (row.get("open"), row.get("high"), row.get("low"), row.get("close"))
        if any(value is None for value in price):
            continue
        bucket = buckets.get(end)
        if bucket is None:
            buckets[end] = {
                "datetime": end.strftime("%Y-%m-%d %H:%M:%S"),
                "open": float(price[0]),
                "high": float(price[1]),
                "low": float(price[2]),
                "close": float(price[3]),
                "volume": float(row.get("volume") or 0),
                "amount": float(row.get("amount") or 0),
            }
            continue
        bucket["high"] = max(bucket["high"], float(price[1]))
        bucket["low"] = min(bucket["low"], float(price[2]))
        bucket["close"] = float(price[3])
        bucket["volume"] += float(row.get("volume") or 0)
        bucket["amount"] += float(row.get("amount") or 0)
    return [buckets[key] for key in sorted(buckets)]


def page_window(period: int, limit: int, end_date: date) -> tuple[date, int]:
    """按周期与页大小估算需要读取的自然日窗口 (含周末/节假日缓冲)。"""
    days = (limit + bars_per_day(period) - 1) // bars_per_day(period) + 7
    return end_date - timedelta(days=days), days


def match_price_bars(df: pl.DataFrame, price: float, tolerance: float = 0.001) -> list[dict]:
    """反查当日触及该价格的分钟: low-tol <= price <= high+tol。

    用于「记得成交价、忘了时分」的录入场景; 输入必须是原始价帧。
    """
    if df.is_empty():
        return []
    low = price - tolerance
    high = price + tolerance
    matched = df.filter((pl.col("low") <= high) & (pl.col("high") >= low)).sort("datetime")
    return [
        {
            "time": row["datetime"].strftime("%H:%M"),
            "low": float(row["low"]),
            "high": float(row["high"]),
        }
        for row in matched.iter_rows(named=True)
    ]
