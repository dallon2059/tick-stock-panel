# 项目目录结构

> 更新日期：2026-12-13 ｜ 以当前工作区实际目录为准。
> 本文是"地图"，只描述**目录在哪、放什么**；规范与约束以
> [CONTRIBUTING.md](../CONTRIBUTING.md) §2（项目架构 / 模块边界）为准，两者冲突时以 CONTRIBUTING 为准。

---

## 1. 顶层一览

| 目录 / 文件 | 作用 |
|---|---|
| `backend/` | FastAPI 后端：API、业务服务、数据存储、策略、回测、指标、插件 |
| `frontend/` | React + TypeScript 前端：页面、组件、共享库、扩展页 |
| `mcp-server/` | 独立 MCP 服务（`tsp_mcp_server`），供 AI 客户端调用开放能力 |
| `scripts/` | 仓库级脚本（版本同步、清单生成、升级检查） |
| `packaging/` | 桌面端打包（PyInstaller spec、Inno Setup、图标） |
| `docs/` | 设计、配置、扩展开发、回测证据等专题文档（28 篇，含本文） |
| `data/` | **运行时数据**（K 线、财务、回测结果等），已被 `.gitignore` 忽略 |
| `assets/` `brand/` | 架构图、品牌素材 |
| `examples/` | 数据源插件与 Open API 调用示例 |
| `screenshots/` `.screenshots/` `gui-test-screenshots/` | 截图与 GUI 测试截图 |
| `icbc-agent/` | 独立研究模块（工行盘中决策与验证），不参与应用运行时 |
| `.github/workflows/` | CI、DCO、Docker、Release 四条流水线 |
| `docker-compose.yml` `Dockerfile` `dev.ps1` `dev.sh` | 部署与本地开发入口 |
| `CONTRIBUTING.md` `README.md` `AGENTS.md` `操作说明书.md` | 规范、介绍、AI 入口、用户手册 |

---

## 2. 目录树

```text
tick-stock-panel/
├── backend/
│   ├── app/
│   │   ├── main.py                 # FastAPI 应用入口
│   │   ├── config.py               # 配置
│   │   ├── definitions.py          # 常量/枚举
│   │   ├── desktop.py              # 桌面客户端入口
│   │   ├── market_time.py          # 交易日/时段判定
│   │   ├── price_limits.py         # 涨跌停/价格限制
│   │   ├── share_capital.py        # 历史股本
│   │   ├── parquet.py              # Parquet 读写
│   │   ├── enriched_generation.py  # enriched 指标生成
│   │   ├── frontend_static.py      # 前端静态资源托管
│   │   ├── secrets_store.py        # 密钥存储
│   │   ├── logfile.py / watchdog.py / startup_diagnostics.py
│   │   ├── api/                    # HTTP / SSE 薄层（按领域拆文件）
│   │   ├── services/               # 同步、实时、通知、AI 等业务编排
│   │   ├── tickflow/               # 存储、仓库、能力路由、限流
│   │   ├── data_providers/         # 数据源接口、标准化、分钟流
│   │   ├── indicators/             # 指标计算与 enriched 流水线
│   │   ├── strategy/               # 策略注册/执行/监控/AI 策略
│   │   ├── backtest/               # 回测、优化、步进、守护、证据
│   │   ├── factors/                # 因子 DSL、注册、物化缓存
│   │   ├── jobs/                   # 定时任务（日线流水线）
│   │   ├── plugins/                # 内置数据源插件：fuyao / tdxquant
│   │   ├── extensions/             # 扩展包契约、加载、注册
│   │   └── custom/                 # 二次开发扩展包（可整体删除）
│   ├── tests/                      # 后端测试（402 个 test_*.py）
│   └── scripts/                    # 压测、探针、演示脚本
├── frontend/
│   ├── src/
│   │   ├── main.tsx / router.tsx / index.css
│   │   ├── pages/                  # 页面级编排
│   │   ├── components/             # 可复用组件（图表、弹窗、卡片等）
│   │   ├── lib/                    # API 契约、查询键、共享 hooks
│   │   ├── extensions/             # 页面扩展运行时（插槽、边界、注册）
│   │   ├── data/                   # 静态数据（如 OSS 许可清单）
│   │   └── custom/                 # 单文件页面扩展（按命名空间分目录）
│   ├── index.html / vite.config.ts / tailwind.config.ts / package.json
│   └── pnpm-lock.yaml
├── mcp-server/
│   ├── src/tsp_mcp_server/server.py
│   ├── pyproject.toml / uv.lock
│   ├── smoke_test.py
│   └── README.md
├── scripts/
│   ├── generate_manifest.py
│   ├── sync_versions.py
│   └── upgrade_check.py
├── packaging/
│   ├── tsp.spec / tsp.iss / TSP.exe.config
│   └── icon.ico / icon.icns / 图标生成脚本
├── docs/                           # 28 篇专题文档（见 §7）
├── data/                           # 运行时数据（gitignore，见 §6）
├── examples/
│   ├── data-source-plugin/         # 自定义数据源示例（plugin.yaml + provider）
│   └── open-api/                   # Open API 与事件流示例
├── assets/  brand/                 # 架构图与品牌素材
├── icbc-agent/                     # 独立研究模块（见 §8）
├── .github/workflows/              # ci.yml / dco.yml / docker.yml / release.yml
├── docker-compose.yml  Dockerfile
├── dev.ps1  dev.sh
├── CONTRIBUTING.md  README.md  AGENTS.md  操作说明书.md
└── VERSION  LICENSE  tiers.yaml  .env.example
```

