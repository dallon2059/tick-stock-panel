"""数据层：抓取、缓存、完整性校验、交易状态判定。

只用免费公开源：
  - baostock（匿名登录）：个股/四大行 5 分钟线、601398 日线（含 PB/PE/换手）
  - 东方财富 push2his：中证银行指数、十年国债 ETF、工行 H 股日线
所有请求落盘到 data/research/icbc/，带抓取时间戳；断网时读缓存降级。
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
CACHE_DIR = ROOT.parent / "data" / "research" / "icbc"
CN_TZ = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0"}

MINUTE_CODES = {
    "601398.SH": "sh.601398",
    "601288.SH": "sh.601288",
    "601939.SH": "sh.601939",
    "601988.SH": "sh.601988",
}
BS_DAILY = {
    "512800.SH": ("sh.512800", "银行ETF(板块基准)"),
    "511260.SH": ("sh.511260", "十年国债ETF(收益率反向代理)"),
    "000001.SH": ("sh.000001", "上证指数"),
    "399006.SZ": ("sz.399006", "创业板指(科技跷跷板)"),
    "000300.SH": ("sh.000300", "沪深300"),
    "601288.SH": ("sh.601288", "农业银行"),
    "601939.SH": ("sh.601939", "建设银行"),
    "601988.SH": ("sh.601988", "中国银行"),
}
MINUTE_START = "2020-01-01"
HK_SYMBOL = "hk01398"


# ---------------------------------------------------------------- 抓取
def _baostock_minute(code: str, start: str) -> pd.DataFrame:
    import baostock as bs

    rs = bs.query_history_k_data_plus(
        code, "date,time,code,open,high,low,close,volume,amount",
        start_date=start, end_date=datetime.now(CN_TZ).strftime("%Y-%m-%d"),
        frequency="5", adjustflag="3",
    )
    rows = []
    while rs.error_code == "0" and rs.next():
        rows.append(rs.get_row_data())
    if rs.error_code != "0":
        raise RuntimeError(f"baostock 5min 失败 {code}: {rs.error_msg}")
    df = pd.DataFrame(rows, columns=rs.fields)
    for col in ("open", "high", "low", "close", "volume", "amount"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["datetime"] = pd.to_datetime(df["time"].str[:12], format="%Y%m%d%H%M", errors="coerce")
    return df[["datetime", "open", "high", "low", "close", "volume", "amount"]].dropna(
        subset=["datetime", "open", "close"]
    )


def _baostock_daily(code: str, adjustflag: str, start: str = "2005-01-01") -> pd.DataFrame:
    import baostock as bs

    rs = bs.query_history_k_data_plus(
        code,
        "date,open,high,low,close,preclose,volume,amount,turn,pctChg,pbMRQ,peTTM,tradestatus,isST",
        start_date=start, end_date=datetime.now(CN_TZ).strftime("%Y-%m-%d"),
        frequency="d", adjustflag=adjustflag,
    )
    rows = []
    while rs.error_code == "0" and rs.next():
        rows.append(rs.get_row_data())
    if rs.error_code != "0":
        raise RuntimeError(f"baostock daily 失败 {code}: {rs.error_msg}")
    df = pd.DataFrame(rows, columns=rs.fields)
    num = ["open", "high", "low", "close", "preclose", "volume", "amount", "turn", "pctChg", "pbMRQ", "peTTM"]
    for col in num:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["date"] = pd.to_datetime(df["date"])
    return df


def _tencent_hk(symbol: str) -> pd.DataFrame:
    """腾讯港股日线（前复权），用于 AH 溢价。"""
    url = f"https://web.ifzq.gtimg.cn/appstock/app/hkfqkline/get?param={symbol},day,,,2000,qfq"
    last_err = None
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))["data"][symbol]
            key = "qfqday" if "qfqday" in data else "day"
            rows = [{
                "date": pd.to_datetime(p[0]),
                "open": float(p[1]), "close": float(p[2]),
                "high": float(p[3]), "low": float(p[4]),
                "volume": float(p[5]),
            } for p in data[key]]
            return pd.DataFrame(rows)
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"腾讯港股日线失败 {symbol}: {last_err}")


# ---------------------------------------------------------------- 完整性校验
def _check_minute(df: pd.DataFrame, name: str) -> tuple[pd.DataFrame, list[dict]]:
    issues: list[dict] = []
    before = len(df)

    def drop(mask: pd.Series, reason: str) -> None:
        nonlocal df
        n = int(mask.sum())
        if n:
            issues.append({"table": name, "reason": reason, "rows_dropped": n,
                           "examples": df.loc[mask, ["datetime"]].head(3).to_dict("records")})
            df = df.loc[~mask]

    drop(df.duplicated(subset=["datetime"], keep="first"), "重复时间戳")
    drop((df[["open", "high", "low", "close"]] <= 0).any(axis=1), "非正价格")
    drop(df["high"] < df["low"], "high<low")
    drop((df["volume"] < 0) | (df["amount"] < 0), "负成交量/额")
    prev = df["close"].shift(1)
    drop((prev > 0) & ((df["close"] / prev - 1).abs() > 0.10), "单根跳变>10%")
    if issues:
        issues.append({"table": name, "rows_before": before, "rows_after": len(df)})
    return df.reset_index(drop=True), issues


def _check_daily(df: pd.DataFrame, name: str) -> tuple[pd.DataFrame, list[dict]]:
    issues: list[dict] = []
    before = len(df)
    bad = (df[["open", "high", "low", "close"]] <= 0).any(axis=1)
    if bad.any():
        issues.append({"table": name, "reason": "非正价格", "rows_dropped": int(bad.sum())})
        df = df.loc[~bad]
    dup = df.duplicated(subset=["date"], keep="first")
    if dup.any():
        issues.append({"table": name, "reason": "重复日期", "rows_dropped": int(dup.sum())})
        df = df.loc[~dup]
    if len(df) != before:
        issues.append({"table": name, "rows_before": before, "rows_after": len(df)})
    return df.reset_index(drop=True), issues


# ---------------------------------------------------------------- 缓存构建
def build_cache(verbose: bool = True) -> dict:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    issues: list[dict] = []
    manifest = {"generated_at": datetime.now(CN_TZ).isoformat(timespec="seconds"),
                "sources": {}, "tables": {}}

    def log(msg: str) -> None:
        if verbose:
            print(msg, flush=True)

    import baostock as bs
    lg = bs.login()
    if lg.error_code != "0":
        raise RuntimeError(f"baostock 登录失败: {lg.error_msg}")
    try:
        for sym, code in MINUTE_CODES.items():
            log(f"[5min] {sym}")
            df = _baostock_minute(code, MINUTE_START)
            df, iss = _check_minute(df, f"minute_{sym}")
            issues.extend(iss)
            df.to_parquet(CACHE_DIR / f"minute_{sym.replace('.', '_')}.parquet", index=False)
            manifest["tables"][f"minute_{sym}"] = {
                "rows": len(df), "from": str(df["datetime"].min()), "to": str(df["datetime"].max()),
                "source": "baostock 5min 不复权",
            }
            time.sleep(0.4)

        log("[daily] 601398 不复权 + 后复权")
        raw = _baostock_daily("sh.601398", "3")
        adj = _baostock_daily("sh.601398", "1")
        raw, iss = _check_daily(raw, "daily_601398_raw")
        issues.extend(iss)
        adj, iss = _check_daily(adj, "daily_601398_adj")
        issues.extend(iss)
        raw.to_parquet(CACHE_DIR / "daily_601398_raw.parquet", index=False)
        adj.to_parquet(CACHE_DIR / "daily_601398_adj.parquet", index=False)
        manifest["tables"]["daily_601398_raw"] = {"rows": len(raw), "from": str(raw.date.min()),
                                                 "to": str(raw.date.max()), "source": "baostock 不复权"}
        manifest["tables"]["daily_601398_adj"] = {"rows": len(adj), "from": str(adj.date.min()),
                                                 "to": str(adj.date.max()), "source": "baostock 后复权"}

        for sym, (code, label) in BS_DAILY.items():
            log(f"[daily] {sym} {label}")
            df = _baostock_daily(code, "3", start="2015-01-01")
            df, iss = _check_daily(df, f"daily_{sym}")
            issues.extend(iss)
            df.to_parquet(CACHE_DIR / f"daily_{sym.replace('.', '_')}.parquet", index=False)
            manifest["tables"][f"daily_{sym}"] = {"rows": len(df), "from": str(df.date.min()),
                                                  "to": str(df.date.max()), f"source": "baostock 不复权"}
            time.sleep(0.5)
    finally:
        bs.logout()

    log("[daily] 1398.HK 前复权（腾讯）")
    hk = _tencent_hk(HK_SYMBOL)
    hk, iss = _check_daily(hk, "daily_1398.HK")
    issues.extend(iss)
    hk.to_parquet(CACHE_DIR / "daily_1398_HK.parquet", index=False)
    manifest["tables"]["daily_1398.HK"] = {"rows": len(hk), "from": str(hk.date.min()),
                                           "to": str(hk.date.max()), "source": "腾讯港股前复权"}

    manifest["issues"] = issues
    (CACHE_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
    return manifest


# ---------------------------------------------------------------- 读取
def cache_ready() -> bool:
    return (CACHE_DIR / "manifest.json").exists()


def load_table(name: str) -> pd.DataFrame:
    path = CACHE_DIR / name
    if not path.exists():
        raise FileNotFoundError(f"缓存缺失: {path}（先运行 python datahub.py）")
    return pd.read_parquet(path)


def manifest() -> dict:
    return json.loads((CACHE_DIR / "manifest.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 交易状态
def _trading_days() -> list:
    try:
        raw = load_table("daily_601398_raw.parquet")
        return sorted(raw["date"].dt.strftime("%Y-%m-%d").tolist())
    except FileNotFoundError:
        return []


def market_status(now: datetime | None = None) -> dict:
    """返回 data_time / session / delay_note。非交易日绝不当成盘中。"""
    now = now or datetime.now(CN_TZ)
    days = _trading_days()
    today = now.strftime("%Y-%m-%d")
    hm = now.hour * 60 + now.minute
    if now.weekday() >= 5:
        return {"status": "非交易日", "date": today, "detail": "周末休市"}
    if days and today not in days:
        return {"status": "非交易日", "date": today, "detail": "交易日历中无今日（节假日/停牌）"}
    if 570 <= hm < 690:
        return {"status": "盘中", "date": today, "detail": "上午连续竞价"}
    if 690 <= hm < 780:
        return {"status": "午休", "date": today, "detail": "11:30-13:00 休市，行情冻结"}
    if 780 <= hm < 900:
        return {"status": "盘中", "date": today, "detail": "下午连续竞价"}
    if hm >= 900:
        return {"status": "已收盘", "date": today, "detail": "15:00 后，最新为今日收盘"}
    return {"status": "非交易时段", "date": today, "detail": "开盘前，最新为上一交易日收盘"}


def live_quote(retries: int = 2) -> dict | None:
    """东方财富快照。失败返回 None（调用方降级到缓存收盘价）。"""
    fields = "f43,f44,f45,f46,f47,f48,f57,f58,f60,f86,f168,f169,f170,f50"
    url = ("https://push2.eastmoney.com/api/qt/stock/get?"
           + urllib.parse.urlencode({"secid": "1.601398", "fields": fields, "invt": "2", "fltt": "1"}))
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8")).get("data")
            if not data or not data.get("f43"):
                raise RuntimeError("空快照")
            scale = 100.0
            ts = data.get("f86")
            return {
                "price": data["f43"] / scale,
                "open": data["f46"] / scale,
                "high": data["f44"] / scale,
                "low": data["f45"] / scale,
                "prev_close": data["f60"] / scale,
                "volume": data.get("f47"),
                "amount": data.get("f48"),
                "volume_ratio": (data.get("f50") or 0) / 100 if data.get("f50") else None,
                "quote_time": datetime.fromtimestamp(ts, CN_TZ).isoformat(timespec="seconds") if ts else None,
                "source": "东方财富快照",
            }
        except Exception:  # noqa: BLE001
            time.sleep(1.0 * (i + 1))
    return None


if __name__ == "__main__":
    m = build_cache()
    print(json.dumps({"tables": m["tables"], "issues": m["issues"]}, ensure_ascii=False, indent=2))
