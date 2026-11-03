# ETF R5 每日执行器设计（第 3 步 B 段）— 定稿

> **状态：已实现（2026-10-28 编码，10-30 首次模拟盘买入，11-03 并入 ETF 主分支 `src/r5/live_exec/`）；模拟盘测试中，尚未稳定（卖出腿未真实跑过）。下文是 2026-10-28 的定稿设计。**
> 范围：只在**模拟盘**（8001 的 `etf_r5` 子账户；下单流程测试用闲置测试策略 `etf_probe`）。实盘 8003 不在本次范围，要等模拟盘跑稳后另行批准。
> 人工审阅版：同目录 `r5_phase_b_executor_overview.md`（讲人话、参数一览）。本文给实现者和交叉评审用，二者内容一致。
> 标记：【已定】用户拍板（附日期）；【拟议】实现细节，按默认做；【未验证】只读代码推断或只在模拟柜台验证过。
> 前提：A 段真实模式 `signal observe` 已通过（2026-10-26 21:41，PASS/MONITOR_ONLY）。

---

## 0. 一页结论

- **做什么**：ETF 仓库新增 `r5 execute`。每个交易日开盘后跑一次：读前一晚发布的计划 → 体检 → 09:30:05 读开盘价 → **调用 R5 自己的 `build_batch`**（与回测同一套代码）换算股数 → 先卖后买，通过 8001 `/strategy-accounts/etf_r5/*` 下单 → 每笔盯到确定结果 → 写报告、发摘要邮件。当晚 EOD 作业用实际成交推进持有期。
- **不做什么**：集合竞价、盘中择时、拆单、执行器自己的现金账、重发结果不确定的单、实盘、自动重启服务、次日补买。
- **改动范围**：ETF 仓库新增约 900 行生产代码 + 约 1000 行测试；R5 现有代码只改 1 处（`live_holding_history.advance_actual_holdings` 加 `binding` 参数，§4.9）；qmt_gate 不改。
- **价格**：买单限价 开盘价 +30bps，必要卖单限价 开盘价 −100bps；限价是保护线，成交在盘口价（§4.6，有 4308 个 ETF-日的分钟线实测）。

---

## 1. 已核实的事实

