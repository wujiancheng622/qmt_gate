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