---

## 3. 后端分层

### 3.1 核心域目录

| 目录 | 职责 | 放什么 / 不放什么 |
|---|---|---|
| `app/api/` | HTTP、SSE、参数校验、响应映射 | 薄层；不放重计算、全量扫描、数据源专属业务 |
| `app/services/` | 业务编排：同步、实时行情、通知、AI | 组合领域能力；不复制仓库或 provider 实现 |
| `app/tickflow/` | 数据存储、仓库、能力检测、限流 | 对外暴露既有抽象；不让上层依赖存储细节 |
| `app/data_providers/` | 数据源接口、标准化模型、自定义数据源 | 先定义数据集契约，再由 provider 实现 |
| `app/indicators/` | 指标计算与 enriched 流水线 | 向量化；明确原始价/复权价与输出单位 |
| `app/strategy/` | 策略注册、执行、监控、AI 策略 | 内置与自定义共享执行契约，不各立口径 |
| `app/backtest/` | 回测、优化、步进、守护、证据 | 严格隔离信号生成与成交模拟，防未来函数 |
| `app/factors/` | 因子 DSL、注册表、物化缓存 | 因子口径统一，缓存可重建 |
| `app/jobs/` | 定时任务（日线流水线等） | 只做调度与编排，不塞领域逻辑 |
| `app/extensions/` | 扩展包契约、加载、注册 | 扩展失败不影响核心 |
| `app/plugins/` | 内置数据源插件（`fuyao`、`tdxquant`），含 `plugin.yaml` | 插件失败不得破坏未启用插件的主流程 |

### 3.2 二次开发扩展（`app/custom/`）

启动时自动发现、注册独立路由；**删除目录即整体停用**。当前包含：

| 包 | 作用 |
|---|---|
| `assistant/` | AI 对话助手后端 |
| `minute_kline/` | 分钟 K 线聚合与分页接口 |
| `mysql_export/` | 分钟数据幂等导出到外部 MySQL |
| `paper_execution/` | 模拟盘执行 |
| `trade_log/` | 交易决策台成交记录接口 |
| `source_packages/` | 数据源扩展包安装/管理 |

> `trading_console/` 目录当前只剩编译缓存（`__pycache__`），源码不在本工作区，因此不计入模块清单。

新增后端扩展：在 `app/custom/<包>/` 下放置独立路由与逻辑，并在 `app/custom/README.md` 的约定内注册；
不要改核心目录来"顺手支持"。

---

## 4. 前端分层

| 目录 | 职责 |
|---|---|
| `src/pages/` | 页面级编排（路由目标） |
| `src/components/` | 可复用交互组件（图表、弹窗、表单等） |
| `src/lib/` | API 契约（`api.ts`）、查询键（`queryKeys.ts`）、共享 hooks、适配器 |
| `src/extensions/` | 页面扩展运行时：插槽、边界、注册、加载 |
| `src/custom/` | 单文件页面扩展（`<ns>/extension.tsx`），删除目录即卸载 |
| `src/data/` | 前端静态数据（如 OSS 许可清单） |

当前 `src/custom/` 的命名空间：`abnormal`、`assistant`、`concept-analysis`、`financials`、
`industry-analysis`、`limit-ladder`、`lots`、`monitor`、`paper`、`review`、`signals`、
`source-packages`、`stock-analysis`、`trading-console`，以及模板 `_template/`。

约定：后端契约变化必须同步 `src/lib/api.ts` 与调用方；查询键集中维护在 `src/lib/queryKeys.ts`。

---

## 5. 数据流

```text
数据源 / 数据插件
  → services 同步、校验、标准化
  → DataStore / KlineRepository / Parquet
  → indicators pipeline 生成 enriched
  → 策略 / 监控 / 回测 / 分析服务
  → FastAPI API / SSE
  → frontend api.ts + TanStack Query
  → 页面与共享组件
```