| # | 事实 | 出处 |
|---|---|---|
| F1 | R5 没有任何下单代码；`live_execution.py` 只做成交核对和买入预览 | ETF `src/r5/signal/` |
| F2 | 计划是 `EconomicTargetPlan`：**金额目标**（`target_notional`、`mode`、`allow_buy`），`execution_resolution=AT_EXECUTION_RAW_OPEN`，`buy_release_policy=ALL_REQUIRED_SELLS_COMPLETED`，`valid_until`=执行日当天 | `contracts.py:962` |
| F3 | `build_batch(plan, account, quotes, costs, risk_snapshot=, risk_policy=)` 按开盘价算股数、整手、容量、必要卖单、卖后预算分配；代理价 = 开盘价±bps、按 tick 取整、不越涨跌停 | `execution/planner.py:330`、`costs.py:149` |
| F4 | `build_batch` 要求：账户估值来源 `CURRENT_OPEN` 且价格=当日 `raw_open`、执行日日期；否则 `FUTURE_CLOSE_VALUATION`/`OPEN_VALUATION` 阻断 | `quantity.py:_quote_context`、`planner.py:_valuation_errors` |
| F5 | 账户必须 `open_orders_known` 且无在途单；观察时刻在 `cutoff` 之后、`valid_until` 之前 | `quantity.py:validate_context` |
| F6 | 数据集交易规则有效期 = 数据最后交易日 +1 个日历日；`ExecutionQuote` 要求 `valid_from ≤ 执行日 < valid_to` → **执行日一定过期** | `data/preparation.py:261`、`contracts.py:534` |
| F7 | 规则 `RESEARCH_ASSUMED_FILL` 时，`is_open_tradable` 跳过涨跌停判断（仍要求有真实 Bar、未停牌），但仍要求涨跌停价已知 | `trade_rules.py:57,77` |
| F8 | `CostPolicy` 强制佣金 0.000085、最低 5 元；成本预留检查在 K4.5 下不触发（`L2_BUDGET` 强制 `target_cost_reserve=NONE`），且方向是"成本高于假设才报错" | `costs.py:45`、`config.py:828`、`planner.py:414` |
| F9 | K4.5 强制组合风控叠加层 OFF → `full=False` → 每晚风险检查恒为 `MONITOR_ONLY`，**当前配置下不会出现"只减仓"计划**；卖出只发生在常规调仓日 | `portfolio/targets.py:302,395`；10-26 observe 结果一致 |
| F10 | 持有期推进要求成交行 `strategy_name=="R5_K45"` 且 `order_remark==execution_tag(plan)`（一份计划一个备注），时间只认整数秒/14 位/13 位文本 | `live_holding_history.py:14,18,70` |
| F11 | 网关：同日每笔委托备注必须唯一（`order_remark already used today`）；成交行是白名单字段，**没有 `strategy_name`**，`traded_time` 为浮点秒（**已用账本存的真实成交记录核实**，2026-10-28） | `shared_account.py:611,942`；账本 `fills.event_json` |
| F12 | 持有期断档 `HOLDING_HISTORY_GAP` 属"来源失败"，降级为"持仓来历未确认"、隔离对这些持仓的 alpha 判断，不阻断风险分支；空仓时无影响 | `holding_history.py:56-69` |
| F13 | 有成交时，前一晚必须有已发布的不可变计划，否则 `TRADE_PLAN_UNPUBLISHED`（所以**不能在 `etf_r5` 上用人工测试计划下单**） | `bigqmt_account.py:153-158` |
| F14 | 每晚 `evaluation.json` 的 `outcome` 含 `plan` 与 `risk_snapshot`（含 `known_capacity_amounts`） | 10-26 真实观察文件 |
| F15 | 网关下单合同：`request_id` 幂等（同号同内容重放返回原意图，柜台只有一张）；限价=发送价；价格须在涨跌停内；只认 9:30–11:30、13:00–15:00；同证券同时只一笔未结意图；卖出要柜台可卖量证据；股数逐只精确对账，不一致自锁；**无现金差容忍度**（现金只作买力上限）；实际费用超保守预留才自锁 | `shared_execution.py:_submit_once`、`shared_account.py:broker_observation` |
| F16 | 网关接口：`GET /strategy-accounts/{id}`、`/orders`、`/intents`、`/trades`；`POST /strategy-accounts/{id}/orders`（202）、`/orders/{intent_id}/refresh`、`/orders/{intent_id}/cancel`；`GET /health`（含 `connected`、`write_ready`）；头 `x-strategy-token` | `routers/api.py:207-325`、`main.py:99` |
| F17 | 终态判断：refresh 返回 `state=="DONE"` 且 `reconciled==true`（成交 0 或费用按规则最终确认）；`BROKER_POSITION_PENDING`、`BROKER_ORDER_STILL_WORKING` 继续轮询；cancel 只发撤单命令，释放资源要再 refresh | `shared_execution.py:500-612` |
| F18 | 模拟柜台：越界限价（现价 3 倍/3 折）成交在盘口价；整单一次成交，造不出部分成交；撤单偶尔 3–10 秒才确认，撤单超时会让网关停写 | `verification-log.md:1728,2288,2318`；项目记忆 |
| F19 | 资金：`etf_r5` 现金 **500,000.00**（2026-10-28 10:41 已从 100 万划 50 万给 `etf_probe`，审计记录 `step3:resize-etf_r5-500k:20261028`，备份 `data/step3_20261028/shared_account_before_etf_r5_resize.sqlite3`）；全池 31 只均归 `etf_r5`（159915 已于 10-27 卖出并划归） | 账本只读核对 |
| F20 | 10-27 晚 EOD 作业未跑（观察目录只有 10-26）；空仓所以无实质影响（F12）；同一自然日规则使其无法补跑 | 观察目录 |

---

## 2. 设计原则

1. **经济规则只有一份**：股数、先卖后买、容量、预算分配全部调用 `build_batch`，执行器不另写算法。
2. **网关是唯一事实来源**：执行器不记现金账，不用 R5 的 `ExecutionJournal`。
3. **不确定就停**：UNKNOWN、撤单不确定、账本自锁 → 停止当天剩余动作、发邮件，绝不换 `request_id` 重发。
4. **先落盘后发送**：每笔请求先原子写入状态文件，再发 HTTP；响应丢失只用同一请求重放。
5. **有界重试**：只有上一笔确认终态、成交量已知后，才对剩余数量发新单；次数有上限。
6. **先演练后发单**：`--mode dry-run` 只算不发；上线顺序 dry-run → 模拟盘 `etf_probe` 小额 → 模拟盘 `etf_r5` 真计划。

---

## 3. 每日时序

**T 日 17:00 后**（EOD 作业，A 段已跑通，**每个交易日都必须跑**，F12）：增量抓取 → 建数据集 → LIVE_EOD 证明 → `r5 signal observe/plan` → 观察目录写 `evaluation.json`（含 `rebalance_plan.json`）。

