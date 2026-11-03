# 第 3 步准备：R5 读账户 与 网关策略子账户 的差距（2026-10-21，只读调研，未改 R5）

读了 ETF 仓库 `src/r5/signal/bigqmt_account.py`（`BigQmtAccountReader`、`project_bigqmt_snapshot`）。

## R5 现在怎么读账户

通过网关**账户级**接口 `/assets`、`/positions`、`/orders`、`/trades`，并要求：
- 账户身份来自券商返回（`positions[].account_id` / `assets.account_id`），必须等于预期账号；
- **账户里不能有池外持仓**：只要出现不在 `r5.universe.pool.POOL` 里的持仓就抛 `ACCOUNT_NOT_DEDICATED`（"别借用 Policy 的资产"）；
- 任何未终结的账户级订单都抛 `ACCOUNT_ACTIVE_ORDERS`（会被 Policy 的在途单挡住）；
- 现金 + 持仓市值 = 总资产（容差 0.02），持仓行要有 `market_value`、`open_price`（成本）、`can_use_volume`。

所以现在 R5 只能在"专用账户"里工作；与 Policy 共用同一个 QMT 账号时，Policy 的股票持仓和在途订单会让 R5 全部拒绝。

## 网关策略子账户能给什么

`GET /api/v1/strategy-accounts/{id}`：`accounting_cash`、`available_cash`、`reserved_*`、`market_value`、`economic_equity`、`blocked`、`trading_enabled`、`positions[{security, quantity, sellable, blocked}]`；
`/orders`、`/trades`、`/events`、`/intents`：只含该策略自己的记录（令牌隔离，已测）。

## 差距与建议的最小改法（在 ETF 仓库独立 worktree 里做，需要你批准）

| R5 需要 | 现状 | 建议 |
|---|---|---|
| 现金 | 账户级 `/assets.cash`（含 Policy 的钱） | 改用策略视图 `accounting_cash`（要扣预留时用 `available_cash`） |
| 持仓数量、可卖 | 账户级 `/positions` | 用策略视图 `positions`（本策略名下），并与账户级持仓**逐只核对相等** |
| 持仓市值 `market_value`、成本 `open_price` | 账户级行有；策略视图**没有逐只市值和成本** | 对本策略名下的证券，从账户级 `/positions` 取这两个字段（只取池内证券，忽略池外的 Policy 持仓，不再抛 `ACCOUNT_NOT_DEDICATED`；约定：一只证券只属于一个策略，不会冲突） |
| 在途订单 | 账户级 `/orders`（会挡） | 改读策略视图 `/orders` 的未终结订单 |
| 当日成交 | 账户级 `/trades` | 改读策略 `/trades` |
| 对账等式 | cash + market = total | 改为 策略 `accounting_cash + Σ 本策略持仓市值 = economic_equity`（容差 0.02） |
| 身份 | 来自券商返回的账号 | 保留（从账户级持仓/资产里取）；再加策略视图 `broker_account_verified=True` |

## 需要你决定

1. R5 用 `etf_probe` 这个策略身份，还是新建（如 `etf_r5`，需 `add_strategy` 分配资金、`.env` 加令牌）。
2. 分给 R5 的资金（现在 etf_probe 约 49.9 万，sim_rot 约 4.97 万）。
3. R5 的 31 只股票 ETF（`pool_*.txt`）登记给它的策略（`register_security`，每只只属一个策略）。
4. 是否恢复 R5 执行（现在 `operator_hold`）；先只读观察、再模拟盘小额下单，顺序由你定。
5. ETF 仓库的 OpenDate 修复分支 `fix/qmt-opendate-zero-20261019` 是否合并。

## 第 3 步的测试顺序（建议）

a. 离线：新读取器对网关返回的真实形状做单元测试（含 Policy 持仓共存、在途单、预留、对账不平的失败路径）。
b. 只读联调：R5 读取器接 8001 的策略接口，与 Policy 同时在线，输出 `AccountView` 与网关视图逐项对比。
c. 模拟盘小额：R5 在 etf_probe/新策略身份下走一轮"生成计划→下单→对账→次日卖出"，同时 Policy 运行，检查互不占用资金/证券、预留、事件流隔离。

## 2026-10-21 晚：用户决定与 A 段进展

**用户决定**：身份新建 `etf_r5`（ETF 类）；分配 100 万元；R5 的 31 只股票 ETF 登记给它；先做 A 段（只读联调，不发单），A 段全部通过后再做 B 段（下单）；数据集评审结论不再另做交叉评审。OpenDate 修复已合并。

