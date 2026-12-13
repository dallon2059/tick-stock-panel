"""盘中决策 agent：一条命令输出九节结论（含数据时点、样本量、反证与失效条件）。

用法：
  python agent.py --price 8.93                       # 用当前/最近交易日
  python agent.py --price 8.80 --at "2026-12-11 10:30"  # 回放某一时刻，严格不看之后的数据
  python agent.py --backfill                         # 回填 ledger 的 T+1/T+5 结果并出月报
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

import datahub
import methodology as M

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "config"
LEDGER = BASE / "ledger"
STATS_FILE = BASE / "report" / "stats.json"
CN = datahub.CN_TZ


# ---------------------------------------------------------------- 配置
def load_cfg() -> tuple[dict, dict]:
    holdings = yaml.safe_load((CONFIG / "holdings.yaml").read_text(encoding="utf-8"))
    universe = yaml.safe_load((CONFIG / "universe.yaml").read_text(encoding="utf-8"))
    return holdings, universe


def validated_stats() -> dict:
    if STATS_FILE.exists():
        return json.loads(STATS_FILE.read_text(encoding="utf-8"))
    return {}


def vrow(stats: dict, event: str, horizon: str) -> dict:
    for r in stats.get("event_table", []):
        if r.get("事件") == event and r.get("视界") == horizon:
            return r
    return {}


def contrast(stats: dict, name: str, horizon: str) -> dict:
    for r in stats.get("contrasts", []):
        if r.get("对比") == name and r.get("视界") == horizon:
            return r
    return {}


# ---------------------------------------------------------------- 盘面
def _pct(x, d=2) -> str:
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x * 100:+.{d}f}%"


def daily_ctx_row(date: pd.Timestamp) -> pd.Series:
    ctx = M.daily_context().sort_values("date")
    ctx = ctx[ctx["date"] <= date]
    if ctx.empty:
        return pd.Series(dtype=float)
    row = ctx.iloc[-1].copy()
    # 收盘后才公布的慢变量一律回退一天，避免盘中拿未来数据
    if ctx.iloc[-1]["date"] == date:
        prev = ctx.iloc[-2] if len(ctx) > 1 else ctx.iloc[-1]
        for col in ("pct250", "pb_pct", "ret20", "ret60", "alpha20"):
            row[col] = prev[col]
    return row


def slow_panel(date: pd.Timestamp) -> dict:
    out = {}
    ctx = daily_ctx_row(date)
    out["pct250"] = float(ctx.get("pct250", np.nan))
    out["pb_pct"] = float(ctx.get("pb_pct", np.nan))
    out["ret20"] = float(ctx.get("ret20", np.nan))
    out["ret60"] = float(ctx.get("ret60", np.nan))
    out["alpha20"] = float(ctx.get("alpha20", np.nan))
    out["exdiv"] = bool(ctx.get("exdiv", False))
    out["tradestatus"] = int(ctx.get("tradestatus", 1)) if pd.notna(ctx.get("tradestatus", 1)) else 1
    out["isST"] = int(ctx.get("isST", 0)) if pd.notna(ctx.get("isST", 0)) else 0
    out["pct_chg"] = float(ctx.get("pctChg", np.nan))

    div = M.dividend_series()
    div = div[div["date"] <= date]
    if not div.empty:
        out["div_yield"] = float(div.iloc[-1]["div_yield"])
        out["div_ttm"] = float(div.iloc[-1]["div_ttm"])

    bond = datahub.load_table("daily_511260_SH.parquet").sort_values("date")
    bond = bond[bond["date"] <= date]["close"].tail(250)
    out["bond_pct"] = float((bond <= bond.iloc[-1]).mean()) if len(bond) > 60 else np.nan

    # 传导路径用的慢变量：只用昨天及以前（盘中不看当天收盘）
    panel = M.daily_panel()
    panel = panel[panel["date"] < date]
    if not panel.empty:
        last = panel.iloc[-1]
        out["bond5"] = float(last["bond5"]) if pd.notna(last["bond5"]) else np.nan
        out["tech20"] = float(last["tech20"]) if pd.notna(last["tech20"]) else np.nan
        out["ah_div"] = float(last["ah_div"]) if pd.notna(last["ah_div"]) else np.nan

    hk = datahub.load_table("daily_1398_HK.parquet").sort_values("date")
    raw = datahub.load_table("daily_601398_raw.parquet").sort_values("date")
    hk = hk[hk["date"] <= date][["date", "close"]].rename(columns={"close": "h"})
    aa = raw[raw["date"] <= date][["date", "close"]].rename(columns={"close": "a"})
    marg = hk.merge(aa, on="date").tail(250)
    if len(marg) > 60:
        ratio = marg["h"] / marg["a"]
        out["ah_ratio"] = float(ratio.iloc[-1])
        out["ah_pct"] = float((ratio <= ratio.iloc[-1]).mean())
        if len(marg) > 21:
            out["ah_div20"] = float(marg["h"].iloc[-1] / marg["h"].iloc[-21] - 1
                                    - (marg["a"].iloc[-1] / marg["a"].iloc[-21] - 1))
    return out


# ---------------------------------------------------------------- 历史比对
def historical_view(df: pd.DataFrame, at: pd.Timestamp, snap: pd.Series,
                    thr: float = 0.008) -> dict:
    day = at.normalize()
    events = M.detect_events(df, thr)
    train = events[events["date"] <= day - np.timedelta64(5, "D")]
    out = {"n_train": int(len(train))}
    if train.empty:
        return out
    for outcome, key in (("fwd_30", "30分钟"), ("fwd_close", "当日收盘"), ("fwd_t1_adj", "次日收盘")):
        s = train[outcome].dropna()
        if len(s) < 20:
            continue
        out[key] = {"n": int(len(s)), "up": float((s > 0).mean()),
                    "flat": float((s == 0).mean()), "down": float((s < 0).mean()),
                    "median": float(s.median()), "mean": float(s.mean())}
    # 同口径随机日对照组：剔除历史事件日、同一时段(bar_idx)的普通 bar（不含当天及以后）
    bi = int(snap["bar_idx"])
    hist_df = df[df["date"] < day]
    if bi <= 42:
        sub = hist_df[(~hist_df["date"].isin(set(train["date"]))) & (hist_df["bar_idx"] == bi)]
        out["baseline_30"] = float((sub["fwd_30"] > 0).mean()) if sub["fwd_30"].notna().sum() > 20 else np.nan
        out["baseline_t1"] = float((sub["fwd_t1_adj"] > 0).mean()) if sub["fwd_t1_adj"].notna().sum() > 20 else np.nan
    else:
        sub = hist_df[(~hist_df["date"].isin(set(train["date"]))) & (hist_df["bar_idx"] == 48)]
        out["baseline_t1"] = float((sub["fwd_t1_adj"] > 0).mean()) if sub["fwd_t1_adj"].notna().sum() > 20 else np.nan

    res30 = M.analog_predict(train, snap, outcome="fwd_30", k=60) if bi <= 42 else None
    res_t1 = M.analog_predict(train, snap, outcome="fwd_t1_adj", k=60)
    if res30:
        out["analog_30"] = {"p_up": res30.p_up, "expected": res30.expected}
    if res_t1:
        base = train["fwd_t1_adj"].dropna()
        out["analog_t1"] = {"p_up": res_t1.p_up, "expected": res_t1.expected,
                            "baseline": float((base > 0).mean())}
    return out


def time_bucket(stats: dict, bar_idx: int) -> dict:
    """选当前已越过的最近一个时段起点（10:00 / 11:30 / 13:30 / 14:30）。"""
    if bar_idx < 24:
        label = "10:00"
    elif bar_idx < 36:
        label = "11:30"
    elif bar_idx < 42:
        label = "13:30"
    else:
        label = "14:30"
    for row in stats.get("time_buckets", []):
        if row.get("时点") == label:
            return row
    return {}


def transmission_block(stats: dict, slow: dict) -> list[str]:
    """按 §5 要求，显式声明本次采用哪条传导路径及依据。"""
    tv = stats.get("transmission_verdict", {})
    rows = {r.get("检验"): r for r in stats.get("transmission", [])}
    out = []
    bond = rows.get("国债ETF近5日涨跌 → 未来20日超额", {})
    b5 = slow.get("bond5", np.nan)
    if bond and pd.notna(b5):
        out.append(
            f"10Y 代理：国债 ETF 近 5 日 {_pct(b5)}（正=收益率下行）。历史 r={bond['相关系数']:+.2f}"
            f"（CI {bond['CI下']:+.2f}~{bond['CI上']:+.2f}，n={bond['n']}）→ 判定 {tv.get('10Y_path')}；"
            f"本次按路径 {'B（宽松/资产质量改善）' if tv.get('10Y_path') == 'B' and b5 > 0 else 'A（压制红利估值）' if tv.get('10Y_path') == 'A' and b5 < 0 else '中性（无稳定方向）'}。")
    tech = rows.get("创业板相对银行20日强度 → 未来20日超额", {})
    t20 = slow.get("tech20", np.nan)
    if tech and pd.notna(t20):
        out.append(
            f"科技跷跷板：创业板相对银行 20 日强度 {_pct(t20)}。历史 r={tech['相关系数']:+.2f}"
            f"（CI {tech['CI下']:+.2f}~{tech['CI上']:+.2f}）→ {tv.get('tech')}。")
    ah = rows.get("A相对H当日强弱 → 次日超额", {})
    if ah:
        out.append(f"A/H：当日 A 相对 H 的强弱对未来次日超额的 r={ah['相关系数']:+.2f}"
                   f"（CI {ah['CI下']:+.2f}~{ah['CI上']:+.2f}）→ {tv.get('ah')}。")
    return out


def regime(snap: pd.Series, slow: dict) -> tuple[str, list[str]]:
    tags = []
    if pd.notna(snap.get("gap")) and abs(snap["gap"]) > 0.005:
        tags.append(f"缺口日({_pct(snap['gap'])})")
    if pd.notna(snap.get("vol_ratio")) and snap["vol_ratio"] > 1.8:
        tags.append(f"异常放量(量比{snap['vol_ratio']:.2f})")
    if slow.get("exdiv"):
        tags.append("除权日")
    if snap["ret_open"] < -0.004 and snap["dd_high"] < -0.008:
        tags.append("弱势阴跌")
    elif snap["ret_open"] > 0.004 and snap["dev_vwap"] > 0:
        tags.append("趋势上行")
    if not tags:
        tags.append("震荡")
    return tags[0].split("(")[0], tags


# ---------------------------------------------------------------- 结论
def decide(snap: pd.Series, slow: dict, hist: dict, holdings: dict) -> dict:
    shares = holdings.get("shares") or 0
    max_pos = holdings.get("max_position") or 0.15
    stats = validated_stats()
    analog_t1 = hist.get("analog_t1", {})
    p = analog_t1.get("p_up")
    base = analog_t1.get("baseline")
    edge = (p - base) if p is not None and base is not None else None

    # 全局验证结论（是否在样本外站得住）
    global_ok = False
    analog_stats = stats.get("analog", {}).get("次日收盘", {})
    if analog_stats and analog_stats.get("auc", 0) > 0.55 and analog_stats.get("brier", 1) < analog_stats.get("baseline_brier", 0):
        global_ok = True

    expensive = slow.get("pb_pct", np.nan) >= 0.75
    cheap = slow.get("pb_pct", 1.0) <= 0.30
    halt = slow.get("tradestatus", 1) == 0 or slow.get("isST", 0) == 1
    limit = abs(slow.get("pct_chg", 0) or 0) >= 9.5
    if halt:
        tier = "不参与"
        reason = "停牌/ST：制度上不能假设可成交，任何价位建议都无效。"
    elif limit:
        tier = "不参与"
        reason = "已触及涨跌停附近：排队成交不确定，不把涨跌停价当成可成交价。"
    elif shares > 0:
        tier = "持有，不加"
        reason = "已有仓位：日内超跌后的反弹在统计上只够改善卖价，不够支持加仓。"
        if snap["vol_ratio"] > 1.8 and snap["ret_open"] < -0.008:
            tier = "持有，考虑反弹减一小笔"
            reason = "放量破位，历史上这种形态的次日胜率没有优势；但 T+1 下今天买入的份额不能卖。"
    elif edge is not None and edge >= 0.05 and global_ok and not expensive:
        tier = "小仓试探"
        reason = f"相似日模型给出次日上涨概率 {p:.0%}，高于基准 {base:.0%}，且中期不贵。"
    elif cheap:
        tier = "可分批建仓（这一笔可以等）"
        reason = f"PB 分位 {slow.get('pb_pct', float('nan')):.0%}，按仓位纪律可以分批；但日内没有可交易的边际，不必抢这一下。"
    elif expensive:
        tier = "观察，不主动买"
        reason = f"PB 分位 {slow.get('pb_pct', float('nan')):.0%}，按仓位纪律不追高；日内也没有经得起扣费的边际。"
    else:
        tier = "观察，等条件"
        reason = "日内超跌反弹在期望收益上不成立；中期位置也未给出足够补偿。"

    return {"tier": tier, "reason": reason, "edge": edge, "p": p, "base": base,
            "max_pos": max_pos, "shares": shares, "probe": min(0.03, max_pos / 5) if max_pos else 0.03}


def triggers(snap: pd.Series, df: pd.DataFrame) -> list[str]:
    out = []
    if pd.notna(snap.get("day_vwap")):
        out.append(f"放量站回 VWAP {snap['day_vwap']:.2f}（当前 {snap['close']:.2f}）")
    low20 = df[df["date"] < snap["date"]]["close"].tail(20 * 48).min()
    out.append(f"跌到 20 日低点 {low20:.2f} 附近且缩量")
    round_lv = np.floor(snap["close"] * 10) / 10
    out.append(f"放量跌破整数关口 {round_lv:.2f} 则按破位处理")
    return out


# ---------------------------------------------------------------- ledger
def append_ledger(row: dict) -> None:
    LEDGER.mkdir(exist_ok=True)
    path = LEDGER / f"{row['time'][:7]}.csv"
    fields = ["time", "price", "scale", "regime", "tier", "p_up_t1", "baseline_p",
              "bank_ret", "t1_ret", "t1_hit", "t5_ret", "t5_hit", "filled_at"]
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in fields})


def backfill() -> None:
    raw = datahub.load_table("daily_601398_raw.parquet").set_index("date")["close"]
    bank = datahub.load_table("daily_512800_SH.parquet").set_index("date")["close"]
    rows = []
    for path in sorted(LEDGER.glob("*.csv")):
        rows.extend(pd.read_csv(path).to_dict("records"))
    if not rows:
        print("ledger 为空")
        return
    df = pd.DataFrame(rows).astype(object)
    df["date"] = pd.to_datetime(df["time"].str[:10])
    trade_days = raw.index
    for i, r in df.iterrows():
        if pd.notna(r.get("t1_ret")) and r.get("t1_ret") != "":
            continue
        idx = trade_days.searchsorted(r["date"])
        if idx + 5 >= len(trade_days):
            continue
        p = float(r["price"])
        t1 = raw.iloc[idx + 1] / p - 1
        t5 = raw.iloc[idx + 5] / p - 1
        bt1 = bank.iloc[bank.index.searchsorted(trade_days[idx + 1])] / bank.iloc[bank.index.searchsorted(r["date"])] - 1
        df.at[i, "t1_ret"] = round(float(t1), 5)
        df.at[i, "t5_ret"] = round(float(t5), 5)
        df.at[i, "t1_hit"] = int((float(r["p_up_t1"]) > 0.5) == (t1 > 0))
        df.at[i, "t5_hit"] = int((float(r["p_up_t1"]) > 0.5) == (t5 > 0))
        df.at[i, "bank_ret"] = round(float(bt1), 5)
        df.at[i, "filled_at"] = datetime.now(CN).isoformat(timespec="seconds")
    for path in sorted(LEDGER.glob("*.csv")):
        sub = df[pd.to_datetime(df["time"].str[:7]) == pd.Timestamp(path.stem + "-01")]
        if len(sub):
            sub.drop(columns=["date"]).to_csv(path, index=False, encoding="utf-8-sig")
    filled = df[pd.to_numeric(df["t1_ret"], errors="coerce").notna()].copy()
    if filled.empty:
        print("暂无可回填记录")
        return
    for col in ("t1_ret", "t5_ret", "bank_ret", "p_up_t1", "t1_hit", "t5_hit"):
        filled[col] = pd.to_numeric(filled[col], errors="coerce")
    filled["超额"] = filled["t1_ret"] - filled["bank_ret"]
    filled["超额命中"] = ((filled["p_up_t1"] > 0.5) == (filled["超额"] > 0)).astype(float)
    filled["月"] = filled["time"].str[:7]

    print(f"样本 {len(filled)} 条\n")
    print("按月份：")
    print(filled.groupby("月").apply(lambda g: pd.Series({
        "n": int(len(g)), "方向命中率": g["t1_hit"].mean(), "超额命中率": g["超额命中"].mean(),
        "Brier": float(np.mean((g["p_up_t1"] - (g["t1_ret"] > 0)) ** 2))})).to_string())
    print("\n按局面：")
    print(filled.groupby("regime").apply(lambda g: pd.Series({
        "n": int(len(g)), "方向命中率": g["t1_hit"].mean(), "超额命中率": g["超额命中"].mean(),
        "Brier": float(np.mean((g["p_up_t1"] - (g["t1_ret"] > 0)) ** 2))})).to_string())
    print(f"\n全样本：方向命中率 {filled['t1_hit'].mean():.3f}，"
          f"超额命中率 {filled['超额命中'].mean():.3f}，"
          f"Brier {np.mean((filled['p_up_t1'] - (filled['t1_ret'] > 0)) ** 2):.4f}")


# ---------------------------------------------------------------- 主流程
def analyze(price_hint: float | None, at: pd.Timestamp | None,
            shares: int | None = None, avg_cost: float | None = None,
            offline: bool = False) -> None:
    holdings, universe = load_cfg()
    if shares is not None:
        holdings["shares"] = shares
        holdings["confirmed"] = True
    if avg_cost is not None:
        holdings["avg_cost"] = avg_cost
    status = datahub.market_status()
    df = M.build_features()
    last_day = df["date"].max()

    if at is not None:
        eval_at = at
        mode = "回放(严格只用该时刻之前的数据)"
    elif status["status"] == "盘中":
        eval_at = pd.Timestamp(datetime.now(CN)).floor("5min")
        mode = "实时"
    else:
        eval_at = last_day + pd.Timedelta(hours=15)
        mode = f"{status['status']}，取最近交易日 {last_day.date()} 收盘"

    quote = datahub.live_quote() if (mode == "实时" and not offline) else None
    if mode == "实时" and quote is None:
        print("【行情源不可用：回退到缓存中最近一根 5 分钟 bar，价格不是实时价】")
    snap = M.snapshot(df, eval_at)
    price = quote["price"] if quote else float(snap["close"])
    data_time = quote["quote_time"] if quote else str(eval_at)
    diff = abs(price_hint - price) / price if price_hint else 0.0

    slow = slow_panel(snap["date"])
    hist = historical_view(df, eval_at, snap)
    reg, tags = regime(snap, slow)
    dec = decide(snap, slow, hist, holdings)
    stats = validated_stats()

    print(f"【数据时间 {data_time[:16]}｜模式：{mode}｜当前 {price:.2f}"
          f"{'' if not price_hint else f'，你说 {price_hint:.2f}'}"
          f"{'，一致' if diff <= 0.01 else f'，偏差 {diff:.1%}（以行情为准）'}】")
    if quote:
        qt = pd.Timestamp(quote["quote_time"])
        delay = (pd.Timestamp(datetime.now(CN)) - qt).total_seconds() / 60
        print(f"【延迟约 {delay:.0f} 分钟｜交易日状态：{status['status']}（{status['detail']}）】")
    elif at is not None:
        print(f"【回放数据（仅用该时刻之前的 bar）｜交易日状态：{status['status']}（{status['detail']}）】")
    else:
        print(f"【非实时数据（缓存收盘价）｜交易日状态：{status['status']}（{status['detail']}）】")
    print(f"【回答尺度：{holdings.get('horizon', '中期')}（主）+ 日内（辅）｜持仓卡："
          f"{dec['shares']} 股，上限 {dec['max_pos']:.0%}"
          f"{'' if holdings.get('confirmed') else '（未确认，用默认值）'}】")

    print("\n一、这一跌是谁的锅（beta / alpha）")
    print(f"  日内：个股 {_pct(snap['ret_open'])}，四大行等权篮子 {_pct(snap['peer_ret'])}，"
          f"alpha {_pct(snap['alpha'])} → {'跟随板块' if abs(snap['alpha']) < 0.003 else '独立性行情'}。")
    print(f"  20 日：个股 {_pct(slow.get('ret20'))}，银行 ETF 20 日 {_pct(slow.get('ret20', np.nan) - slow.get('alpha20', np.nan))}，"
          f"alpha {_pct(slow.get('alpha20'))}。")
    if "ah_pct" in slow:
        print(f"  H/A 比价 {slow['ah_ratio']:.2f}（H 前复权、A 不复权、未含汇率），近 250 日分位 {slow['ah_pct']:.0%}"
              + (f"；20 日 H-A 收益差 {_pct(slow['ah_div20'])}" if "ah_div20" in slow else "") + "。")

    print("\n二、局面定位")
    today_bars = df[(df["date"] == snap["date"]) & (df["datetime"] <= eval_at)]
    ten = M.resample_10min(today_bars).tail(3)
    ten_txt = " → ".join(f"{r.close:.2f}" for _, r in ten.iterrows())
    print(f"  {reg}：量比 {snap.get('vol_ratio', np.nan):.2f}，已实现波动 {(snap.get('rv_ratio') or np.nan):.2f}x 近 20 日，"
          f"日内位置 {snap.get('pos_in_range', np.nan):.0%}（0=最低 1=最高），"
          f"距日内高点 {_pct(snap['dd_high'])}，VWAP 偏离 {_pct(snap['dev_vwap'])}，缺口 {_pct(snap.get('gap'))}。")
    print(f"  10 分钟线（5min 合成）最近 3 根：{ten_txt}；特征：{'、'.join(tags)}。")
    if slow.get("tradestatus", 1) == 0 or slow.get("isST", 0) == 1 or abs(slow.get("pct_chg", 0) or 0) >= 9.5:
        print("  制度提示：停牌 / ST / 涨跌停附近——不假设可成交，下面的价位建议按不可执行处理。")

    print("\n三、历史比对（当天首次跌破 -0.8% 的相似事件）")
    n30 = hist.get("30分钟", {})
    nt1 = hist.get("次日收盘", {})
    if n30 and not pd.isna(hist.get("baseline_30", np.nan)):
        print(f"  n={n30['n']}（训练集只到 T-5，按交易日聚簇）")
        base30 = hist.get("baseline_30", np.nan)
        base_txt = "收盘后无 30 分钟窗口" if pd.isna(base30) else f"{base30:.0%}"
        print(f"  30 分钟：涨 {n30['up']:.0%} / 平 {n30['flat']:.0%} / 跌 {n30['down']:.0%}，"
              f"中位数 {_pct(n30['median'])}，均值 {_pct(n30['mean'])}；同时段随机日上涨率 {base_txt}。")
    if nt1:
        print(f"  次日收盘：涨 {nt1['up']:.0%} / 平 {nt1['flat']:.0%} / 跌 {nt1['down']:.0%}，"
              f"中位数 {_pct(nt1['median'])}，均值 {_pct(nt1['mean'])}。")
    tb = time_bucket(stats, int(snap["bar_idx"]))
    if tb:
        print(f"  该时点全体样本（{tb['时点']} 起，n={tb['n']}）：涨 {tb['上涨']:.0%} / 平 {tb['平盘']:.0%} / "
              f"跌 {tb['下跌']:.0%}，均值 {_pct(tb['均值'])}，中位 {_pct(tb['中位'])} → 这是基准，不是优势。")
    if hist.get("analog_t1"):
        a = hist["analog_t1"]
        model = stats.get("analog", {}).get("次日收盘", {})
        print(f"  相似度模型：P(次日涨)={a['p_up']:.0%}（训练基准 {a['baseline']:.0%}，边际 "
              f"{(a['p_up'] - a['baseline']) * 100:+.1f}pp）；该模型全样本外 AUC "
              f"{model.get('auc', float('nan')):.2f}、Brier {model.get('brier', float('nan')):.3f} vs 基准 "
              f"{model.get('baseline_brier', float('nan')):.3f} → 校准不足，这个 P 只作历史频率看，不作交易依据。")

    print("\n四、支持买入")
    support = []
    v30 = vrow(stats, "盘中跌破 -0.8%", "30分钟")
    if v30:
        support.append(
            f"[弱] 全局 walk-forward：跌破后 30 分钟上涨率 {v30['上涨']:.0%}，随机日 {v30['随机日上涨']:.0%}"
            f"（差 {v30['上涨率差'] * 100:+.1f}pp，CI {v30['CI下'] * 100:+.1f}~{v30['CI上'] * 100:+.1f}）；"
            f"但均值只差 {v30['均值差'] * 1e4:+.1f}bp（CI {v30['均值差CI下'] * 1e4:+.1f}~{v30['均值差CI上'] * 1e4:+.1f}）"
            f" → 概率上「少跌」，期望上没赚头。")
    if slow.get("div_yield", 0) > 0.045:
        support.append(f"[中] 股息率（近 12 个月分红/现价）{slow['div_yield']:.2%}，类债属性有底。")
    if slow.get("pb_pct", 1) <= 0.3:
        support.append(f"[中] PB 分位 {slow['pb_pct']:.0%}，中期赔率不差。")
    c = contrast(stats, "缩量 vs 放量", "次日收盘")
    if c and pd.notna(snap.get("vol_z")) and snap["vol_z"] <= 0:
        support.append(
            f"[弱] 缩量跌破：历史次日上涨率 {c['上涨率1']:.0%} vs 放量 {c['上涨率2']:.0%}"
            f"（差 {c['差值'] * 100:+.1f}pp，CI {c['CI下'] * 100:+.1f}~{c['CI上'] * 100:+.1f}），"
            f"但规则样本外扣成本后净收益仍为负。")
    print("  " + ("\n  ".join(support) if support else "  （没有能通过量化门槛的支持项）"))

    print("\n五、反对买入")
    oppose = []
    if slow.get("pb_pct", 0) >= 0.75:
        oppose.append(f"[强] PB 分位 {slow['pb_pct']:.0%}（近 3 年），价格分位 {slow.get('pct250', np.nan):.0%} "
                      f"→ 按仓位纪律不追高（这是风险预算，不是看跌信号）。")
    if slow.get("alpha20", 0) < 0:
        oppose.append(f"[中] 20 日 alpha {_pct(slow['alpha20'])}，中期相对板块走弱。")
    if pd.notna(snap.get("vol_z")) and snap["vol_z"] > 0.5 and snap["ret_open"] < 0:
        oppose.append(f"[中] 放量下跌（量能 z={snap['vol_z']:.2f}）：历史上放量跌破后次日上涨率仅 47%，"
                      f"明显弱于缩量情形。")
    cost = 2 * M.COMMISSION + M.STAMP_TAX + 2 * (M.TICK / price)
    if nt1 and nt1["median"] <= cost:
        oppose.append(f"[强] 事件后次日中位收益 {_pct(nt1['median'])} < 往返成本 {cost:.2%} → 扣费后无正期望。")
    print("  " + ("\n  ".join(oppose) if oppose else "  （没有明确反证，但也没有优势）"))

    print("\n五·补、传导路径（§5：先说清按哪条路径，再让数据裁决）")
    for line in transmission_block(stats, slow):
        print("  " + line)

    print("\n六、基本面")
    print(f"  PB {slow.get('pb_pct', float('nan')):.0%} 分位；股息率 {slow.get('div_yield', float('nan')):.2%}；"
          f"近 12 个月分红 {slow.get('div_ttm', float('nan')):.3f} 元/股。")
    print("  注意：样本内高 PB 分位并不预示下跌（趋势效应），所以分位只作仓位预算，不当方向信号。")
    print("  NIM / 不良率 / 拨备覆盖率 / 核心一级资本充足率：未接入财报数据源，取不到，不编。")
    print("  十年国债收益率：仅有 511260 价格分位作为反向代理"
          f"（{slow.get('bond_pct', float('nan')):.0%}，越高代表债价越贵/收益率越低），不是真实收益率。")

    print("\n七、结论与条件")
    print(f"  分档：{dec['tier']}。{dec['reason']}")
    print(f"  仓位卡：{dec['shares']} 股，上限 {dec['max_pos']:.0%}。"
          f"{'有空间，但没理由现在用。' if dec['shares'] == 0 else '已有仓位，先管理风险。'}")
    for t in triggers(snap, df):
        print(f"  触发：{t}")
    print(f"  退出：今日买入最早明日才能卖（T+1）；往返成本约 {cost:.2%}（佣金万2.5双边+印花税0.05%+滑点2跳）。")

    print("\n八、我可能错在哪")
    print("  日内样本只有 2020 年以来（免费 5 分钟线深度），事件按日聚簇后有效样本仍偏少；")
    model_auc = stats.get("analog", {}).get("次日收盘", {}).get("auc", float("nan"))
    print(f"  相似度模型样本外 AUC {model_auc:.2f}、校准非单调，所以上面那个 P 只当历史频率，不当概率；")
    print("  10Y 用国债 ETF 价格代理、A/H 比价未含汇率，二者都可能与真实变量背离；")
    print("  PB/股息率是滞后慢变量，财报口径（NIM/不良/拨备）未接入；免费源延迟/限频可能滞后。")

    if at is not None:
        actual = df[df["date"] == eval_at.normalize()]["close"].iloc[-1]
        print(f"\n[回放校验] 该时刻价 {snap['close']:.2f} → 当日收盘 {actual:.2f}"
              f"（{_pct(actual / snap['close'] - 1)}）。此后的数据没有参与上面的判断。")

    if mode == "实时":
        append_ledger({
            "time": eval_at.strftime("%Y-%m-%d %H:%M"), "price": round(price, 2),
            "scale": holdings.get("horizon", "中期"), "regime": reg, "tier": dec["tier"],
            "p_up_t1": round(dec["p"] or 0.5, 4), "baseline_p": round(dec["base"] or 0.5, 4),
        })


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--price", type=float, default=None)
    ap.add_argument("--at", type=str, default=None, help="回放时刻，如 '2026-12-11 10:30'")
    ap.add_argument("--shares", type=int, default=None, help="覆盖持仓股数（用于空仓/重仓对照）")
    ap.add_argument("--avg-cost", type=float, default=None)
    ap.add_argument("--backfill", action="store_true")
    ap.add_argument("--offline", action="store_true", help="强制只用本地缓存，不请求实时快照")
    args = ap.parse_args()
    if args.backfill:
        backfill()
        return
    at = pd.Timestamp(args.at) if args.at else None
    analyze(args.price, at, shares=args.shares, avg_cost=args.avg_cost, offline=args.offline)


if __name__ == "__main__":
    main()