**X 日（执行日）**

| 时间 | 动作 |
|---|---|
| 09:15–09:29 | 体检（§4.1），失败即不交易并邮件 |
| 09:30:05 | 读当日开盘价（取不到最多等 60 秒），组装报价与盘中账户视图，第一次调 `build_batch` |
| 卖出阶段 | 必要卖单一批发出，各自轮询；每笔 60 秒；剩余数量只重试一次 |
| 买入阶段 | 全部必要卖单 `DONE+reconciled` 且成交量=需求量后，重读账户，第二次调 `build_batch` 得买单，一批发出；每笔 5 分钟 |
| 10:30 | 截止：在挂的撤单，不再发新单 |
| 收盘后 | 执行报告 + 摘要邮件 |
| 当晚 | EOD 作业用实际成交推进持有期 |

没有计划的日子：体检 + "无事可做"记录 + 摘要邮件，几秒结束。
当前 K4.5 不会出"只减仓"计划（F9）；执行器仍支持（只走卖出阶段），以后换配置可用。

---

## 4. 关键细节

### 4.1 体检（任一项失败：当天不交易，立即邮件）
- 计划：从前一交易日观察目录读 `evaluation.json`；`observe_only=false`，`outcome.plan` 非空、`status=READY`、`event.execute_date`=今天、现在早于 `valid_until`；`rebalance_plan.json` 字节与 `outcome.plan` 一致；`account_key`、策略 ID 对得上。
- 8001 `GET /health`：`connected`、`write_ready` 为真（字段以实现时实际返回为准）。
- `GET /strategy-accounts/etf_r5`：`blocked=false`、`broker_account_verified=true`、预留与未结卖款为 0；`/intents` 无未结意图。
- 股数：策略视图持仓与账户级 `/positions` 逐只相等。
- 归属：池内 31 只都归 `etf_r5`。
- 规则续期前提：当日各只涨跌停价是 0.001 的整数倍（§4.2）。
- 本地状态文件：不存在，或属于同一份计划（续跑）。

### 4.2 执行报价 `ExecutionQuote`【已定 2026-10-27/28】
- `raw_open`：8001 `/tick` 的当日开盘价；为 0/空则每 2 秒重读，最多 60 秒；仍无则该只报价缺失，交给规划器阻断。
- 新鲜度：tick 时间戳是今天且 ≤60 秒。
- `state`（`MarketState`）：涨跌停价取 `/instrument` 的 `UpStopPrice`/`DownStopPrice`；停牌取 `InstrumentStatus`；`has_real_bar` = 开盘价>0；`status_known=true`；`available_at` = 读取时刻（必须 ≤ 账户观察时刻）。
- `rule`：取计划 `dataset_id` 对应数据集里该只的规则，**复制一份把 `valid_to` 延到执行日+1 天**，tick/手数/上限/`limit_kind` 原样（F6）。只有体检中涨跌停价对齐 0.001 时才续期；对不上就停、邮件，由用户更新规则。
- `valuation_mark`：`ValuationMark(code, 执行日, raw_open, 执行日, "CURRENT_OPEN", True)`（F4）。
- **涨跌停/停牌补检查**【已定】：开盘价=涨停价 → 该只不买；=跌停价 → 不卖；停牌 → 都不做。做法：把该方向不可成交的标的报价按缺失交给规划器，由它阻断；若阻断的是必要卖单，当天不放买单（R5 规则，不放宽）。只会更保守。

### 4.3 盘中账户视图（新写，只读）【已定】
现有 `GateStrategyAccountReader` 给持仓打 `CURRENT_CLOSE` 估值，不能用于 `build_batch`（F4）。新函数复用 `project_gate_strategy_snapshot` 的身份、锁、在途单、预留、股数核对，区别只有：持仓估值改为 §4.2 的开盘价 `CURRENT_OPEN`；权益 = 现金 + Σ 数量×开盘价；`source="GATE_STRATEGY_INTRADAY"`。放在执行器包里，不改 R5 读取器。第二次调用前必须全部卖单 `DONE+reconciled`，此时预留为 0、`available_cash=accounting_cash`。

