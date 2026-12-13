"""方法论层：点位还原 + 特征 + 事件 + 相似度检索 + 统计工具。

硬约束（全部在代码里实现，不靠报告口头声明）：
  1. 特征只用 t 时刻及之前的数据；未来收益只进 outcome 列，不参与建模。
  2. 训练集与测试集之间留 purge 间隔，且按交易日聚簇做 bootstrap。
  3. 回测用后复权日线算跨日收益，展示价位用不复权价；除权日附近的事件剔除。
  4. 交易成本显式扣除；T+1 约束体现在「最早次日收盘才能卖」。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

import datahub

BARS_PER_DAY = 48
TICK = 0.01            # 601398 最小变动价位
COMMISSION = 0.00025   # 万 2.5，双边
STAMP_TAX = 0.0005     # 卖出印花税

# 相似度特征：全部是 t 时刻可观测的
FEATURES = ["dd_high", "alpha", "vol_z", "dev_vwap", "gap", "ret_open", "pct250", "pb_pct"]


# ---------------------------------------------------------------- 数据装载
def load_minute(sym: str = "601398.SH") -> pd.DataFrame:
    df = datahub.load_table(f"minute_{sym.replace('.', '_')}.parquet").copy()
    df = df.sort_values("datetime").reset_index(drop=True)
    df["date"] = df["datetime"].dt.normalize()
    # 每个交易日内按出现顺序编号 1..48
    df["bar_idx"] = df.groupby("date").cumcount() + 1
    return df


def _pivot(df: pd.DataFrame, value: str) -> pd.DataFrame:
    return df.pivot_table(index="date", columns="bar_idx", values=value)


def _rolling_rank(s: pd.Series, window: int) -> float:
    s = s.dropna()
    if len(s) < 60:
        return np.nan
    tail = s.tail(window)
    return float((tail <= tail.iloc[-1]).mean())


def daily_context() -> pd.DataFrame:
    """日线上下文：除权日、价格/PB 分位、20/60 日动量、板块 alpha。"""
    raw = datahub.load_table("daily_601398_raw.parquet").sort_values("date").reset_index(drop=True)
    adj = datahub.load_table("daily_601398_adj.parquet").sort_values("date").reset_index(drop=True)
    m = raw.merge(adj[["date", "close"]].rename(columns={"close": "close_adj"}), on="date", how="left")

    # 复权因子突变 = 除权除息日
    m["factor"] = m["close_adj"] / m["close"]
    m["factor_chg"] = m["factor"].pct_change()
    m["exdiv"] = m["factor_chg"].abs() > 0.002

    m["ret1"] = m["close_adj"].pct_change()
    m["ret20"] = m["close_adj"].pct_change(20)
    m["ret60"] = m["close_adj"].pct_change(60)
    m["gap"] = m["open"] / m["preclose"] - 1
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = m["volume"] / m["volume"].rolling(20).median().shift(1).replace(0, np.nan)
        m["vol_z_d"] = np.log(ratio.where(ratio > 0))
    m["pct250"] = m["close_adj"].rolling(250, min_periods=120).apply(
        lambda x: (x <= x[-1]).mean(), raw=True)

    pb = m["pbMRQ"]
    m["pb_pct"] = pb.rolling(750, min_periods=250).apply(lambda x: (x <= x[-1]).mean(), raw=True)

    bank = datahub.load_table("daily_512800_SH.parquet").sort_values("date")
    bank = bank[["date", "close"]].rename(columns={"close": "bank_close"})
    m = m.merge(bank, on="date", how="left")
    m["bank_ret20"] = m["bank_close"].pct_change(20)
    m["alpha20"] = m["ret20"] - m["bank_ret20"]
    m["factor"] = m["close_adj"] / m["close"]
    m["factor_next"] = m["factor"].shift(-1)

    cols = ["date", "exdiv", "ret1", "ret20", "ret60", "gap", "vol_z_d", "pct250", "pb_pct",
            "alpha20", "close", "close_adj", "preclose", "pbMRQ", "turn", "bank_close",
            "factor", "factor_next", "tradestatus", "isST", "pctChg"]
    return m[cols]


# ---------------------------------------------------------------- 特征
def build_features() -> pd.DataFrame:
    df = load_minute("601398.SH")
    day_ctx = daily_context()

    # 当日上下文（开盘价、昨收），不包含未来
    first = df.groupby("date").agg(day_open=("open", "first")).reset_index()
    df = df.merge(first, on="date", how="left")
    df["prev_close"] = df["close"].shift(1).where(df["date"] != df["date"].shift(1))
    df["prev_close"] = df.groupby("date")["prev_close"].transform("first")
    df["gap_intraday"] = df["day_open"] / df["prev_close"] - 1
    df["gap"] = df["gap_intraday"]

    g = df.groupby("date")
    df["cum_high"] = g["high"].cummax()
    df["cum_low"] = g["low"].cummin()
    df["cum_amount"] = g["amount"].cumsum()
    df["cum_volume"] = g["volume"].cumsum()
    df["vwap"] = df["cum_amount"] / df["cum_volume"].replace(0, np.nan)
    df["ret_open"] = df["close"] / df["day_open"] - 1
    df["dd_high"] = df["close"] / df["cum_high"] - 1
    df["up_from_low"] = df["close"] / df["cum_low"] - 1
    df["dev_vwap"] = df["close"] / df["vwap"] - 1
    df["range_so_far"] = df["cum_high"] / df["cum_low"] - 1

    # 量能：最近 3 根 5min 成交量 / 过去 20 日同一时段的中位数（只用历史）
    vol = _pivot(df, "volume")
    vol3 = vol.T.rolling(3, min_periods=1).sum().T
    med = vol3.rolling(20, min_periods=10).median().shift(1)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = vol3 / med.replace(0, np.nan)
        z = np.log(ratio.where(ratio > 0))
    df["vol_z"] = z.stack(future_stack=True).reindex(
        pd.MultiIndex.from_frame(df[["date", "bar_idx"]])).to_numpy()

    # 板块：四大行等权篮子（同时间戳收益均值 + 同口径 T+1 收益，用于算超额）
    peer_parts = {}
    for code in ("601288.SH", "601939.SH", "601988.SH"):
        p = load_minute(code)
        day_open = p.groupby("date")["open"].transform("first")
        day_close = p.groupby("date")["close"].transform("last")
        next_close = p["date"].map(p.groupby("date")["close"].last().shift(-1))
        p["ret_open_p"] = p["close"] / day_open - 1
        p["fwd_t1_p"] = next_close / p["close"] - 1
        peer_parts[code] = p.set_index("datetime")[["ret_open_p", "fwd_t1_p"]]
    peer_df = pd.concat(peer_parts, axis=1)
    peer_df.columns = [f"{field}_{code.split('.')[0]}" for code, field in peer_df.columns]
    peer_df["peer_ret"] = peer_df[[c for c in peer_df if c.startswith("ret_open_p")]].mean(axis=1)
    peer_df["basket_t1"] = peer_df[[c for c in peer_df if c.startswith("fwd_t1_p")]].mean(axis=1)
    df = df.merge(peer_df[["peer_ret", "basket_t1"]], left_on="datetime", right_index=True, how="left")
    df["alpha"] = df["ret_open"] - df["peer_ret"]

    # 整数关口（0.10 元）穿越
    level = (df["close"] * 100).round().astype(int) // 10
    prev_level = level.groupby(df["date"]).shift(1)
    df["cross_down_level"] = (level < prev_level) & (df["close"] < df["close"].groupby(df["date"]).shift(1))

    # 慢变量（日线，t 日收盘后可用；盘中用前一日值避免未来函数）
    ctx = day_ctx.copy()
    for col in ("pct250", "pb_pct", "ret20", "ret60", "alpha20", "vol_z_d", "exdiv", "ret1", "preclose"):
        ctx[col] = ctx[col].shift(1)
    df = df.merge(ctx[["date", "pct250", "pb_pct", "ret20", "ret60", "alpha20", "vol_z_d",
                       "exdiv", "ret1"]], on="date", how="left")
    # 复权因子不参与特征，只用于把跨除权日的收益修正回真实收益
    df = df.merge(day_ctx[["date", "factor", "factor_next"]], on="date", how="left")

    # 未来结果（仅用于评估，绝不进入特征）
    close_pivot = _pivot(df, "close")
    day_close = df.groupby("date")["close"].last()
    next_close = day_close.shift(-1)
    next_open = df.groupby("date")["open"].first().shift(-1)

    def fwd(bars: int) -> pd.Series:
        shifted = close_pivot.shift(-bars, axis=1)
        val = shifted.stack(future_stack=True)
        return val.reindex(pd.MultiIndex.from_frame(df[["date", "bar_idx"]])).to_numpy()

    df["fwd_30"] = fwd(6) / df["close"] - 1
    df["fwd_60"] = fwd(12) / df["close"] - 1
    df["fwd_close"] = df["date"].map(day_close) / df["close"] - 1
    df["fwd_t1"] = df["date"].map(next_close) / df["close"] - 1
    df["fwd_t1_adj"] = (1 + df["fwd_t1"]) * (df["factor_next"] / df["factor"]) - 1
    df["excess_t1"] = df["fwd_t1"] - df["basket_t1"]
    df["next_open"] = df["date"].map(next_open)
    df["t1_gap"] = df["next_open"] / df["close"] - 1

    return df


def detect_events(df: pd.DataFrame, thr: float = 0.008, min_bar: int = 4,
                  max_bar: int = 42, exclude_days=None) -> pd.DataFrame:
    """当日首次跌破「相对日内高点 thr」的事件（模拟 9.10 → 9.00 那一刻）。

    每个交易日只取一次，避免同一天多次穿越造成的样本重叠；
    exclude_days 用于剔除除权日及其次日（复权跳变不算异常下跌）。
    """
    hit = df["dd_high"] <= -thr
    first = hit & ~hit.groupby(df["date"]).shift(1, fill_value=False)
    cand = first & (df["bar_idx"] >= min_bar) & (df["bar_idx"] <= max_bar)
    if exclude_days is not None:
        cand = cand & ~df["date"].isin(exclude_days)
    seen = cand.groupby(df["date"]).cumsum() - cand.astype(int)
    return df.loc[cand & (seen == 0)].copy()


def exdiv_days() -> set:
    """除权日 + 下一交易日：把分红跳空从「异常下跌」里排除。"""
    ctx = daily_context().sort_values("date").reset_index(drop=True)
    days = ctx.loc[ctx["exdiv"], "date"]
    nxt = ctx["date"].shift(-1)[ctx["exdiv"]]
    return set(days) | set(nxt.dropna())


# ---------------------------------------------------------------- 日线面板（传导路径检验用）
def daily_panel() -> pd.DataFrame:
    """个股、板块、国债代理、创业板、H 股的日线收益面板。

    超额收益一律相对银行 ETF（512800），避免用绝对涨跌冒充 alpha。
    """
    ctx = daily_context().sort_values("date")[["date", "close_adj"]].copy()
    ctx["ret"] = ctx["close_adj"].pct_change()

    def ret_of(name: str, col: str) -> pd.DataFrame:
        d = datahub.load_table(name).sort_values("date")[["date", "close"]].copy()
        d[col] = d["close"].pct_change()
        return d[["date", col]]

    p = ctx.drop(columns=["close_adj"])
    for name, col in (("daily_512800_SH.parquet", "bank_ret"),
                      ("daily_511260_SH.parquet", "bond_ret"),
                      ("daily_399006_SZ.parquet", "tech_ret"),
                      ("daily_000300_SH.parquet", "hs300_ret")):
        p = p.merge(ret_of(name, col), on="date", how="left")

    hk = datahub.load_table("daily_1398_HK.parquet").sort_values("date")[["date", "close"]].copy()
    hk["hk_ret"] = hk["close"].pct_change()
    p = p.merge(hk[["date", "hk_ret"]], on="date", how="left")

    p["ex1"] = p["ret"] - p["bank_ret"]
    p["bond5"] = p["bond_ret"].rolling(5).sum()          # >0 = 国债涨 = 收益率下行
    p["bond20"] = p["bond_ret"].rolling(20).sum()
    p["tech5"] = p["tech_ret"].rolling(5).sum() - p["bank_ret"].rolling(5).sum()
    p["tech20"] = p["tech_ret"].rolling(20).sum() - p["bank_ret"].rolling(20).sum()
    p["ah_div"] = p["hk_ret"] - p["ret"]                 # A 相对 H 的当日强弱（未含汇率）
    for k in (1, 5, 20):
        p[f"ex_fwd{k}"] = p["ex1"].rolling(k).sum().shift(-k)
    return p



def dividend_series() -> pd.DataFrame:
    raw = datahub.load_table("daily_601398_raw.parquet").sort_values("date").reset_index(drop=True)
    adj = datahub.load_table("daily_601398_adj.parquet").sort_values("date").reset_index(drop=True)
    m = raw[["date", "close", "preclose"]].merge(
        adj[["date", "close"]].rename(columns={"close": "close_adj"}), on="date", how="left")
    m["factor"] = m["close_adj"] / m["close"]
    m["factor_prev"] = m["factor"].shift(1)
    m["exdiv"] = (m["factor"] / m["factor_prev"] - 1).abs() > 0.002
    m["div_ps"] = np.where(m["exdiv"], m["preclose"] * (1 - m["factor_prev"] / m["factor"]), 0.0)
    m["div_ttm"] = m["div_ps"].rolling(252, min_periods=60).sum()
    m["div_yield"] = m["div_ttm"] / m["close"]
    return m[["date", "div_ps", "div_ttm", "div_yield", "exdiv"]]


def resample_10min(df: pd.DataFrame) -> pd.DataFrame:
    """免费接口没有原生 10 分钟线，用当日连续两根 5 分钟线合成。"""
    tmp = df.copy()
    tmp["slot"] = (tmp["bar_idx"] - 1) // 2
    agg = tmp.groupby(["date", "slot"]).agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"), amount=("amount", "sum"),
        datetime=("datetime", "last")).reset_index()
    return agg


def snapshot(df: pd.DataFrame, at: pd.Timestamp) -> pd.Series:
    """还原 at 时刻的盘面快照：只取 datetime ≤ at 的 bar。"""
    day = at.normalize()
    today = df[(df["date"] == day) & (df["datetime"] <= at)]
    if today.empty:
        raise ValueError(f"{at} 无可用 bar（非交易日或开盘前）")
    last = today.iloc[-1]
    snap = last.copy()
    snap["bars_used"] = len(today)
    snap["cum_volume"] = today["volume"].sum()
    snap["cum_amount"] = today["amount"].sum()
    snap["day_vwap"] = snap["cum_amount"] / snap["cum_volume"] if snap["cum_volume"] else np.nan
    prev = df[df["date"] < day]["volume"].groupby(df["date"]).sum().tail(20)
    snap["vol_ratio"] = snap["cum_volume"] / (prev.mean() * len(today) / BARS_PER_DAY) if len(prev) else np.nan
    bars_today = today["close"].pct_change().dropna()
    snap["rv_30m"] = bars_today.tail(6).std()
    hist = (df[df["date"] < day].groupby("date")["close"].pct_change().groupby(
        df[df["date"] < day]["date"]).std().tail(20).mean())
    snap["rv_ratio"] = snap["rv_30m"] / hist if hist else np.nan
    rng = snap["cum_high"] - snap["cum_low"]
    snap["pos_in_range"] = (snap["close"] - snap["cum_low"]) / rng if rng else np.nan
    return snap


# ---------------------------------------------------------------- 统计工具
def cluster_bootstrap(values: np.ndarray, clusters: np.ndarray, n_boot: int = 2000,
                      seed: int = 7) -> tuple[float, float, float]:
    """按交易日聚簇重采样，避免同日重叠样本把显著性吹高。"""
    rng = np.random.default_rng(seed)
    uniq = np.unique(clusters)
    idx_by_cluster = {c: np.where(clusters == c)[0] for c in uniq}
    means = []
    for _ in range(n_boot):
        pick = rng.choice(uniq, size=len(uniq), replace=True)
        idx = np.concatenate([idx_by_cluster[c] for c in pick])
        means.append(values[idx].mean())
    means = np.array(means)
    return float(np.mean(values)), float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def auc_score(y: np.ndarray, p: np.ndarray) -> float:
    y = np.asarray(y).astype(bool)
    p = np.asarray(p, dtype=float)
    if y.all() or (~y).all():
        return float("nan")
    order = np.argsort(p)
    ranks = np.empty(len(p))
    ranks[order] = np.arange(1, len(p) + 1)
    n1 = y.sum()
    n0 = len(y) - n1
    return float((ranks[y].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def brier(y: np.ndarray, p: np.ndarray) -> float:
    return float(np.mean((np.asarray(p, dtype=float) - np.asarray(y, dtype=float)) ** 2))


def net_return(gross: float, price: float) -> float:
    """往返净收益：佣金双边 + 卖出印花税 + 滑点各 1 个 tick。"""
    cost = 2 * COMMISSION + STAMP_TAX + 2 * (TICK / price)
    return gross - cost


@dataclass
class AnalogResult:
    n_train: int
    p_up: float
    expected: float
    analog_median: float


def analog_predict(train: pd.DataFrame, row: pd.Series, outcome: str = "fwd_30",
                   k: int = 60, min_train: int = 60,
                   features: list[str] | None = None) -> AnalogResult | None:
    """相似度检索器：标准化欧氏距离取 k 近邻，返回经验上涨概率。"""
    if len(train) < min_train:
        return None
    feats = features or FEATURES
    X = train[feats].to_numpy(dtype=float)
    mu = np.array([0.0 if np.isnan(col).all() else np.nanmean(col) for col in X.T])
    sd = np.array([1.0 if np.isnan(col).all() else np.nanstd(col) for col in X.T])
    sd[sd == 0] = 1.0
    X = np.nan_to_num((X - mu) / sd, nan=0.0, posinf=0.0, neginf=0.0)
    q = row[feats].to_numpy(dtype=float)
    q = np.nan_to_num((q - mu) / sd, nan=0.0, posinf=0.0, neginf=0.0)
    dist = np.sqrt(((X - q) ** 2).sum(axis=1))
    take = np.argsort(dist)[:min(k, len(train))]
    y = train[outcome].to_numpy()[take]
    y = y[~np.isnan(y)]
    if len(y) < 10:
        return None
    return AnalogResult(n_train=len(train), p_up=float((y > 0).mean()),
                        expected=float(y.mean()), analog_median=float(np.median(y)))


def walk_forward_analog(df: pd.DataFrame, events: pd.DataFrame, outcome: str = "fwd_30",
                        purge_days: int = 5, k: int = 60,
                        features: list[str] | None = None) -> pd.DataFrame:
    """逐事件前推：训练集只含 purge_days 之前的样本。"""
    rows = []
    for _, ev in events.sort_values("datetime").iterrows():
        cutoff = ev["date"] - np.timedelta64(purge_days, "D")
        train = events[events["date"] <= cutoff]
        res = analog_predict(train, ev, outcome=outcome, k=k, features=features)
        if res is None:
            continue
        base = train[outcome].dropna()
        rows.append({
            "datetime": ev["datetime"], "date": ev["date"], "close": ev["close"],
            "dd_high": ev["dd_high"], "alpha": ev["alpha"], "vol_z": ev["vol_z"],
            "bar_idx": ev["bar_idx"], "p_up": res.p_up, "expected": res.expected,
            "baseline_p": float((base > 0).mean()), "n_train": res.n_train,
            "actual": ev[outcome], "up": float(ev[outcome] > 0) if not np.isnan(ev[outcome]) else np.nan,
        })
    return pd.DataFrame(rows)