改任何一层前，先沿链路检查上下游；禁止绕过标准化、仓库、业务服务直接读数据源或本地文件。
（规范原文见 [CONTRIBUTING.md §2.2](../CONTRIBUTING.md#L482-L495)。）

---

## 6. 数据目录（`data/`，运行时，gitignore）

| 目录 | 内容 |
|---|---|
| `kline_daily/` `kline_minute/` | 日线 / 分钟线分区（Parquet，按 `date=` 分区） |
| `kline_daily_enriched/` `kline_index_enriched/` 等 | 指标 enriched 结果 |
| `kline_etf_*` `kline_index_daily/` `kline_ext/` | ETF、指数、扩展行情 |
| `adj_factor/` `adj_factor_etf/` | 复权因子 |
| `instruments*/` | 标的列表（股票、ETF、指数、扩展） |
| `financials/` | 财务数据 |
| `ext_data/` `ext_pages/` | 扩展数据表与页面数据 |
| `pools/` `strategies/` `screener_results/` | 股票池、策略、选股结果 |
| `backtest_results/` `.backtest_matrix_cache/` | 回测结果与矩阵缓存 |
| `ai_cache/` `research/` `job_store/` `logs/` | AI 缓存、研究运行、任务状态、日志 |
| `user_data/` `mysql_export/` `depth5/` | 用户数据、导出配置、五档数据 |
| `integrity_backups/` `.staging/` `.daily_repair_staging/` | 完整性备份与暂存 |

`data/**` 全部不入库；新增数据目录前先确认是否属于运行时产物。

---

## 7. 文档地图（`docs/`，28 篇）

| 主题 | 文档 |
|---|---|
| 项目结构 | `project-structure.md`（本文） |
| 使用与配置 | `configuration.md`、`deployment.md`、`deploy-password.md` |
| 数据源与扩展 | `custom-data-source.md`、`external-data-source-packages.md`、`extension-packages.md`、`plugin-development.md`、`ext-architecture-plan.md` |
| 开放平台与页面 | `open-platform-plan.md`、`page-sdk.md`、`secondary-development.md` |
| 策略与因子 | `strategy.md`、`strategy-iteration.md`、`factor-platform-plan.md`、`factor-system-design.md`、`auto-strategy-lab-plan.md`、`robust-optimizer-plan.md`、`mining.md` |
| 回测与模拟 | `backtest-evidence.md`、`paper-trading-plan.md` |
| 性能与市场状态 | `backend-data-performance-plan.md`、`market-phase.md`、`tickflow-pro-*.md` |
| 页面专项 | `features.md`、`stock-detail-lightweight-charts-plan.md`、`stock-trading-console-requirements.md` |

---

## 8. `icbc-agent/`（独立研究模块）

不参与应用运行时，可整体删除；数据缓存在 `data/research/icbc/`（已 gitignore）。

```text
icbc-agent/
├── datahub.py          # 抓取 + 缓存 + 完整性校验 + 交易状态
├── methodology.py      # 点位还原、事件、相似度、成本、bootstrap
├── validate.py         # walk-forward 验证
├── agent.py            # 九节决策输出 + 回放 + ledger 回填
├── config/             # holdings.yaml / universe.yaml
├── ledger/             # 决策台账
└── report/             # 验证报告、最终策略、stats.json 与明细 CSV
```

---

## 9. 新功能该放哪

| 需求 | 放置位置 | 备注 |
|---|---|---|
| 新数据源 | `app/data_providers/` + 插件包（可参考 `examples/data-source-plugin/`） | 先定数据集契约，再实现 provider |
| 新指标 | `app/indicators/` | 保持向量化，明确单位与复权口径 |
| 新策略 | `app/strategy/`（内置）或策略目录（自定义） | 复用 `StrategyEngine.run`，不要另写一套执行 |
| 回测/优化逻辑 | `app/backtest/` | 信号与成交分离，禁用未来数据 |
| 新 API | `app/api/` + `app/services/` | API 薄层，业务在 service |
| 定时任务 | `app/jobs/` | 只编排，不塞业务 |
| 后端可插拔功能 | `app/custom/<包>/` | 删除目录即停用 |
| 前端页面 | `src/pages/` 或 `src/custom/<ns>/extension.tsx` | 页面扩展优先，零核心改动 |
| 跨页共享查询 | `src/lib/` | 查询键集中维护 |
| 通用组件 | `src/components/` | 保持 props 契约稳定 |
| MCP 工具 | `mcp-server/src/tsp_mcp_server/` | 与开放 API 契约对齐 |
| 研究/验证脚本 | 独立目录（如 `icbc-agent/`）或 `backend/scripts/` | 研究代码不要混入运行时 |

---

## 10. 生成物与勿提交

- `data/**`、`backend/data/**`（运行时数据）
- `node_modules/`、`frontend/dist/`、`frontend/.vite/`
- `__pycache__/`、`.venv/`、`*.pyc`、`.pytest_cache/`
- `packaging/Output/`、桌面端构建产物（`*.app`、`*.dmg`、`*.zip`）
- `*.xlsx`、`.env*`（除 `.env.example`）、日志与临时调试文件

完整清单见 [`.gitignore`](../.gitignore)。

---

## 11. 维护约定

1. 目录职责变化时，先改 [CONTRIBUTING.md §2.3](../CONTRIBUTING.md#L497-L514)，再同步本文；
2. 新增顶层目录或核心子目录时，在本文 §1 / §2 补一行，并说明"是否进 Git"；
3. 本文不复制接口契约、字段口径等细节，避免与 CONTRIBUTING 和数据契约章节重复；
4. 若发现本文与真实目录不一致，以目录为准并提 PR 修正本文。