### 4.4 卖单
- `build_batch` 给出的必要卖单按序一批发出，并行轮询；请求 `direction=24`，`volume` = 规划器股数，限价 §4.6，`fee_ceiling` = 规则费用×1.1（网关会再取保守值的较大者）。
- 每笔从发出起最多 60 秒；超时撤单 → refresh 到终态 → 剩余数量（需求量−已成交）**只再发一次**（`attempt=2`，同样 −100bps）；仍不完 → 停、邮件、不放买单【已定 A3】。
- 完成标准沿用 R5：成交量 = 原始需求量。任一必要卖单未完成 → 当天**全部**买入不放（`ALL_REQUIRED_SELLS_COMPLETED`，不放宽）。

### 4.5 买单
- 第二次 `build_batch`：同一计划、同一开盘价报价、卖后真实账户 → 只出买单，预算是真实现金，按评分优先/容量/裁剪全由 R5 负责。
- 一批发出，**互不影响**；每笔 5 分钟，到时撤单、放弃该只；**次日不补**，欠配到下周计划【已定】。
- 资金：规划按 15bps 代理价算预算；网关按限价（+30bps）×数量 + 保守费用（约 0.2%）预留。差额约 0.35% 的买入额，计划仓位上限 90% 留下的 10% 现金足以覆盖。

### 4.6 价格【已定 2026-10-27】
- 不用市价单。限价是"最差可接受价"，成交在盘口价（F18；实盘【未验证】）。
- **规划（算股数）**：HIGH 15bps，与回测 HIGH 一致；佣金 0.000085（冻结）。
- **买单限价**：开盘价×(1+30bps)，按 tick 向上取整，不超涨停。
- **必要卖单限价**：开盘价×(1−100bps)，按 tick 向下取整，不低于跌停。
- 不追价，不做"追一次"（每次追价都要撤单，撤单超时会让网关停写）。
- 依据：1 分钟线实测（31 只 × 139 个交易日 = 4308 个 ETF-日，2026-04-01—10-27，K 线估计非精确成交率）：

| 限价宽度 | 买 1 分钟不成交 | 买 5 分钟不成交 | 卖 1 分钟不成交 | 卖 5 分钟不成交 |
|---|---|---|---|---|
| 15bps | 4.04% | 2.76% | 1.14% | 0.84% |
| 30bps | 1.67% | 0.93% | 0.39% | 0.28% |
| 50bps | 0.72% | 0.37% | 0.09% | 0.07% |
| 100bps | 0.02% | 0.02% | 0.00% | 0.00% |

  另：开盘后第一分钟收盘价偏离开盘价的绝对值，中位数约 27bps、90 分位约 73bps（噪声，方向对称）。

### 4.7 等待、撤单、剩余数量
- 每 2 秒对所有未终态委托各 refresh 一次。
- 撤单**串行**、相邻间隔 ≥1 秒；任一撤单返回不确定或 refresh 一直不终态 → 停止后续所有撤单和发单，邮件。
- 撤单后必须 refresh 到 `DONE+reconciled` 才算终态（F17）。
- UNKNOWN 超过 5 分钟 → 停、邮件、不重发。

### 4.8 幂等与重启续跑
- `request_id = r5:{tag}:{序号两位}:{S|B}:{尝试}`；`order_remark = {tag}:{序号两位}{S|B}{尝试}`（约 26 字符），`tag = execution_tag(plan)`（计划 ID 哈希前 20 位）。完全由计划决定。
- 状态文件 `execution/<执行日>/execution_state.json`：每笔请求在发 HTTP **之前**原子写入（写临时文件→fsync→rename），只记"发了什么、网关回了什么"，不记资金。
- 超时/5xx/断连：同一请求重放，最多 3 次、间隔几秒；仍失败 → 停、邮件。
- 崩溃后重跑：读状态文件，对已落盘请求原样重放，逐笔 refresh 后接着做；超过 10:30 不再发新单。

### 4.9 持有期认单（R5 唯一要改的地方）【已定 2026-10-28】
`advance_actual_holdings(..., binding="LEGACY")` 新增参数：
- `LEGACY`（默认）：原规则完全不变（`R5_K45` + 备注全等）。
- `GATEWAY`：备注必须以 `execution_tag(plan) + ":"` 开头；必须带 `intent_id`；不检查 `strategy_name`（F11，归属由令牌隔离的接口证明）；`trade_instant` 接受浮点 Unix 秒；仍要求当天、在交易时段内、量价额自洽、与计划权限一致、最终与账户股数核对。
- `GateStrategyAccountReader` 调用时传 `GATEWAY`；其他读取器不变。不伪造字段，不删旧路径。
- 仍拒绝：别的计划标签、`SA:` 自动备注、手工单、只有前缀相同但无冒号、别的策略的成交。