**已完成**
- `.env` 加 `etf_r5` 令牌（备份 `data/step3_20261021/env.backup`，不进 git，令牌未打印）；`add_strategy("etf_r5","ETF",1000000元)`；8001 重启加载，写开关仍关；策略视图：现金 100 万、未冻结、Policy 预留 1380 元原样。脚本 `data/step3_20261021/create_etf_r5.py`，账本备份 `shared_account_before_etf_r5.sqlite3`。
- 31 只中 **25 只已登记给 etf_r5**。**6 只仍在测试策略名下**（`register_security` 按设计拒绝）：sim_rot 的 159915（持 100）、510050（200）、588000（100）、512880（0）；etf_probe 的 510300（200）、510500（0）。B 段前要处理：测试持仓卖到 0，再加一个最小的账本函数把零持仓、无在途单的证券改归 etf_r5（审计记录）。A 段只读不受影响。
- ETF 仓库分支 `feat/r5-gate-strategy-reader-20261021`（原 worktree `/home/wjc/.devspace/worktrees/etf-r5-gate-reader-20261021`，本地提交 d45a6641；**2026-11-03 已随执行器合并进 ETF 主仓分支，worktree 已删**）：新驱动 `GATE_STRATEGY_EOD_V1` / `GateStrategyAccountReader`，按上表实现；`BIG_QMT_EOD_V1` 行为不变（公司行为检查和成交查询抽成可覆盖的方法）。离线测试 18 项新增，signal 相关 229 项全部通过。
- 只读实测（8001，Policy 14 只股票同在账户里）：etf_r5（空）、sim_rot（3 只池内 ETF）、etf_probe（510300）三个视图都读通，现金、数量、可卖、市值与网关一致。

**新发现（影响 B 段）**
- **R5 仓库没有任何报单代码**：`live_execution.py` 只做成交核对和买入数量预览，`r5 signal plan` 只产出 `rebalance_plan.json`。之前说的"恢复 R5 执行"不准确：`operator_hold` 属于 qmt_gate 的 `scripts/shared_etf_service.py`（etf_probe 的两只 ETF 测试服务），不是 R5。B 段需要新写一个执行器：读计划 → 先卖后买 → 走 `/strategy-accounts/etf_r5/orders` → 成交回写 R5 持有期记录。
- R5 的持有期恢复（`live_holding_history.advance_actual_holdings`）按 `strategy_name`/`order_remark` 认成交，执行器下单时的备注要按它的约定写。
- R5 买入预览手续费用 0.000085（股票费率），网关对 ETF 按 0.00005 结算；预览偏保守，不影响账本，B 段时统一。

**A 段剩余**（依赖明早 8002 浸泡结果）：8002 更新数据集到最新交易日 → K4.5 参照连续回放（`artifacts/` 已清空，需重跑）→ `tools/setup_recipe_signal.py` 配置，账户档案改 `GATE_STRATEGY_EOD_V1` + `strategy_id=etf_r5` + 令牌文件（0600）→ Policy 在线时跑 `r5 signal observe --recipe-acceptance`，输出与网关视图逐项比对。

## 2026-10-21 晚：第 3 步前的遗留清理（用户要求：原因已知的清掉，原因未知的保留继续查）

- 现状核对（只读）：柜台持仓与共享账本逐只相等；唯一在途意图是 Policy 4482（002236）。
- **已清理**：Policy 本地标的 588000.SH（早年网格遗留，手动 2 万股配置，与 R5 池/sim_rot 冲突）用监控接口 `DELETE /api/symbols/588000.SH` 删除；该接口会同时清掉它在 Policy 本地的历史，删前整库备份 `D:\src\policy\data\pre-remove-588000-20261021.sqlite3`（含 2 条历史成交）。
- **原因已知、待用户放行报单后清理**：10-20 成交丢失只涉及测试策略（sim_grid/sim_rot/etf_probe 共 21 条意图，10-21 已用 `void_lost_orders` 对齐）。测试策略残留持仓 sim_grid 002215/300226/601288、sim_rot 159915/510050/588000、etf_probe 510300，需卖出（T+1，10-22 起可卖）后把 6 只池内 ETF 改归 etf_r5。
- **原因未知、保留继续查**：600660.SH（柜台 200 股、账本 UNASSIGNED，Policy 历史记 500，差异来历未查清）；Policy 4482（002236 BUY100，无权威终态，ACTIVE，预留 1380 元）。

## 2026-10-22 夜：A 段的两道真实模式闸门与处理

**1. 数据质量闸门（`RESEARCH_ASSUMPTIONS_ONLY`）**。R5 的 `recipe_live._require_validated_live_data` 原来拒绝所有研究级数据集，而构建器只能产出研究级（规则全是 `RESEARCH_ASSUMED_FILL`，另有两处 2020 年训练缺口保留 UNKNOWN），所以实盘信号永远出不来。"假设成交"在信号链里只有一处作用：`eligibility.py` 判断可买/可卖时跳过涨跌停检查；因子和目标仓位不用它。**用户决定（2026-10-22）选方案①**：研究级数据集在 K4.5 接受记录明确含 `ASSUMED_HISTORICAL_FILLS` 时放行；规则只有部分为假设、已验证标签带假设规则、接受记录没有该标签，都仍拒绝；该标签随每次评估保存；当天 EOD 证明仍要求每个标的状态已知。ETF 分支 `feat/r5-gate-strategy-reader-20261021` 提交 `72dfd486`，相关 248 项测试通过。

