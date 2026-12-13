"""Walk-forward 验证：把候选方法论放回真实历史里检验。

原则：
  - 每个决策点只用当时可见的数据；训练集与测试集之间留 purge。
  - 所有结论必须报样本量、按交易日聚簇的置信区间、以及同口径随机对照组。
  - 结果照实输出，跑不出优势就写「无优势」。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import methodology as M

REPORT = Path(__file__).resolve().parent / "report"
REPORT.mkdir(exist_ok=True)

HORIZONS = {"fwd_30": "30分钟", "fwd_60": "60分钟", "fwd_close": "当日收盘", "fwd_t1_adj": "次日收盘(T+1)"}

_EXDIV: set | None = None


def events(df: pd.DataFrame, thr: float) -> pd.DataFrame:
    """统一入口：剔除除权日及次日，避免分红跳空被当成异常下跌。"""
    global _EXDIV
    if _EXDIV is None:
        _EXDIV = M.exdiv_days()
    return M.detect_events(df, thr, exclude_days=_EXDIV)


def pct(x: float, digits: int = 1) -> str:
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x * 100:.{digits}f}%"


def pp(x: float) -> str:
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x * 100:+.2f}pp"


def matched_baseline(df: pd.DataFrame, events: pd.DataFrame, outcome: str) -> pd.Series:
    """随机日对照组：剔除事件当天，同一时段(bar_idx)非事件 bar 的上涨率。"""
    non_event = df[~df["date"].isin(set(events["date"]))]
    rate = non_event.groupby("bar_idx")[outcome].apply(lambda s: (s > 0).mean())
    return events["bar_idx"].map(rate)


def matched_mean(df: pd.DataFrame, events: pd.DataFrame, outcome: str) -> pd.Series:
    non_event = df[~df["date"].isin(set(events["date"]))]
    mean = non_event.groupby("bar_idx")[outcome].mean()
    return events["bar_idx"].map(mean)


def diff_ci(diff: np.ndarray, dates: np.ndarray) -> tuple[float, float, float]:
    diff = np.asarray(diff, dtype=float)
    ok = ~np.isnan(diff)
    return M.cluster_bootstrap(diff[ok], np.asarray(dates)[ok])


def outcome_mix(sub: pd.DataFrame, outcome: str) -> dict:
    s = sub[outcome].dropna()
    return {"n": int(len(s)), "up": float((s > 0).mean()), "flat": float((s == 0).mean()),
            "down": float((s < 0).mean()), "notdown": float((s >= 0).mean()),
            "median": float(s.median()), "mean": float(s.mean())}


# ---------------------------------------------------------------- 实验一：事件后分布 vs 随机日
def experiment_events(df: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    rows, detail = [], []
    for thr in (0.005, 0.008, 0.010, 0.015):
        ev = events(df, thr)
        for outcome, label in HORIZONS.items():
            sub = ev[ev[outcome].notna()]
            if len(sub) < 30:
                continue
            base = matched_baseline(df, sub, outcome)
            bmean = matched_mean(df, sub, outcome)
            mix = outcome_mix(sub, outcome)
            diff = (sub[outcome] > 0).astype(float).to_numpy() - base.to_numpy()
            mean, lo, hi = diff_ci(diff, sub["date"].to_numpy())
            e = sub[outcome].to_numpy()
            b = bmean.to_numpy()
            ok = ~np.isnan(e) & ~np.isnan(b)
            mdiff, mlo, mhi = diff_ci(e[ok] - b[ok], sub["date"].to_numpy()[ok])
            rows.append({
                "事件": f"盘中跌破 -{thr * 100:.1f}%", "视界": label, "n": mix["n"],
                "交易日": int(sub["date"].nunique()),
                "上涨": mix["up"], "平盘": mix["flat"], "下跌": mix["down"],
                "随机日上涨": float(np.nanmean(base)), "上涨率差": mean,
                "CI下": lo, "CI上": hi, "中位收益": mix["median"], "均值收益": mix["mean"],
                "随机日均值": float(np.nanmean(bmean)),
                "均值差": mdiff, "均值差CI下": mlo, "均值差CI上": mhi,
            })
        detail.append({"thr": thr, "n": int(len(ev)), "days": int(ev["date"].nunique()),
                       "by_year": ev.groupby(ev["date"].dt.year).size().to_dict()})
    return pd.DataFrame(rows), detail


# ---------------------------------------------------------------- 实验二：事件内部条件切片
def _slice(ev: pd.DataFrame, mask: pd.Series, outcome: str, label: str) -> dict:
    sub = ev[mask & ev[outcome].notna()]
    if len(sub) < 20:
        return {"切片": label, "n": len(sub)}
    mix = outcome_mix(sub, outcome)
    _, lo, hi = M.cluster_bootstrap((sub[outcome] >= 0).astype(float).to_numpy(),
                                    sub["date"].to_numpy())
    return {"切片": label, "n": mix["n"], "上涨率": mix["up"], "平盘率": mix["flat"],
            "不跌率": mix["notdown"], "CI下": lo, "CI上": hi,
            "中位收益": mix["median"], "均值收益": mix["mean"]}


def experiment_slices(df: pd.DataFrame) -> pd.DataFrame:
    ev = events(df, 0.008)
    deep = events(df, 0.015)
    rows = []
    for outcome, label in (("fwd_30", "30分钟"), ("fwd_t1_adj", "次日收盘")):
        rows.append(_slice(ev, pd.Series(True, index=ev.index), outcome, f"{label}·全部事件(跌破0.8%)"))
        q1, q2 = ev["vol_z"].quantile([1 / 3, 2 / 3]).to_numpy()
        rows.append(_slice(ev, ev["vol_z"] <= q1, outcome, f"{label}·缩量(最低1/3)"))
        rows.append(_slice(ev, ev["vol_z"] >= q2, outcome, f"{label}·放量(最高1/3)"))
        a1, a2 = ev["alpha"].quantile([1 / 3, 2 / 3]).to_numpy()
        rows.append(_slice(ev, ev["alpha"] <= a1, outcome, f"{label}·弱于板块(alpha最低1/3)"))
        rows.append(_slice(ev, ev["alpha"] >= a2, outcome, f"{label}·强于板块(alpha最高1/3)"))
        rows.append(_slice(ev, ev["cross_down_level"], outcome, f"{label}·跌破0.10整数关口"))
        rows.append(_slice(ev, ~ev["cross_down_level"], outcome, f"{label}·非整数关口下跌"))
        rows.append(_slice(ev, ev["bar_idx"] <= 24, outcome, f"{label}·上午(≤11:30)"))
        rows.append(_slice(ev, ev["bar_idx"] > 24, outcome, f"{label}·下午(≥13:05)"))
        rows.append(_slice(ev, ev["gap"] > 0, outcome, f"{label}·高开"))
        rows.append(_slice(ev, ev["gap"] <= 0, outcome, f"{label}·低开/平开"))
        rows.append(_slice(deep, pd.Series(True, index=deep.index), outcome, f"{label}·跌破1.5%(另一事件口径)"))
        rows.append(_slice(deep, deep["vol_z"] <= deep["vol_z"].quantile(1 / 3), outcome,
                           f"{label}·跌破1.5%且缩量"))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 实验三：关键对比的差值置信区间
def experiment_contrasts(df: pd.DataFrame) -> pd.DataFrame:
    ev = events(df, 0.008)
    q1, q2 = ev["vol_z"].quantile([1 / 3, 2 / 3]).to_numpy()
    a1, a2 = ev["alpha"].quantile([1 / 3, 2 / 3]).to_numpy()
    groups = {
        "缩量 vs 放量": (ev[ev["vol_z"] <= q1], ev[ev["vol_z"] >= q2]),
        "整数关口破位 vs 普通下跌": (ev[ev["cross_down_level"]], ev[~ev["cross_down_level"]]),
        "弱于板块 vs 强于板块": (ev[ev["alpha"] <= a1], ev[ev["alpha"] >= a2]),
    }
    rng = np.random.default_rng(11)
    rows = []
    for outcome, label in (("fwd_30", "30分钟"), ("fwd_t1_adj", "次日收盘")):
        for name, (g1, g2) in groups.items():
            d1, d2 = g1.dropna(subset=[outcome]), g2.dropna(subset=[outcome])
            if len(d1) < 30 or len(d2) < 30:
                continue
            s1, s2 = d1[outcome].to_numpy(), d2[outcome].to_numpy()
            d_up = float((s1 > 0).mean() - (s2 > 0).mean())
            d_mean = float(s1.mean() - s2.mean())
            boots = []
            for _ in range(1000):
                i1 = rng.integers(0, len(s1), len(s1))
                i2 = rng.integers(0, len(s2), len(s2))
                boots.append(float((s1[i1] > 0).mean() - (s2[i2] > 0).mean()))
            boots = np.array(boots)
            rows.append({"视界": label, "对比": name, "n1": len(s1), "n2": len(s2),
                         "上涨率1": float((s1 > 0).mean()), "上涨率2": float((s2 > 0).mean()),
                         "差值": d_up, "CI下": float(np.percentile(boots, 2.5)),
                         "CI上": float(np.percentile(boots, 97.5)),
                         "均值1": float(s1.mean()), "均值2": float(s2.mean()), "均值差": d_mean})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 实验四：相似日检索前推
def experiment_analog(df: pd.DataFrame) -> tuple[dict, dict]:
    ev = events(df, 0.008)
    out, frames = {}, {}
    for outcome, label in (("fwd_30", "30分钟"), ("fwd_t1_adj", "次日收盘"),
                           ("excess_t1", "次日超额(相对四大行)")):
        wf = M.walk_forward_analog(df, ev, outcome=outcome, purge_days=5, k=60)
        wf = wf.dropna(subset=["up"])
        if wf.empty:
            continue
        y = wf["up"].to_numpy()
        p = wf["p_up"].to_numpy()
        b = wf["baseline_p"].to_numpy()
        out[label] = {
            "n": int(len(wf)), "accuracy": float(((p >= 0.5) == y).mean()),
            "brier": M.brier(y, p), "baseline_brier": M.brier(y, b),
            "auc": M.auc_score(y, p), "mean_p": float(p.mean()), "actual_up": float(y.mean()),
        }
        wf["bin"] = pd.cut(wf["p_up"], [0, 0.4, 0.45, 0.5, 0.55, 0.6, 1.0])
        calib = wf.groupby("bin", observed=True).agg(n=("up", "size"), pred=("p_up", "mean"),
                                                    actual=("up", "mean")).reset_index()
        out[label]["calibration"] = [
            {"bin": f"{r['bin'].left:.2f}~{r['bin'].right:.2f}", "n": int(r["n"]),
             "pred": round(float(r["pred"]), 4), "actual": round(float(r["actual"]), 4)}
            for _, r in calib.iterrows()
        ]
        frames[label] = wf
    return frames, out


# ---------------------------------------------------------------- 实验四：规则策略（训练集定分位，样本外执行）
def experiment_rules(df: pd.DataFrame) -> pd.DataFrame:
    ev = events(df, 0.008)
    rows = []
    rules = {
        "弱于板块+缩量": lambda q: (q["alpha"] <= q["a_cut"]) & (q["vol_z"] <= q["v_cut"]),
        "仅弱于板块(alpha最低1/3)": lambda q: q["alpha"] <= q["a_cut"],
        "仅缩量(量能最低1/3)": lambda q: q["vol_z"] <= q["v_cut"],
    }
    for name, rule in rules.items():
        picks = []
        for _, e in ev.sort_values("datetime").iterrows():
            train = ev[ev["date"] <= e["date"] - np.timedelta64(5, "D")].dropna(subset=["alpha", "vol_z"])
            if len(train) < 100:
                continue
            q = {"a_cut": train["alpha"].quantile(1 / 3), "v_cut": train["vol_z"].quantile(1 / 3)}
            if not bool(rule(pd.Series({"alpha": e["alpha"], "vol_z": e["vol_z"], **q}))):
                continue
            picks.append({"date": e["date"], "price": e["close"], "gross": e["fwd_t1_adj"],
                          "excess": e["excess_t1"], "exdiv": e["factor_next"] != e["factor"]})
        if len(picks) < 30:
            rows.append({"规则": name, "n": len(picks)})
            continue
        p = pd.DataFrame(picks).dropna(subset=["gross"])
        p["net"] = [M.net_return(g, pr) for g, pr in zip(p["gross"], p["price"])]
        mean, lo, hi = M.cluster_bootstrap(p["net"].to_numpy(), p["date"].to_numpy())
        ex_mean, ex_lo, ex_hi = M.cluster_bootstrap(p["excess"].to_numpy(), p["date"].to_numpy())
        rows.append({"规则": name, "n": len(p), "毛收益": p["gross"].mean(), "净收益": p["net"].mean(),
                     "净收益CI下": lo, "净收益CI上": hi, "净胜率": float((p["net"] > 0).mean()),
                     "超额均值": ex_mean, "超额CI下": ex_lo, "超额CI上": ex_hi,
                     "超额胜率": float((p["excess"] > 0).mean())})
    base = ev.dropna(subset=["fwd_t1_adj"])
    base_net = [M.net_return(g, pr) for g, pr in zip(base["fwd_t1_adj"], base["close"])]
    rows.append({"规则": "基准：全部事件都买", "n": len(base), "毛收益": base["fwd_t1_adj"].mean(),
                 "净收益": float(np.mean(base_net)), "净收益CI下": np.nan, "净收益CI上": np.nan,
                 "净胜率": float(np.mean(np.array(base_net) > 0)),
                 "超额均值": base["excess_t1"].mean(), "超额CI下": np.nan, "超额CI上": np.nan,
                 "超额胜率": float((base["excess_t1"] > 0).mean())})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 实验五：分年稳定性
def experiment_by_year(df: pd.DataFrame) -> pd.DataFrame:
    ev = events(df, 0.008)
    rows = []
    for year, g in ev.groupby(ev["date"].dt.year):
        net = [M.net_return(r, p) for r, p in zip(g["fwd_t1_adj"], g["close"]) if pd.notna(r)]
        rows.append({"年份": int(year), "n": int(len(g)),
                     "30分钟上涨率": float((g["fwd_30"] > 0).mean()),
                     "60分钟上涨率": float((g["fwd_60"] > 0).mean()),
                     "次日均值(毛)": float(g["fwd_t1_adj"].mean()),
                     "次日均值(净)": float(np.mean(net)) if net else np.nan,
                     "次日上涨率": float((g["fwd_t1_adj"] > 0).mean())})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 实验六：成本与 T+1
def experiment_cost(df: pd.DataFrame, wf: pd.DataFrame) -> pd.DataFrame:
    ev = events(df, 0.008)
    ev = ev.assign(net_t1=[M.net_return(r, p) if pd.notna(r) else np.nan
                           for r, p in zip(ev["fwd_t1_adj"], ev["close"])],
                   net_open=[M.net_return(o / p - 1, p) if pd.notna(o) else np.nan
                             for o, p in zip(ev["next_open"], ev["close"])])
    m0, l0, h0 = M.cluster_bootstrap(ev["net_t1"].dropna().to_numpy(),
                                     ev.loc[ev["net_t1"].notna(), "date"].to_numpy())
    rows = [{
        "口径": "全部跌破 -0.8% 事件", "n": int(ev["fwd_t1_adj"].notna().sum()),
        "毛收益": ev["fwd_t1_adj"].mean(), "净收益": m0,
        "净收益CI下": l0, "净收益CI上": h0,
        "净胜率": float((ev["net_t1"] > 0).mean()),
        "次日开盘卖净收益": ev["net_open"].mean(),
    }]
    if not wf.empty:
        sel = wf[(wf["p_up"] - wf["baseline_p"]) >= 0.05]
        if len(sel):
            sn = np.array([M.net_return(r, p) for r, p in zip(sel["actual"], sel["close"])])
            m1, l1, h1 = M.cluster_bootstrap(sn, sel["date"].to_numpy())
            rows.append({
                "口径": "相似日模型筛过(p-基准≥5pp)", "n": int(len(sel)),
                "毛收益": sel["actual"].mean(), "净收益": m1,
                "净收益CI下": l1, "净收益CI上": h1,
                "净胜率": float((sn > 0).mean()),
                "次日开盘卖净收益": np.nan,
            })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 实验五：日线相似日（中期）
DAILY_FEATURES = ["ret20", "ret60", "vol_z_d", "gap", "alpha20", "pb_pct", "pct250"]


def experiment_daily() -> tuple[pd.DataFrame, dict]:
    ctx = M.daily_context().sort_values("date").reset_index(drop=True)
    ctx["fwd1"] = ctx["close_adj"].shift(-1) / ctx["close_adj"] - 1
    ctx["fwd5"] = ctx["close_adj"].shift(-5) / ctx["close_adj"] - 1
    ctx["fwd20"] = ctx["close_adj"].shift(-20) / ctx["close_adj"] - 1
    ctx = ctx.dropna(subset=DAILY_FEATURES).reset_index(drop=True)
    rows, data = [], {}
    for outcome, label in (("fwd5", "5日"), ("fwd20", "20日")):
        preds = []
        for i in range(len(ctx)):
            day = ctx.at[i, "date"]
            train = ctx[ctx["date"] <= day - np.timedelta64(10, "D")]
            if len(train) < 250:
                continue
            res = M.analog_predict(train, ctx.iloc[i], outcome=outcome, k=60,
                                   min_train=250, features=DAILY_FEATURES)
            if res is None or pd.isna(ctx.at[i, outcome]):
                continue
            base = train[outcome].dropna()
            preds.append({"date": day, "p_up": res.p_up, "baseline_p": float((base > 0).mean()),
                          "up": float(ctx.at[i, outcome] > 0), "ret": ctx.at[i, outcome],
                          "pb_pct": ctx.at[i, "pb_pct"], "pct250": ctx.at[i, "pct250"]})
        if not preds:
            continue
        d = pd.DataFrame(preds)
        y, p, b = d["up"].to_numpy(), d["p_up"].to_numpy(), d["baseline_p"].to_numpy()
        data[label] = {"n": int(len(d)), "accuracy": float(((p >= 0.5) == y).mean()),
                       "brier": M.brier(y, p), "baseline_brier": M.brier(y, b),
                       "auc": M.auc_score(y, p), "actual_up": float(y.mean())}
        for cond, name in ((d["pb_pct"] >= 0.8, "PB分位≥80%"), (d["pb_pct"] <= 0.2, "PB分位≤20%"),
                           (d["pct250"] >= 0.9, "价格分位≥90%")):
            sub = d[cond]
            if len(sub) < 20:
                continue
            mean, lo, hi = M.cluster_bootstrap(sub["ret"].to_numpy(),
                                               sub["date"].astype("int64").to_numpy())
            rows.append({"切片": f"{label}·{name}", "n": len(sub), "均值收益": mean,
                         "CI下": lo, "CI上": hi, "上涨率": float((sub["ret"] > 0).mean())})
        rows.append({"切片": f"{label}·全样本", "n": len(d), "均值收益": float(d["ret"].mean()),
                     "CI下": np.nan, "CI上": np.nan, "上涨率": float(d["up"].mean())})
    return pd.DataFrame(rows), data


# ---------------------------------------------------------------- 实验七：传导路径（§5）
def _corr(x, y) -> float:
    x, y = np.asarray(x, float), np.asarray(y, float)
    m = np.isfinite(x) & np.isfinite(y)
    if m.sum() < 30:
        return np.nan
    return float(np.corrcoef(x[m], y[m])[0, 1])


def _corr_ci(x, y, n_boot: int = 1500, seed: int = 5) -> tuple[float, float]:
    x, y = np.asarray(x, float), np.asarray(y, float)
    m = np.isfinite(x) & np.isfinite(y)
    x, y = x[m], y[m]
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n_boot):
        i = rng.integers(0, len(x), len(x))
        vals.append(np.corrcoef(x[i], y[i])[0, 1])
    return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


def experiment_transmission() -> tuple[pd.DataFrame, dict]:
    p = M.daily_panel()
    rows = []

    def add(name: str, signal: str, fwd: str, step: int, note: str) -> dict:
        d = p.dropna(subset=[signal, fwd]).iloc[::step]
        if len(d) < 30:
            return {}
        r = _corr(d[signal], d[fwd])
        lo, hi = _corr_ci(d[signal], d[fwd])
        q1, q2 = d[signal].quantile([1 / 3, 2 / 3])
        weak = d[d[signal] <= q1][fwd].mean()
        strong = d[d[signal] >= q2][fwd].mean()
        rows.append({"检验": name, "n": len(d), "相关系数": r, "CI下": lo, "CI上": hi,
                     "弱信号组均值": weak, "强信号组均值": strong, "说明": note})
        return {"r": r, "lo": lo, "hi": hi, "n": len(d), "weak": weak, "strong": strong}

    bond5 = add("国债ETF近5日涨跌 → 未来5日超额", "bond5", "ex_fwd5", 5,
                "国债涨=收益率下行；正相关支持路径B（宽松/资产质量），负相关支持路径A（红利估值被压）")
    bond20 = add("国债ETF近5日涨跌 → 未来20日超额", "bond5", "ex_fwd20", 20,
                 "同上，20 日尺度")
    tech20 = add("创业板相对银行20日强度 → 未来20日超额", "tech20", "ex_fwd20", 20,
                 "负相关=跷跷板抽水；接近0=两个资金池相对独立")
    ah = add("A相对H当日强弱 → 次日超额", "ah_div", "ex_fwd1", 1,
             "负相关=本地情绪超跌后次日修复；正相关=趋势延续")

    # 同日相关（描述性）
    same = {}
    for sig, label in (("tech20", "科技20日相对强度 vs 当日超额"),
                       ("bond5", "国债5日涨跌 vs 当日超额")):
        d = p.dropna(subset=[sig, "ex1"])
        same[label] = {"r": _corr(d[sig], d["ex1"]), "n": len(d)}

    verdict = {}
    if bond20:
        verdict["10Y_path"] = ("B" if bond20["lo"] > 0 else ("A" if bond20["hi"] < 0 else "无稳定方向"))
    if tech20:
        verdict["tech"] = ("跷跷板抽水" if tech20["hi"] < 0 else
                           ("同向" if tech20["lo"] > 0 else "两个池子相对独立/无稳定关系"))
    if ah:
        verdict["ah"] = ("本地情绪、次日修复" if ah["hi"] < 0 else
                         ("趋势延续" if ah["lo"] > 0 else "无稳定关系"))
    verdict["same_day"] = same
    return pd.DataFrame(rows), verdict


# ---------------------------------------------------------------- 实验八：盘中状态机（§10.3）
def experiment_state_machine(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    day_close = df.groupby("date")["close"].last()
    base = df[df["bar_idx"] == 12][["date", "ret_open", "gap", "vol_z", "alpha", "close"]].copy()
    base["rest"] = base["date"].map(day_close) / base["close"] - 1
    base["t1"] = base["date"].map(day_close.shift(-1)) / base["close"] - 1
    base["state"] = np.select(
        [base["ret_open"] > 0.005, base["ret_open"] < -0.005,
         (base["gap"] < -0.005) & (base["ret_open"] < 0.003)],
        ["趋势上行", "趋势下行", "低开"], default="震荡")
    rows = [{"状态": "全部(10:30)", "n": len(base), "上涨": float((base["rest"] > 0).mean()),
             "平盘": float((base["rest"] == 0).mean()), "下跌": float((base["rest"] < 0).mean()),
             "均值": float(base["rest"].mean()), "中位": float(base["rest"].median()),
             "次日均值": float(base["t1"].mean()), "次日上涨": float((base["t1"] > 0).mean())}]
    for state, g in base.groupby("state"):
        if len(g) < 30:
            continue
        rows.append({"状态": state, "n": len(g), "上涨": float((g["rest"] > 0).mean()),
                     "平盘": float((g["rest"] == 0).mean()), "下跌": float((g["rest"] < 0).mean()),
                     "均值": float(g["rest"].mean()), "中位": float(g["rest"].median()),
                     "次日均值": float(g["t1"].mean()), "次日上涨": float((g["t1"] > 0).mean())})
    state_df = pd.DataFrame(rows)

    time_rows = []
    for bar, label in ((6, "10:00"), (24, "11:30"), (36, "13:30"), (42, "14:30")):
        s = df[df["bar_idx"] == bar]
        rest = s["date"].map(day_close) / s["close"] - 1
        time_rows.append({"时点": label, "n": len(s), "上涨": float((rest > 0).mean()),
                          "平盘": float((rest == 0).mean()), "下跌": float((rest < 0).mean()),
                          "均值": float(rest.mean()), "中位": float(rest.median())})
    return state_df, pd.DataFrame(time_rows)


# ---------------------------------------------------------------- 汇总
def main() -> None:
    df = M.build_features()
    print(f"bars={len(df)}, days={df['date'].nunique()}, {df['date'].min().date()} → {df['date'].max().date()}")

    events, detail = experiment_events(df)
    print("\n[事件后分布 vs 随机日]")
    print(events.to_string(index=False))

    slices = experiment_slices(df)
    print("\n[条件切片]")
    print(slices.to_string(index=False))

    contrasts = experiment_contrasts(df)
    print("\n[关键对比]")
    print(contrasts.to_string(index=False))

    frames, analog = experiment_analog(df)
    print("\n[相似日前推]")
    print(json.dumps(analog, ensure_ascii=False, indent=2))

    wf = frames.get("次日收盘", pd.DataFrame())
    cost = experiment_cost(df, wf)
    print("\n[成本与 T+1]")
    print(cost.to_string(index=False))

    rules = experiment_rules(df)
    print("\n[规则策略（训练集定分位，样本外执行）]")
    print(rules.to_string(index=False))

    by_year = experiment_by_year(df)
    print("\n[分年稳定性]")
    print(by_year.to_string(index=False))

    daily, daily_stats = experiment_daily()
    print("\n[日线相似日]")
    print(json.dumps(daily_stats, ensure_ascii=False, indent=2))
    print(daily.to_string(index=False))

    trans, trans_verdict = experiment_transmission()
    print("\n[传导路径]")
    print(trans.to_string(index=False))
    print("判定:", json.dumps(trans_verdict, ensure_ascii=False, default=str))

    state_df, time_df = experiment_state_machine(df)
    print("\n[盘中状态机 @10:30]")
    print(state_df.to_string(index=False))
    print("\n[各时段剩余收益分布]")
    print(time_df.to_string(index=False))

    stats = {
        "generated_at": pd.Timestamp.now().isoformat(timespec="seconds"),
        "coverage": {"days": int(df["date"].nunique()),
                     "from": str(df["date"].min().date()), "to": str(df["date"].max().date()),
                     "bars": int(len(df))},
        "event_counts": detail,
        "event_table": events.to_dict("records"),
        "slice_table": slices.to_dict("records"),
        "contrasts": contrasts.to_dict("records"),
        "analog": analog,
        "cost": cost.to_dict("records"),
        "rules": rules.to_dict("records"),
        "by_year": by_year.to_dict("records"),
        "daily_analog": daily_stats,
        "daily_slices": daily.to_dict("records"),
        "transmission": trans.to_dict("records"),
        "transmission_verdict": trans_verdict,
        "state_machine": state_df.to_dict("records"),
        "time_buckets": time_df.to_dict("records"),
        "exdiv_days_excluded": int(len(M.exdiv_days())),
    }
    (REPORT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2, default=str),
                                       encoding="utf-8")
    events.to_csv(REPORT / "events.csv", index=False, encoding="utf-8-sig")
    slices.to_csv(REPORT / "slices.csv", index=False, encoding="utf-8-sig")
    if wf is not None and len(wf):
        wf.to_csv(REPORT / "analog_oos.csv", index=False, encoding="utf-8-sig")
    trans.to_csv(REPORT / "transmission.csv", index=False, encoding="utf-8-sig")
    state_df.to_csv(REPORT / "state_machine.csv", index=False, encoding="utf-8-sig")
    time_df.to_csv(REPORT / "time_buckets.csv", index=False, encoding="utf-8-sig")
    print(f"\n写入 {REPORT}")


if __name__ == "__main__":
    main()