### 4.10 手续费【已定】
规划用 0.000085（冻结，改了要重测全部回测并重走批准），账本按 ETF 规则 0.00005/最低 5 元记账，每笔差约 1.4 元、方向保守。报告并列两个数；真值以交割单为准。

### 4.11 报告与通知【已定】
- `execution/<执行日>/report.json` + `report.txt`：计划摘要；每笔请求、`intent_id`、终态、成交股数与均价、**相对开盘价偏离（bps，带正负：买贵/卖便宜为正）**、规则费用、规划假设费用、QMT 回报费用；没成交/放弃的原因；闲置现金；账本 vs 柜台现金差（只记录）。
- 汇总：带符号平均偏离、分布、超过 5/15bps 的笔数、没成交笔数，对照回测 5/15bps。**单笔超 15bps 不告警**。
- 邮件：复用 `scripts/write_ready_alert.py` 同一 SMTP 配置（运行时读 Policy `.env`，不打印）；异常立即发；每天一封摘要。发送失败只写日志，不影响交易。

---

## 5. 网关返回怎么处理【已定 C11，2026-10-27】

| 情况 | 处理 | 邮件 |
|---|---|---|
| 202，UNKNOWN/ACTIVE | 每 2 秒 refresh 到终态 | 否 |
| 超时、5xx、连接断开 | 同请求重放 ≤3 次；仍失败停 | 失败时立即 |
| UNKNOWN 超过 5 分钟 | 停，不重发 | 立即 |
| 409 `strategy or global broker cash insufficient` | 该只放弃，记录 | 摘要标红 |
| 409 `another unsettled intent owns this security` | 本次发的先处理完；非本次发的停 | 立即 |
| 409 `broker position/sellable evidence is not ready for sell` | 该只放弃，当天买入整体不放 | 立即 |
| 409 `instrument is unowned or belongs to another strategy` | 停（体检已预查） | 立即 |
| 409 `outside verified weekday trading session` | 停排查 | 立即 |
| 409 `fixed execution price outside verified exchange band` | 按涨跌停价重算一次；仍不行放弃 | 摘要 |
| 409 持仓不一致 / 账本已锁 | 当天所有动作立即停止 | 立即 |
| 409 `broker write path not ready` / 403 写未开 | 停；是否重启 8001 由人决定 | 立即 |
| 撤单超时或不确定 | 停，不再撤其他单 | 立即 |
| 买单 5 分钟未成交 | 撤单、放弃该只，其他买单不受影响 | 摘要 |
| 卖单部分成交 | 剩余重试一次，仍未完就停、不放买单 | 立即 |
| 执行器崩溃 | 重跑续跑；超过 10:30 不发新单 | 立即 |
| 邮件发送失败 | 只写日志 | — |

---

## 6. 模块与文件（ETF 仓库，分支 `feat/r5-executor-20261028`，worktree `/home/wjc/.devspace/worktrees/etf-r5-executor-20261028`；**2026-11-03 已合并进 ETF 主仓分支 `codex/equity-only-annual-return-20261005`，该 worktree 和本地分支已删**，代码现在直接在主仓 `src/r5/live_exec/`）

| 文件 | 内容 | 行数 | 可复用 |
|---|---|---|---|
| `src/r5/live_exec/gate_orders.py` | 网关薄客户端（下单、refresh、cancel、视图、意图、健康、tick/instrument）+ 返回分类：继续/放弃该只/全部停 | ~150 | 其他策略可抄 |
| `src/r5/live_exec/order_loop.py` | 单笔生命周期：先落盘→发送→轮询→超时撤单→剩余重试一次→重启续跑；确定性 `request_id` | ~220 | 其他策略可抄 |
| `src/r5/live_exec/r5_execute.py` | R5 专用：体检、报价组装（规则续期、涨跌停补检查）、盘中账户视图、两次 `build_batch`、卖买分阶段、买卖不同限价 | ~350 | 仅思路 |
| `src/r5/live_exec/report.py` | 报告 + 摘要邮件 | ~120 | 部分 |
| `src/r5/signal/live_holding_history.py` | `binding` 参数（§4.9） | ~40 | — |
| `src/r5/cli.py` | `r5 execute --config --mode dry-run\|send` 子命令 | ~40 | — |
| `tools/gate_order_smoke.py` | 下单流程测试：对指定策略（`etf_probe`）按 JSON 订单清单走 `gate_orders`+`order_loop` | 计入测试 | — |

---

## 7. 固定实盘目录【已定 2026-10-28】

