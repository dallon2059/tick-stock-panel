"""分钟K多周期接口 — 本地 1m 聚合 + 时间游标分页。

GET /api/custom/minute-kline?symbol=&period=5&before=&limit=300
  before 缺省取最近一页; 返回升序 K 线、has_more 与本地最早分区日期。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import polars as pl
from fastapi import APIRouter, HTTPException, Query, Request

from app.custom.minute_kline.aggregate import (
    PERIODS,
    aggregate_minute_bars,
    bars_per_day,
    match_price_bars,
    page_window,
)
from app.services.minute_adjust import apply_minute_adjustment, minute_basis_is_raw

_MIN_LIMIT = 20
_MAX_LIMIT = 2000
_COLUMNS = ("symbol", "datetime", "open", "high", "low", "close", "volume", "amount")


def _parse_before(value: str | None) -> datetime | None:
    if value in (None, ""):
        return None
    text = value.strip().replace("T", " ")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        raise HTTPException(400, f"before 必须是 YYYY-MM-DD HH:MM[:SS]: {value!r}") from None


def _partition_dates(root: Path) -> list[date]:
    if not root.exists():
        return []
    dates: list[date] = []
    for part in root.glob("date=*"):
        try:
            dates.append(date.fromisoformat(part.name.split("=", 1)[1]))
        except (IndexError, ValueError):
            continue
    return sorted(dates)


def _read_partitions(root: Path, folder: str, symbol: str, dates: list[date], asset_type: str) -> pl.DataFrame:
    """按日期直读分区; repository 的按日期读取依赖 POSIX 路径分隔符, 在 Windows 下不可用。"""
    files = [
        str(root / "kline_etf_minute" / f"date={day.isoformat()}" / "part.parquet")
        if folder == "kline_etf_minute"
        else str(root / "kline_minute" / f"date={day.isoformat()}" / "part.parquet")
        for day in dates
    ]
    files = [path for path in files if Path(path).exists()]
    if not files:
        return pl.DataFrame()
    frame = (
        pl.scan_parquet(files)
        .filter(pl.col("symbol") == symbol)
        .collect()
    )
    if frame.is_empty():
        return frame
    keep = [name for name in _COLUMNS if name in frame.columns]
    frame = frame.select(keep).sort("datetime")
    data_dir = root
    if minute_basis_is_raw(data_dir):
        try:
            frame = apply_minute_adjustment(frame, data_dir, asset_type)
        except Exception:  # noqa: BLE001 — 投影失败按存储价返回, 不阻断图表
            pass
    return frame


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/custom/minute-kline", tags=["minute-kline"])

    @router.get("")
    def get_minute_kline(
        request: Request,
        symbol: str = Query(..., max_length=20),
        period: int = Query(5),
        before: str | None = Query(default=None, max_length=20),
        limit: int = Query(300),
    ):
        if period not in PERIODS:
            raise HTTPException(400, f"period 只支持 {list(PERIODS)}")
        if not _MIN_LIMIT <= limit <= _MAX_LIMIT:
            raise HTTPException(400, f"limit 必须在 {_MIN_LIMIT} 到 {_MAX_LIMIT} 之间")
        repo = getattr(request.app.state, "repo", None)
        if repo is None:
            raise HTTPException(503, "数据仓库未就绪")

        code = symbol.strip().upper()
        asset_type = repo.resolve_asset_type(code)
        if asset_type == "index":
            raise HTTPException(400, "指数分钟K不落库, 不支持多周期K线")
        folder = "kline_etf_minute" if asset_type == "etf" else "kline_minute"
        partitions = _partition_dates(Path(repo.store.data_dir) / folder)
        if not partitions:
            return {"symbol": code, "period": period, "rows": [], "has_more": False, "earliest_date": None}

        cursor = _parse_before(before)
        end_date = cursor.date() if cursor else partitions[-1]
        window_start, _ = page_window(period, limit, end_date)
        dates = [day for day in partitions if window_start <= day <= end_date]
        if not dates:
            return {
                "symbol": code, "period": period, "rows": [], "has_more": window_start > partitions[0],
                "earliest_date": partitions[0].isoformat(),
            }

        frame = _read_partitions(Path(repo.store.data_dir), folder, code, dates, asset_type)
        bars = aggregate_minute_bars(frame, period)
        if cursor is not None:
            bars = [bar for bar in bars if datetime.fromisoformat(bar["datetime"]) < cursor]
        has_more = len(bars) > limit or window_start > partitions[0]
        rows = bars[-limit:]
        return {
            "symbol": code,
            "period": period,
            "rows": rows,
            "has_more": has_more,
            "earliest_date": partitions[0].isoformat(),
            "bars_per_day": bars_per_day(period),
            "window_start": (dates[0] - timedelta(days=1)).isoformat(),
        }

    @router.get("/price-times")
    def get_price_times(
        request: Request,
        symbol: str = Query(..., max_length=20),
        date_text: str = Query(..., alias="date", max_length=10),
        price: float = Query(...),
        tolerance: float = Query(0.001, ge=0, le=1),
    ):
        """按成交价反查当日触及该价的分钟, 用于「记价忘时」的成交录入。"""
        if price <= 0:
            raise HTTPException(400, "price 必须为正数")
        try:
            target = date.fromisoformat(date_text)
        except ValueError:
            raise HTTPException(400, f"date 必须是 YYYY-MM-DD: {date_text!r}") from None
        repo = getattr(request.app.state, "repo", None)
        if repo is None:
            raise HTTPException(503, "数据仓库未就绪")

        code = symbol.strip().upper()
        asset_type = repo.resolve_asset_type(code)
        if asset_type == "index":
            raise HTTPException(400, "指数分钟K不落库, 无法按价格反查时分")
        folder = "kline_etf_minute" if asset_type == "etf" else "kline_minute"
        root = Path(repo.store.data_dir)
        path = root / folder / f"date={target.isoformat()}" / "part.parquet"
        basis = "raw" if minute_basis_is_raw(root) else "legacy"
        if not path.exists():
            return {"date": target.isoformat(), "price": price, "basis": basis, "has_data": False, "matches": []}

        frame = pl.read_parquet(path).filter(pl.col("symbol") == code).select(["datetime", "low", "high"])
        return {
            "date": target.isoformat(),
            "price": price,
            "basis": basis,
            "has_data": not frame.is_empty(),
            "matches": match_price_bars(frame, price, tolerance),
        }

    @router.get("/day")
    def get_day_bars(
        request: Request,
        symbol: str = Query(..., max_length=20),
        date_text: str = Query(..., alias="date", max_length=10),
    ):
        """返回单日 1m 原始价 OHLC, 供成交录入的价格/时分下拉使用。"""
        try:
            target = date.fromisoformat(date_text)
        except ValueError:
            raise HTTPException(400, f"date 必须是 YYYY-MM-DD: {date_text!r}") from None
        repo = getattr(request.app.state, "repo", None)
        if repo is None:
            raise HTTPException(503, "数据仓库未就绪")

        code = symbol.strip().upper()
        asset_type = repo.resolve_asset_type(code)
        if asset_type == "index":
            raise HTTPException(400, "指数分钟K不落库, 无法提供成交价候选")
        folder = "kline_etf_minute" if asset_type == "etf" else "kline_minute"
        root = Path(repo.store.data_dir)
        path = root / folder / f"date={target.isoformat()}" / "part.parquet"
        basis = "raw" if minute_basis_is_raw(root) else "legacy"
        if not path.exists():
            return {"date": target.isoformat(), "basis": basis, "has_data": False, "bars": []}

        frame = pl.read_parquet(path).filter(pl.col("symbol") == code).select(
            ["datetime", "open", "high", "low", "close"]
        ).sort("datetime")
        bars = [
            {
                "time": row["datetime"].strftime("%H:%M"),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
            }
            for row in frame.iter_rows(named=True)
        ]
        return {"date": target.isoformat(), "basis": basis, "has_data": bool(bars), "bars": bars}

    return router