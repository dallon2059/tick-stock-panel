# 601398 盘中决策 Agent

把「盘中现在 8.8 要不要买」拆成可验证的流程：**点位还原 → 剥离 beta → 局面定位 →
条件化历史比对（含随机日对照组）→ 分档结论（带条件、价位、T+1 约束）**。

这套东西的第一原则是**不自欺**：任何方法先在真实历史上做 walk-forward，跑不出优势就淘汰，
不把「MACD 金叉」这类指标复述包装成深度分析。

**验证结论见 [`report/methodology-validation.md`](report/methodology-validation.md)**：
7 年 5 分钟线、860 个破位事件（已剔除除权日及次日）、样本外 AUC、随机日对照组、扣费与 T+1、
三条传导路径检验、盘中状态机，全部在列。

**落地方案见 [`report/final-strategy.md`](report/final-strategy.md)**：基于上述结论的最终策略
（三层框架、盘中清单、禁止清单、月报复审）。

## 快速开始

```bash
# 1) 拉数据（约 7 年 5 分钟线 + 20 年日线，落盘到 ../data/research/icbc/）
python datahub.py

# 2) 跑验证，产出 report/stats.json 与表格
python validate.py

# 3) 盘中提问
python agent.py --price 8.93
python agent.py --price 8.80 --at "2026-12-11 10:30"      # 回放某一时刻，严格不看之后的数据
python agent.py --price 8.93 --shares 100000               # 覆盖持仓，验证空仓/重仓结论不同
python agent.py --price 8.93 --offline                     # 强制只用缓存，模拟行情源挂掉

# 4) 回填 ledger 并看命中率/超额命中率/Brier（按月、按局面）
python agent.py --backfill
```

## 验收对照

| 提示词要求 | 落点 | 证据 |
|---|---|---|
| 九节输出、30 秒内 | `agent.py` | 实测约 3 秒（含 7 年特征构建） |
| 空仓/重仓结论不同 | `agent.py decide()` | `--shares 100000`：由「观察，不主动买」变为「持有，不加」 |
| 相似日检索：相似度、对照、预测力回测 | `methodology.analog_predict` / `validate.experiment_analog` | AUC 0.50，Brier 劣于基准 → 淘汰 |
| 扣成本 / 后复权 / 剔除除权日 | `net_return` / `fwd_t1_adj` / `exdiv_days` | 净收益 -0.23%；48 个除权相关交易日已剔除 |
| ledger 自动回填 + 月度报表 | `agent.backfill()` | 按月/按局面输出命中率、超额命中率、Brier |
| 四种降级 | `datahub.market_status` / `live_quote` / `--offline` | 非交易日、午休、已收盘、行情源不可用均已验证 |
| 传导路径显式声明 | `agent.transmission_block` / `validate.experiment_transmission` | 三组相关 CI 全部跨 0 → 按中性处理 |

依赖：`pandas`、`numpy`、`pyarrow`、`PyYAML`，抓历史分钟线还需 `baostock`。
缺 `baostock` 时仍可读本地缓存降级运行。

## 数据源实测

| 数据 | 来源 | 范围 | 备注 |
|---|---|---|---|
| 601398 / 四大行 5 分钟 | baostock | 2020-01 → 今 | 不复权；免费、免 token |
| 601398 日线（不复权/后复权） | baostock | 2006-10 → 今 | 含 PB/PE/换手；后复权用于跨日收益 |
| 银行 ETF 512800 | baostock | 2017-08 → 今 | 板块基准（替代中证银行指数） |
| 创业板指 399006 / 沪深300 | baostock | 2015-01 → 今 | 科技跷跷板检验 |
| 十年国债 ETF 511260 | baostock | 2017-08 → 今 | 仅作国债收益率反向代理 |
| 上证指数 000001 | baostock | 2015-01 → 今 | |
| 工行 H 股 1398.HK | 腾讯 | 2024-05 → 今 | 前复权；缺汇率，只看 H/A 比价分位 |
| 中证银行指数 399986 | — | **取不到** | baostock 无此指数，东财接口限流；明确标注缺失 |

数据质量检查在 `datahub.py`：重复时间戳、0 价/负价、high<low、单根跳变>10%、负成交量，
丢弃项写入 `manifest.json` 的 `issues`。

## 目录

```
icbc-agent/
├── config/holdings.yaml     # 持仓与约束卡
├── config/universe.yaml     # 标的与对照组
├── datahub.py               # 抓取 + 缓存 + 完整性校验 + 交易状态
├── methodology.py           # 点位还原特征、事件、相似度检索、成本、bootstrap
├── validate.py              # walk-forward 验证（本仓库的核心证据）
├── agent.py                 # 九节输出 + ledger
├── ledger/                  # 决策台账（YYYY-MM.csv）
└── report/                  # stats.json / 验证报告
```

## 制度约束落在哪

| 约束 | 实现位置 |
|---|---|
| T+1：今日买入当日不可卖 | `agent.py` 只用「买在事件价、次日收盘卖」评估；结论里显式写明今天买入无法退出 |
| 交易成本 | `methodology.net_return()`：佣金万 2.5 双边 + 印花税 0.05% + 滑点各 1 跳 |
| 后复权算跨日收益、不复权展示价位 | `fwd_t1_adj` 用复权因子修正；报告与条件价位用原始价 |
| 除权日 | `methodology.exdiv_days()` 识别并剔除除权日及次日（共 48 天）；跨日收益用复权因子修正 |
| 无未来函数 | 特征只用 ≤ t 的 bar；慢变量统一 shift(1)；训练集与测试集留 5 日 purge |
| 样本独立性 | 每个交易日最多 1 个事件；置信区间按交易日聚簇 bootstrap |

## 已知失效场景

1. **日内超跌反弹只体现在上涨概率上**（+8.2pp），期望收益不增（+1.5bp，CI 含 0），不能用于买卖决策；
   破位日到收盘的剩余收益比随机时段低 6.0bp，不能指望反弹修复。
2. **三条传导路径都没有稳定方向**：10Y 代理、科技跷跷板、AH 分化的相关 CI 全部跨 0；输出按中性处理。
3. 相似度模型在次日尺度 AUC 约 0.50、校准非单调；市场从「红利/银行占优」切换到其它风格时会失效。
4. 5 分钟线深度只有 2020 年以来；2024–2026 的银行单边上涨会让「缩量下跌后反弹」的胜率偏高。
5. 缺少真实 10Y 国债收益率、NIM/不良/拨备/资本充足率数据；中期结论只靠 PB/股息率/价格分位，覆盖不全。
6. 免费源延迟与限频：盘中快照失败会回退到「最近一根 5 分钟线」，输出里标注时点，不假装实时。

## 降级顺序

实时快照失败 → 用最后一根 5 分钟 bar；分钟线缺失 → 用日线做 beta/alpha 与分位；
港股/ETF 缺失 → 只用四大行等权篮子；全部缺失 → 明确写「取不到」，只给制度约束与价位。