`/home/wjc/src/github/etf/runtime/private/r5_live/`（ETF 主目录，不在 worktree 里；`runtime/private/` 已被 git 忽略）

```
config/     signal_config.json、recipe_acceptance.json、etf_r5.token（0600）
tokens/     etf_probe.token（0600，已建）
data/       每晚数据集
signal/     R5 观察记录（持有期连续性依赖它；首次建立时复制 10-26 记录）
execution/  <执行日>/execution_state.json、report.json、report.txt
logs/
```
旧的 `D:\src\qmt_gate\data\step3_20261026\live\` 原样保留，只复制不移动。

---

## 8. 实现清单（按顺序；每步完成即本地 commit，不 push）

| # | 内容 | 完成标准 | 是否下单 |
|---|---|---|---|
| 1 | §4.9 `binding` 参数 + 单测 | 新旧两种规则正反例全过；先用一条真实网关成交行（账本存档）做离线回放 | 否 |
| 2 | `gate_orders.py` + 返回分类 + 单测（假网关） | §5 每一行有对应用例 | 否 |
| 3 | `order_loop.py` + 单测 | 落盘先于发送、同号重放、超时撤单、剩余重试一次、崩溃续跑、撤单不确定即停 | 否 |
| 4 | `r5_execute.py`：体检、报价组装、规则续期、涨跌停补检查、盘中账户视图、两次 `build_batch`、限价计算 | 用 10-26 真实观察文件 + 合成报价离线跑通；`build_batch` 无 `FUTURE_CLOSE_VALUATION`/`QUOTE` 类阻断 | 否 |
| 5 | `report.py` + 邮件摘要；`cli.py` 子命令；`tools/gate_order_smoke.py` | dry-run 端到端（假网关）出报告 | 否 |
| 6 | 建固定实盘目录、迁移配置（复制）；当晚 EOD 作业改用新目录 | 当晚 observe PASS，观察记录连续 | 否 |
| 7 | 跑与改动相称的 R5 回归（signal/execution 相关） | 通过，失败如实报告 | 否 |

---

## 9. 测试计划

1. **离线单测**（假网关，不连 8001）：正常卖后买；卖单部分成交→剩余重试一次→仍不完不买；卖单被拒；买单资金不足；买单 5 分钟未成交→撤单放弃，其他买单照常；撤单不确定→停；超时→同号重放；UNKNOWN 超 5 分钟→停；崩溃续跑；账本自锁→全停；涨停不买/跌停不卖/停牌不做；规则续期与涨跌停价不对齐 0.001 时停；限价取整与涨跌停截断；`binding` 新旧规则正反例。
2. **dry-run**（只读，连 8001 读视图/行情，不下单）：交易日 09:30 后对 `etf_r5` 跑，核对算出的委托、限价、预算与研究预期；首次在 10-29 上午（无计划日，可用 10-26 观察文件的结构 + 当日开盘价验证报价与账户视图）。
3. **模拟盘发单 · 下单流程**（`etf_probe`，**每次先征得用户同意**）：`tools/gate_order_smoke.py`，2 只 ETF 小额（各 100–200 份）买入，次日卖出；覆盖发单、轮询、撤单（挂一笔不可成交价→到时撤单）、同号重放、续跑。不在 `etf_r5` 上做（F13）。
4. **模拟盘发单 · 真计划**（`etf_r5`，**先征得用户同意**）：首份可执行计划（目标 10-30；任一前置未通过则顺延 11-05）为空仓纯买入；之后连续 ≥5 个交易日，覆盖一次有卖有买的常规调仓。
5. **验收**：每天柜台、账本、R5 持有期三方一致；无 UNKNOWN 残留；报告完整；平均偏离与没成交笔数如实记录（不以单笔 ≤15bps 为标准）。

**10-30 能否上**：需同时满足——清单 1–6 完成并测试通过、10-28/10-29 晚 EOD 作业 PASS 且 10-29 出 READY 计划、10-29 上午 dry-run 通过、`etf_probe` 小额测试通过且用户同意。任一不满足 → 10-30 计划**不执行、也不人工下单**，顺延 11-05【已定】。

---

## 10. 明确不做
集合竞价、TWAP/VWAP、盘中重算信号、改 R5 信号/风险/批准链/冻结配置、自动重启 8001/QMT、解除锁、手改账本、实盘、次日补买、追价。

## 11. 未验证与风险

- 【未验证】实盘越界限价是否同样成交在盘口价 → 上实盘前用最小单实测。
- 【无法实测】部分成交：模拟柜台造不出，只有离线单测；实盘首次出现时重点看报告。
- 【未验证】网关 `/health` 字段名、`/tick` 开盘价字段在 09:30:05 是否已就绪 → 实现与 dry-run 时确认。
- 晚间作业约 3 小时（Tushare ~85 分钟 + 公告索引 ~60 分钟），必须每个交易日都跑；漏跑会冻结已有持仓的调仓判断（F12）。上线稳定后改计划任务。
- K4.5 没有周中风险减仓（F9），属研究阶段的策略属性，执行器不改。
- 网关要求账户至少一行持仓才能证明账户身份；当前账户有 Policy 持仓，不受影响。

## 11A. 实现时的调整与新发现（2026-10-28 编码中，均已在代码和测试里体现）

1. **涨跌停补检查的做法更精确了，规则不变**：§4.2 原写"不可成交方向按报价缺失交给规划器"。实测按缺失处理会把整只持仓变成 `UNRESOLVED_HOLDING`，连带阻断全部买入（过度阻断）。改为：续期的那份规则副本把 `limit_kind` 设为 `BOUNDED`（当日涨跌停价来自交易所实时数据），由 R5 原生的 `is_open_tradable` 判断"涨停不买、跌停不卖"，只影响该只该方向；阻断的若是必要卖单，仍按 R5 规则当天不放买单。离线用例：跌停的必要卖单阻断全部买入、涨停只挡那一只买入。
2. **网关价格是浮点数**：10-28 实测 159992 跌停价读成 `0.7030000000000001`。离最近 0.001 价位不到千分之一个价位才视为该价位，否则停（视为规则变化）。
3. **规则续期的前提核对改为直接比最小价位**：合约详情有 `PriceTick`，与数据集规则 tick 不等就停；涨跌停价对齐由第 2 条保证。
4. **现金差**：共享账户里柜台现金是所有策略合计，单个策略现金无法与柜台比较；报告只记录策略视图现金（§4.11 原写"账本 vs 柜台现金差"不可行）。
5. **晚间作业必须用 `signal plan` 而不是 `signal observe`**：observe 只观察、不发布 `rebalance_plan.json`，记录里 `observe_only=true`；`etf_r5` 一旦有成交，前一晚若只是 observe，当晚持有期推进报 `TRADE_PLAN_UNPUBLISHED`。执行器也只认 `observe_only=false` 的已发布计划。
6. **下单流程测试的策略**：`etf_probe` 名下没有任何证券（池内 31 只都归 `etf_r5`），无法下单；`sim_rot` 名下有两只池外 ETF（159919.SZ、510310.SH，持仓 0，现金约 4.99 万）。待用户决定改用 `sim_rot`，还是给 `etf_probe` 登记一只池外 ETF（改账本）。
7. **晚间作业仍是分段手动**：抓取、公告发现与评审（遇到新标题要人工归类）、建数据集、LIVE_EOD 证明、`signal plan`。全自动化属于"晚间作业提速"待办，不在执行器范围。
8. **命令行**：`r5 execute daily --config --mode dry-run|send --run-root [--settings] [--no-email]`；固定目录里的 `run_execute.sh dry-run|send` 封装了它。退出码：NOTHING_TO_DO/DONE 为 0，STOPPED 6，ERROR 7，DONE_BUYS_HELD（必要卖单没完成、当天买入未放）8。
9. **订单序号**：卖单 00 起、买单 50 起，按同方向内的规划顺序编号，dry-run 与实发一致。
10. **崩溃后重跑改为"只收尾、不续下"（比 §4.8 更保守）**：账户读取器见到在途单就拒绝，原设想的"读状态文件接着做"走不通。现在同一天再次 `send` 时，若已有状态文件：逐笔刷新/同号重放/到时撤单，把已发出的单全部收尾到确定结果，然后停下（STOPPED）等人看报告，不发任何新请求号。副作用：同一天不可能把计划执行两遍。

11. **晚间作业实跑记录（10-28，固定目录首夜，全程约 3.3 小时：18:04–21:17）与踩到的坑**（脚本在 `data/step3_20261028/`）：
    - 抓取：`fetch_live.sh`，增量 85 分钟，`COMPLETE`、无错误、沪深日历无差异（先用 8002 `data/download` 补了 399001.SZ/000001.SH 日线，避免模拟端 QMT 日历缺当天）。
    - **建数据集默认复用旧公告缓存**：`update` 一次就停在"需要评审"，但公告页最新只到 9-25、分红表只到 2025 年、评审请求只有 2 条记录（10-26 是 90 条）。必须再跑 `resume --refresh-discovery` 强制重抓（`resume_discovery.sh`，约 100 分钟，这次一次成功）。**提速待办要把强制重抓写进脚本。**
    - **证据要手动再导入**：分红公告 PDF（515180，AN202610131830374777）和 2020-02-25 三只 ETF 的 6 份行情原始响应，都要放进 `--evidence-dir`（`evidence_dir/admission/notices|crosscheck/evidence/`）再 `resume`；本次复用 10-26/10-21 已下载的原件，核对哈希一致、PDF 内容就是该公告。
    - 评审脚本（`make_decision.py`）新增归类（均为非经济事项，仅凭标题与披露类别，原文未下载，已在评审记录里如实写明）：`申购赎回代办券商`（国联安/512480，10-27）、`基金转换业务`（华宝，场外基金间转换，不是份额折算）、`系统升级…暂停…交易系统`（国泰）。脚本改为一次列出全部未归类标题再停，不再逐条停。
    - 结果：数据集 `786a2e8e…ab77`（5268 会话、覆盖到 10-28，交叉核对 CLEAN、待评审 0）；`finish` → LIVE_EOD、`ready_for_signal`、下一交易日 10-29；`signal plan` → `MONITOR_ONLY`（今天不是调仓日）。
    - **`signal plan` 需要数据根下的 `live_days/<数据集>/` 证明目录**（不在数据集目录里），固定目录 `data/live_days/` 要一起复制，否则报 `LIVE_DATA_NOT_PREPARED`。
    - **风险状态的最高权益水位仍是 1,000,000**（10-26 账户 100 万时记下的，50 万划转后账户权益 50 万）。K4.5 风控叠加层关闭（`DISABLED`），目前不起作用；若以后启用叠加层，回撤会按 100 万→50 万算成 50%，届时必须先处理。我没有手改任何状态文件。

## 11B. 测试记录

| 日期 | 层次 | 内容 | 结果 |
|---|---|---|---|
| 10-28 | 离线 | 新增 65 项（假网关，覆盖 §5 每一行）；全量 unit+integration 回归 | 新分支 2342 过/5 败，基线 2265 过/5 败，**失败的是同样 5 项旧问题，无新增** |
| 10-28 | 只读 | 真实配置 `r5 execute daily --mode dry-run`（固定目录） | 无已发布计划，正确返回 NOTHING_TO_DO |
| 10-28 13:01 | 只读 | 真实网关：体检、31 只报价（开盘价/涨跌停/规则续期 BOUNDED）、盘中账户视图 | 全部通过；`etf_r5` 现金 50 万空仓 |
| 10-28 14:02 | **模拟盘发单**（用户同意，`sim_rot`） | 510310 买 100 限价 4.053；159919 买 100 限价 4.199（远低于买一，测撤单） | 510310 成交 **4.028**（发单前卖一 4.029，限价只是保护线、成交在盘口价得到实证）；费用 5 元按规则确认；159919 到 60 秒撤单→DONE 成交 0、预留释放；账本现金 49911.60→49503.80 对上；账本与柜台 510310 均 100 股；无在途意图 |
| 10-28 14:04 | 模拟盘（无新单） | 已成交请求原样重放 | 回同一意图、`sent_again=False`，成交仍 1 条 |
| 待做 | 模拟盘 | 10-29 卖出 510310 100 股（T+1）、`r5 execute` 用真实计划 dry-run（10-30 开盘）、`etf_r5` 首份真计划发单（须用户同意） | — |

## 12. 决策记录

| 日期 | 决定 |
|---|---|
| 10-26 | 卖/买各一批发出、并行跟踪；保留"必要卖单全部完成才买入" |
| 10-27 | 09:30:05–10:30；资金 50 万；模拟阶段手动、稳定后自动；代码放 ETF 仓库；估值用执行日开盘价；买单 5 分钟/卖单 60 秒；失败不补买；卖单剩余重试一次；现金差只记录；复用邮件、每天摘要；费用口径不改、报告并列；只减仓沿用卖出机制、失败立即邮件；C11 故障表通过；上线五步、赶不上顺延 |
| 10-27 | 买 +30bps / 必要卖 −100bps（分钟线实测后）；报告看平均偏离，单笔超 15bps 不告警 |
| 10-28 | 持有期认单：直接改记账函数加 `binding`；规则有效期由执行器续期 + 体检核对；`etf_r5` 划 50 万给 `etf_probe`（已执行）；下单流程测试用 `etf_probe`（令牌文件已建）；固定实盘目录；允许新分支本地 commit |
