"""分钟分区读取与归一化 — 导出用的不可变存储价。

为什么不走 repo.get_minute_range: 该接口在原始基准迁移后会把价格投影成
「截至最新」的前复权。长期导出若存投影值, 每次除权都会让历史行失真,
MySQL 里就无法形成稳定可积累的序列。这里直读 date= 分区里落盘的存储价
(原始价; 旧基准下为拉取时前复权, 由 exporter 的基准检查拦截)。
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl

from app.custom.mysql_export.errors import ExportError

MINUTE_COLUMNS = ("symbol", "datetime", "open", "high", "low", "close", "volume", "amount")
LOT_SIZE = 100


def read_minute_bars(
    data_dir: Path | str,
    symbols: list[str],
    start: date,
    end: date,
) -> pl.DataFrame:
    """读取 [start, end] 内指定标的的分钟分区; 不存在的日期直接跳过。"""
    base = Path(data_dir) / "kline_minute"
    if not base.exists() or not symbols:
        return pl.DataFrame()
    files: list[str] = []
    for part in sorted(base.glob("date=*")):
        try:
            trade_date = date.fromisoformat(part.name.split("=", 1)[1])
        except (IndexError, ValueError):
            continue
        if not start <= trade_date <= end:
            continue
        parquet = part / "part.parquet"
        if parquet.exists():
            files.append(str(parquet))
    if not files:
        return pl.DataFrame()

    lf = pl.scan_parquet(files)
    available = set(lf.collect_schema().names())
    missing = [name for name in ("symbol", "datetime", "open", "high", "low", "close") if name not in available]
    if missing:
        raise ExportError(f"分钟分区缺少必要列: {', '.join(missing)}")
    select = [name for name in MINUTE_COLUMNS if name in available]
    return (
        lf.select(select)
        .filter(
            pl.col("symbol").is_in(symbols)
            & (pl.col("datetime").dt.date() >= start)
            & (pl.col("datetime").dt.date() <= end)
        )
        .collect()
    )


def normalize_minute_rows(df: pl.DataFrame, *, volume_to_shares: bool = True) -> tuple[list[tuple], int]:
    """校验并归一化为 MySQL 行: (symbol, dt, o, h, l, c, volume, amount)。

    volume_to_shares=True 时把项目内的「手」换算成「股」, 与 st_bar_daily 口径一致。
    非法行直接丢弃并计数, 由调用方在结果里如实报告。
    """
    if df.is_empty():
        return [], 0
    frame = df.with_columns(
        pl.col("volume").cast(pl.Float64, strict=False) if "volume" in df.columns else pl.lit(None, dtype=pl.Float64).alias("volume"),
        pl.col("amount").cast(pl.Float64, strict=False) if "amount" in df.columns else pl.lit(None, dtype=pl.Float64).alias("amount"),
    )
    total = frame.height
    valid = frame.filter(
        pl.col("datetime").is_not_null()
        & (pl.col("open") > 0) & (pl.col("high") > 0) & (pl.col("low") > 0) & (pl.col("close") > 0)
        & (pl.col("high") >= pl.col("low"))
        & (pl.col("volume").is_null() | (pl.col("volume") >= 0))
        & (pl.col("amount").is_null() | (pl.col("amount") >= 0))
    )
    if valid.is_empty():
        return [], total
    if volume_to_shares:
        valid = valid.with_columns((pl.col("volume") * LOT_SIZE).round(0).cast(pl.Int64, strict=False).alias("volume"))
    else:
        valid = valid.with_columns(pl.col("volume").round(0).cast(pl.Int64, strict=False))
    # 同一 (symbol, datetime) 以最后一行为准: 重跑补齐时分区内可能残留旧行。
    valid = valid.unique(subset=["symbol", "datetime"], keep="last", maintain_order=True).sort(["symbol", "datetime"])
    rows = [
        (
            str(item[0]),
            item[1],
            float(item[2]),
            float(item[3]),
            float(item[4]),
            float(item[5]),
            int(item[6]) if item[6] is not None else None,
            float(item[7]) if item[7] is not None else None,
        )
        for item in valid.iter_rows()
    ]
    dropped = total - len(rows)
    return rows, dropped