**2. 当天数据准备**。实盘信号要求当天收盘后（17:00 后）当天抓取的当天数据并生成 `LIVE_EOD` 证明，且观察必须在同一自然日——用前一天的数据做不了。所以 10-22 夜只能做到数据集构建，`observe` 最早 10-23 收盘后。我之前"用 21 号数据就是今天的信号"的说法是错的，已更正。

**3. 日常抓取太慢**。数据工作流每次强制 `--full-history`（Tushare 日线和复权因子从上市日起），31 只约 3 小时。调研结论：已存历史在 09-24→10-22 的 5 张表 31/31 逐位不变（含 515180 的 10-16 除息）；QMT 全量本来就快（约 3 分钟），慢的只有 Tushare。已实现 `--incremental-from`（ETF 分支 `feat/tushare-incremental-20261022`，提交 `f90d8415`，未推送）：重抓最近 90 天加新数据，并抽一段轮换的更早 366 天窗口，已存行必须与重抓逐位相等，否则该 ETF 退回全量；工作流 `update --incremental-from` 同样可用。验证：09-24 基线 + 增量到 10-21，与全量 10-21 对比，31 只 × 5 张表 + 4 个日历文件全部逐位相同（含数据类型与行顺序）；增量约 1 小时 20 分（每只约 2 分钟，代理每次请求约 20 秒），7 项故障注入测试覆盖重叠区改动、旧日修订、基线缺失/不完整/更新于请求等退回路径。
**未覆盖**：抽查窗口只能发现被抽到的旧日修订，所以建议每周做一次全量对账（用户未表态）；没有实现更快的并行/缓存。

## 2026-10-26 夜：A 段真实模式 observe 通过

- **数据**：17:01 开始增量抓取（基于 `r5_phaseA_20261021_v4`），31 只全部 `INCREMENTAL_VERIFIED`。第一份快照的数据集检查被 `CALENDAR_RECONCILIATION: SZ` 拦下：模拟端 QMT 的深市历史交易日缺 10-26（沪市和 Tushare 都有；实盘端 8003 因为刚下载过 10 年数据，是完整的）。经 8002 `data/download` 补下载 399001.SZ 日线后深市日历恢复，18:28 重抓 `r5_live_20261026b`（19:51 完成），沪深日历一致。
- **数据集**：`719fe96e39851b72a9ebe834df790065fee01fd516cbafe97037f2e579646133`（隔离目录 `data/step3_20261026/iso/out_data`），交叉核对 CLEAN，覆盖到 2026-10-26。公告索引重抓约 1 小时（东方财富每页约 30 秒）；评审 29 项、90 条记录：唯一经济事项仍是 515180 的 10-16 现金分红，其余全部为非经济事项，逐条写明理由。新增三类：直销业务迁移、暂停部分电子交易的服务提示、定期报告。脚本 `data/step3_20261026/make_decision.py`，遇到未分类的标题会停止。
- **当天证明**：`r5_live_daily.py finish` → `mode=LIVE_EOD`、`ready_for_signal=true`、`next_session=2026-10-27`。
- **observe**（21:41，Policy 在线，8001）：`status=PASS`，`reason=MONITOR_ONLY`，`plan=null`。今天是每日风险检查事件（EOD），不是常规调仓日；账户为空，没有需要处理的风险，所以只监控、不出计划。R5 读到的 etf_r5 账户与网关视图一致：权益 1,000,000、现金 1,000,000、无持仓、预留 0、无锁、券商账户已核验。risk_snapshot 里有 31 只的 `known_capacity_amounts`。
- **下一个常规调仓日**：2026-10-29（锚点 2018-01-05，每 5 个交易日一次，上一次是 10-22）。也就是 10-29 晚上出第一份真实调仓计划，10-30 开盘执行。
- **途中发现（待处理）**：
  1. 抓取程序读取 QMT 日历前，应先触发沪深指数日线下载，否则模拟端日历可能缺当天（ETF 仓库，需批准）。
  2. 每日晚间作业实际约 3 小时：Tushare 增量约 85 分钟，公告索引约 1 小时，其余约 10 分钟。B 段要求每个交易日都跑，需要提速，比如公告索引也做增量。
  3. 新配置目录必须带上 `etf_r5.token`：账户档案里的令牌路径是相对于配置文件所在目录的；漏了会返回 `REQUIRED_FILE_UNAVAILABLE`。
- **结论：A 段完成，可以开始 B 段**。执行器设计草案见 `docs/step3/r5_phase_b_executor_design.md`，等待用户决定。
