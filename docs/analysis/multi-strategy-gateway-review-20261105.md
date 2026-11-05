# qmt_gate 多策略共享账户网关：代码评审（交叉评审用）

- 日期：2026-11-05。评审者：Claude（Opus 5.5）。
- 代码基线：分支 `upgrade/xtquant-big-convert-0.3.53-final`，提交 `4ed6bc7`，评审时工作区干净。本文和 `docs/analysis/multi_strategy_review_20261105/` 下的三个复现脚本，已经和第 10 节的修复一起在本地提交，没有推送。
- 证据层：只读代码、离线复现（临时库 + 假柜台，不连 QMT）、对两个真实账本的只读查询、仓库现有离线测试（同一基线上 983 项全部通过）。**本文没有任何模拟柜台或实盘的现场证据。**
- 评审本身没有改代码、配置或账本，没有下单，没有读 `.env`、策略令牌或控制密钥。
- **更新（同日，复审之后）：** 按复审 `docs/analysis/shared_account_cross_review_20261105.md` 的收敛意见和用户"只修严重问题"的决定，已经实施首批修复，见第 10 节。第 3 节里没有列进第 10 节的修法，仍然只是拟议。
- 已并入第二份独立评审 `docs/analysis/shared_account_code_review_20261105.md`（另一个模型同日完成）。它的 6 条发现我都逐条对着代码核对过，其中 3 条是我第一轮漏掉的，已经独立复现确认（第 9 节有对照表）。
- 用途：交给其他模型做交叉评审。第 8 节是给评审模型的说明，可以直接整段粘贴。

---

## 0. 结论

1. **下单、成交、手续费这条记账主线的金额算术没有发现问题，但复审找到了一处并发窗口（N1，已修复）。** 预留和释放的算术、成交去重、部分成交、手续费结算、T+1、"同一个 request_id 绝不重发"，逐段推算后都没有问题（推导见第 4 节）。复审指出：卖单的回款先变为可用，红利税在下一个事务里才扣。如果另一笔买单正好插在两个事务之间，就能突破这个策略的预算，复审的复现里这个策略的现金最后是 −162.04 元。我第一轮漏掉了这一点；已改为在同一个事务里扣税，见第 10 节。
2. **有 1 个 P0，出在 11-02 新加的"领养手动持仓"和分红计算的组合上（P0-1）。** 分红按"当前持股倒推登记日持股"来算，但倒推时没有扣掉登记日之后才领养进来的股份，结果会给策略记入根本没有到账的分红现金。实盘 8003 是 credit 模式，会自动入账。这一条由第二份评审最先发现，我已独立复现。
3. **其余问题集中在多策略之间的故障隔离和 11-02 新入口的边界上。** 现在的设计是"一处出异常，所有策略一起停"；还有几处会让一个策略、或者用户的一次手动操作，拖住其他策略的资金和下单，或者把股份记到错误的策略名下。全部 P1 都在临时库上离线复现过。
4. **现在没出事，是因为现金宽裕、账户从没清空过、手动交易少。** 模拟柜台可用 878.7 万，只分了 172.8 万给策略；实盘可用约 25 万，只分了 4.5 万。两个账户一直有持仓（实盘一直有 513300）。用户也基本不在策略持有的标的上手动交易。只要账户分满给多个策略、账户整体清仓，或者在同一账户里手动交易、领养，这些问题就会真的触发。
5. **实盘 8003 的两条保护已经失效（P1-4）。** 文档里写的"3 万上限 + 只能买登记标的"，在 11-02 改成"空仓先买先得 + 页面领养手动持仓"之后已不成立。
6. **验收的时间差。** 主体生产验收是 10-29；领养、STOCK 策略持 ETF、首次买入自动认领这几个入口是 11-02 才加的（提交 `90f386e`、`d9a298d`）。P0-1、P1-4、P1-7 以及 P1-3 的一部分，都落在旧验收没覆盖到的新组合上（这个观察来自第二份评审）。

### 问题总表

| 编号 | 级别 | 一句话 | 证据 | 来源 / 已知情况 |
|---|---|---|---|---|
| P0-1 | P0 | 领养的手动持仓会被算进登记日持股，策略凭空多出分红现金 | 代码；复现 I | 第二份评审 F2 首先发现，本人已复现 |
| P1-1 | P1 | 账户里只要还有任一未结单，别的策略卖出的回款就不能马上再买 | 代码；复现 A/B；第二份评审 F4 用另一种触发方式复现 | 本文；F4 同一机制 |
| P1-2 | P1 | 账本空闲时，柜台上一笔外部挂单会让所有策略的所有新单被拒，包括止损卖出 | 代码；复现 C；单测把它当作预期行为 | 本文 |
| P1-3 | P1 | 任一"策略名下"证券数量对不上，就整本账锁死；已清仓但仍挂着归属的证券被手动买入也会触发；没有正式的解锁函数 | 代码；复现 D/E；只读查询 | 本文；"手动交易会锁账本"此前已知，锁的范围和解锁缺口未见记录 |
| P1-4 | P1 | 实盘 8003 的资金上限和标的白名单已失效；领养接口只要普通策略令牌，也不看交易写开关 | 代码；复现 F；只读查询 | 本文 + 第二份评审 F1 |
| P1-5 | P1（已知） | 任一下单或撤单调用出错，所有策略停写，撤单也返回 503，直到重连或重启；确定没发出的拒绝也会触发 | 代码 | 已知：验收文档列为 P0-2，有邮件告警 |
| P1-6 | P1 | 整个券商账户没有任何持仓时，读账户、首次买入都被拒；卖掉最后一只持仓后，refresh 失败，真实成交记不进账本 | 代码；复现 J1/J2 | 第二份评审 F3 首先列出（源码注释里承认过这个边界） |
| P1-7 | P1 | 人工改归属（`reassign_security`）不检查待到账送转，原主人应得的送股会记到新主人名下 | 代码；复现 K | 第二份评审 F5 首先发现（对方评 P2） |
| P2-1 | P2 | 撤单重试两头卡住：结果不确定后不能再撤；被拒后 10 分钟内的重撤到不了柜台 | 代码；复现 G/H | 本文；C6 记录过"未派发"的情形（已修） |
| P2-2 | P2 | 没结的意图没有统一的恢复者：前几天遗留的、或者策略退出后没人 refresh 的意图一直占着资源，并放大 P1-1 | 代码；第二份评审 F4 复现 | 本文 + 第二份评审 F4 |
| P2-3 | P2 | 账本每个事务都拿写锁并做全表工作，随意图条数增长明显变慢 | 代码；计时 | 本文 |
| P3-1～P3-6 | P3 | 见 3.11 节（P3-1 对方评 P2） | 代码 | — |
| N1 | P1（复审） | 卖单回款先变为可用、红利税后扣，插进来的买单能让策略现金变负 | 复审复现；本文回归测试 | 复审新发现，已修复 |
| N2 | P2（复审） | 已冲销的卖单仍参与分红倒推，100 股算成 200 股权益 | 复审复现；本文回归测试 | 复审新发现，已修复 |

各项是否已修复，见第 10 节。

### 修好之前的临时运营规则

这些规则不改代码、不改账本，可以马上执行；是否采用由用户决定。第 10 节的修复在 8001/8003 重启加载之后，P0-1、P1-6、P1-7、P1-2 这四条就可以取消；P1-3、P1-4 两条仍然适用。

| 针对 | 临时规则 |
|---|---|
| P0-1 | 领养手动持仓之前，先查这只证券最近 15 个自然日内有没有除权除息（扫描回看窗口是 15 天）；有的话先不要领养。领养后第二天看 `GET /api/v1/corporate-actions` 和现金差值报告。 |
| P1-6 | 每个账户里始终保留至少一只持仓。实盘现在一直有 513300，不要把它卖光；如果要卖，先让网关的 refresh 都结完。 |
| P1-7 | 调用 `reassign_security` 之前，先查 `corporate_actions` 里这只证券有没有 `shares_booked IS NULL` 的 OPEN/MANUAL 事件。 |
| P1-3 | 不在任何"有主人"的证券上手动交易，包括已经清仓的（查 `instruments` 表）。 |
| P1-2 | 8003 交易时段尽量不要留手动挂单；留了的话，挂单期间账本空闲时网关会拒单。 |
| P1-4 | 修好之前，不要在实盘 Policy 页面添加 UNASSIGNED 的证券（尤其 513300）。是否把 513300 在账本里设为 blocked 属于改账本，需要用户决定。 |

---

## 1. 背景（读懂问题需要的最少知识）

### 1.1 部署

| 端口 | 角色 | 账户 | 账本 |
|---|---|---|---|
| 8001 | 模拟盘交易网关：`QMT_ROLE=full`、`QMT_BACKEND=core`、`SHARED_ACCOUNT_MODE=enforced`；分红为 receivable 模式 | 模拟柜台 | `data/shared_account.sqlite3` |
| 8003 | 实盘交易网关：同一份代码，独立启动脚本；分红为 credit 模式（股票分红在除息日自动入账） | 实盘 | `data/real_rw/shared_account.sqlite3` |
| 8002 | 研发行情服务：只读，没有账本 | — | — |

QMT 里运行一个"核心"策略。它由 `scripts/build_qmt_core.py` 以 `core/QMT_CORE_BASE_071_settle15.py`（上游 xtquant_big_convert 0.3.71）为基线生成。网关通过命名管道调用核心，下单和撤单带 HMAC 签名。核心为下单和撤单等柜台确认最长 15 秒，网关最多等 20 秒（`src/qmt_bridge/core_provider.py:24`）。

### 1.2 共享账户模型

一个柜台账户对应一个 SQLite 账本，代码在 `src/qmt_bridge/app/services/shared_account.py`，金额一律用整数分。

- `control`：全账户状态。包括 `broker_available`（最近一次读到的柜台可用现金）、`headroom`（全账户买入额度）、`blocked`（全局锁）、`trading_enabled`、`observed_at`。
- `strategies`：每个策略的会计现金 `cash_cents` 和资产类别。资产类别分 STOCK 和 ETF，STOCK 策略也可以持有 ETF。
- `instruments`：每只证券唯一的主人 `owner`（或 `UNASSIGNED`）、数量、可卖数量、单证券锁。
- `intents`（委托意图）、`children`（柜台子单）、`fills`（成交）、`fee_accounting`、`transfers`（审计流水）、`corporate_actions`（分红送转）。

### 1.3 意图状态机

`PREPARED`（已预留）→ `DISPATCHING`（已占用唯一一次发送机会）→ `UNKNOWN`（已调用柜台，可能带临时回执）→ `ACTIVE`（已绑定柜台子单）→ 可选的 `CANCEL_PENDING` → 卖单进入 `SELL_SETTLEMENT_PENDING` → `DONE`。

进入 `DISPATCHING` 之后，任何异常都只记 `UNKNOWN`：不释放资金，也不重发。

### 1.4 主要链路（`src/qmt_bridge/app/services/shared_execution.py`）

- **下单 `submit`**，按顺序经过：
  1. 进程内发单闸：同一时刻只放行一笔，最多排队 5 秒。
  2. 柜台在线闸。
  3. 交易时段检查。
  4. 行情和涨跌停校验。
  5. 读持仓并对账（`reconcile_positions`，这一步可能上全局锁）。
  6. 读柜台现金（`_observe_broker_cash`）。
  7. `reserve`（预留）→ `claim_dispatch`（占用发送机会）。
  8. 调用核心，记 `UNKNOWN` 和临时回执。
- **刷新 `refresh`**：查当日全部委托和成交，按 `order_remark` 找到自己的柜台单，然后绑定子单、记入成交、终态时结算。**账本只在策略调用 refresh 时才往前走**；推送事件只是提示（`CORE_EXEC_HINT`），不入账。
- **撤单 `cancel`**：先 refresh，再把意图置为 `CANCEL_PENDING`，发一次撤单。资金和股份要等之后 refresh 看到终态才释放。
- **分红送转**：每天第一次下单或读账户时，网关扫描持仓证券最近 15 天的 QMT 除权因子（`corporate_actions.py:40`），按"登记日持股"记录事件。股票现金分红在 credit 模式下直接加进策略现金，在 receivable 模式下先记应收、等用户同意；送转股在柜台持仓出现后自动入账。

### 1.5 两层额度

- **策略级**：可用现金 = 策略现金 − 在途预留 − 未结卖出回款 − 费用预留（`shared_account.py:676-681`）。
- **账户级 `headroom`**：下单预留时扣减，买单结束时退回没用掉的部分；只有在"全账户空闲"时才按柜台现金重置（见 P1-1）。
- 一笔买单必须同时不超过策略级可用、`headroom` 和 `broker_available` 三者（`shared_account.py:681-683`）。

### 1.6 归属规则（用户 2026-11-02 的决定）

- 一只证券同一时刻只属于一个策略。
- 空仓证券谁先买归谁（`_claim_on_first_buy`）；被占的策略这次跳过，钱空着。
- 用户手动买的持仓，可以通过 `POST /strategy-accounts/{id}/holdings` 领养给某个策略（`adopt_holding`）。
- 运维还可以在进程内调用 `reassign_security`，把一只已清空的证券改给同类策略。

### 1.7 写授权

核心 provider 必须先"开写"（arm）才能发下单或撤单。任何一次下单或撤单调用出错，都会关掉写授权（见 P1-5）。只有网关启动或重连时才会重新打开。

### 1.8 当前规模（2026-11-05 只读查询）

| | 模拟 8001 | 实盘 8003 |
|---|---|---|
| 柜台可用现金（最近一次观察） | 878.7 万 | 约 25.0 万 |
| 各策略现金合计 | 172.8 万 | 4.5 万 |
| 意图条数（涉及交易日数） | 2,658（18 天，大部分是压测） | 51（3 天） |
| 有主人但数量为 0 的证券 | 44 | 10（policy 9 只，etf_test 1 只） |
| 当前未结意图 / 是否全局锁 | 0 / 否 | 0 / 否 |
| UNASSIGNED 持仓 | 无 | 513300，有持仓，`blocked=0` |

---

## 2. 范围、方法和等级

### 2.1 读过的代码

- `src/qmt_bridge/app/services/shared_account.py`：全文。
- `src/qmt_bridge/app/services/shared_execution.py`：全文。
- `src/qmt_bridge/app/routers/api.py`：全文。
- `src/qmt_bridge/app/services/qmt_handler.py`：核心后端、写授权、心跳、重连、回调和委托查询部分。
- `src/qmt_bridge/core_provider.py`、`core_broker.py`、`pipe_control.py`、`pipe_auth.py`、`cancel_dispatch.py`。
- `src/qmt_bridge/app/services/broker_link.py`、`fees.py`、`corporate_actions.py`、`event_hub.py`。
- `src/qmt_bridge/main.py`、`app/core/config.py`、`sdk.py`。
- `scripts/build_qmt_core.py`，以及 `core/QMT_CORE_BASE_071_settle15.py` 中请求处理和去重的部分。
- `scripts/write_ready_alert.py`、`scripts/cash_drift_report.py`。

### 2.2 参考的已有结论（不重复评审已现场通过的项）

`docs/test-evidence/shared-account-test-checklist.md`、`docs/upgrade/production_acceptance_qmt2133_py312.md`、`docs/upgrade/real_account_write_gateway.md`、`HANDOFF.md`，以及第二份评审 `docs/analysis/shared_account_code_review_20261105.md`。

已现场通过的内容本文视为已证实，包括：报单、成交、撤单、零成交释放、T+1、同一请求重放不重发、跨策略鉴权、重启带在途单、压力测试、收盘窗口（E11）。

### 2.3 证据等级

| 等级 | 含义 |
|---|---|
| L1 代码推断 | 读代码得出，没有运行 |
| L2 离线复现 | 临时库 + 假柜台，走真实的账本和协调器代码 |
| L3 只读查询 | 只读打开真实账本统计（与 `write_ready_alert.py` 相同的只读方式） |
| L4 模拟现场 | 模拟柜台上真实报撤（本文没有） |
| L5 实盘现场 | 实盘（本文没有） |

### 2.4 严重度

| 级别 | 含义 |
|---|---|
| P0 | 会算错钱或持仓、重复下单、跨策略串账，并且能由正常交易流程或普通用户操作触发（包括普通策略令牌能调用的接口） |
| P1 | 会让所有策略停摆、挡住减仓、绕过实盘限额；或者有 P0 类后果，但只能经由运维函数触发 |
| P2 | 较少触发的功能缺陷、恢复缺口、性能隐患 |
| P3 | 小问题、可维护性、信息隔离 |

---

## 3. 问题详述

### 3.0 P0-1 领养的手动持仓会被算进登记日持股，策略凭空多出分红现金

> 第二份评审 F2 首先发现。本人对照代码核对后独立复现（复现 I），结论一致。

**机制（L1）。**

- 领养只把证券的主人和数量直接改掉，另写一条金额为 0 的审计流水。它没有留下"这批股份是哪天进来的"（`shared_account.py:585-589`）。
- 记录分红事件时，登记日持股是倒推出来的：**当前持股 − 登记日之后的网关成交净额 − 之后已入账的送转**。领养进来的股份不是成交，所以不会被扣掉：

```python
# shared_account.py:1546-1554  record_corporate_action
if entitled_qty is None:
    later = db.execute("SELECT i.side,i.strategy_id,f.quantity FROM fills f JOIN intents i "
                       "ON i.intent_id=f.intent_id WHERE i.security=? AND f.trade_day>?", (security, record_date)).fetchall()
    booked_later = ...  # 之后已入账的送转
    entitled = (inst["quantity"] - booked_later
                - sum(r["quantity"] if r["side"] == "BUY" else -r["quantity"] for r in later))
```

- 股票分红在 credit 模式下直接加进策略现金（`:1579-1582`、`:1596-1597`）。
- 扫描会回看最近 15 天的除权因子（`corporate_actions.py:40`），所有当前持有的证券都在扫描范围内（`shared_account.py:1492-1498`）。所以只要领养发生在某次登记日之后、而这个事件还没被记录，领养进来的股份就会被算成登记日持股。

**触发条件。**

- 用户在除息日或之后手动买入（本不享有这次分红），领养给策略，随后网关的扫描才第一次记录这个事件；
- 或者用户在登记日前就持有，分红已经进了账户里属于用户的现金，之后又领养给策略。

8003 是 credit 模式，会自动入账；8001 是 receivable 模式，要用户同意才入账。送股和转增的应得数量也用同一个倒推（`:1574`），送转股实际到账数量对不上时，这只证券会被单独锁住。

**后果。**

- 第一种情况：策略现金凭空多出一笔券商从没付过的钱。全账户额度不会超过柜台真实现金，所以账户整体不会透支；但这个策略多出来的额度，实际上占用的是别的策略或者未分配的现金。
- 第二种情况：用户自己的分红现金被记到了策略名下。
- 实盘的现金差值报告第二天能看到这个偏差（超过 50 元会标出）。

**证据（L2，复现 I）。** policy 现金 10,000；除息日手动买入 600036 共 1,000 股并领养；随后记录每股 1 元的现金分红事件（credit 模式）。结果：网关推算的登记日持股为 1,000，事件状态 CREDITED，policy 现金从 10,000 变成 11,000；实际登记日持股是 0。

**为什么现有测试没发现。** 领养测试只检查当时的持股和现金；分红测试只用开盘持仓和网关成交。没有一个测试把"登记日之后手动买入 → 领养 → 自动扫描"组合起来；领养是 11-02 才加的。

**拟议修法。**
- 领养时把"证券、数量、生效日"作为一笔带日期的数量变动记下来（可以复用 `transfers`，或者新增一张小表），倒推登记日持股时，像扣成交一样扣掉登记日之后的领养数量。
- 对拿不出取得日期证据的领养持仓，在它之前登记的事件一律记成 MANUAL，不自动入账。
- 需要补的测试：上面这个例子不能自动入账；登记日前就领养、证据完整的正常分红不能被漏掉。

**请评审核对。** 除了领养，还有没有别的途径能让"当前持股"包含登记日之后才进来的、而又不是成交的股份？例如 `book_corporate_shares` 手工入账、`void_lost_orders` 冲销。

### 3.1 P1-1 账户里只要还有任一未结单，别的策略卖出的回款就不能马上再买

**机制（L1）。** 全账户买入额度 `headroom` 只在一种情况下按柜台现金重置：账本里没有任何未结单，并且柜台上也没有任何挂单。其余时候每次观察都取较小值，只降不升。

```python
# shared_execution.py:149-161  _observe_broker_cash
token = self.ledger.observation_token()
available = self._broker_cash_floor(getattr(self.broker.get_assets(), "cash", None))
if self.ledger.has_pending_execution():
    self.ledger.broker_observation(available, observed_at=time.time(), expected_token=token)   # 只降不升
    return
observed_orders = self.broker.query_orders(False)
if ... any(x.get("order_status") not in (53, 54, 56, 57) for x in observed_orders):
    raise AccountBlocked("broker has unknown/working external order; cash cannot be rebased")
self.ledger.broker_observation(available, observed_at=time.time(), reconciled=True, expected_token=token)

# shared_account.py:1389-1393  broker_observation
pending = ... "SELECT COUNT(*) FROM intents WHERE state NOT IN ('DONE','SELL_SETTLEMENT_PENDING')" ...
if reconciled and pending: raise AccountBlocked("cannot rebase cash with unknown/pending orders")
headroom = (available_cents if reconciled and not ctrl["blocked"] else min(ctrl["headroom"], available_cents))
```

`headroom` 只有以下几处会增加：

- 买单结束时退回没用掉的本金和费用预算：`close_native_execution`（`:1221`）、`retain_closed_buy_fee_budget`（`:1243`）、`_settle_fee` 的买单分支（`:1269`）。
- 买单被本地拒绝或结案：`reject_unsubmitted`（`:357`）、`resolve_unsent`（`:747`）。
- 上面说的空闲重置。

卖单成交、卖单结束、卖单结算都不碰 `headroom`：`_apply_fill`（`:959-964`）、`close_sell_execution`（`:1170-1172`）、`_settle_fee` 的卖单分支（`:1270-1272`）。

**触发条件。** 有一个策略在卖出后马上要买，而这一刻账户里另有任何未结单。两种具体情形：

- 账户基本满仓分给各策略，空闲现金不够这笔买单；例如 R5 调仓先卖后买，而 Policy 正挂着一笔限价单，或者有一笔前一天遗留的意图（见 P2-2）。
- 第二份评审 F4 给出的情形：一个策略留下一笔没人 refresh 的遗留意图，另一个策略反复买卖。每一轮买单都消耗额度，卖单又不加回，额度一路被吃光。

**后果。** 买单被拒，提示 "strategy or global broker cash insufficient"，而这个策略自己的可用现金和柜台空闲现金其实都够。拒绝是干净的 NOT_SUBMITTED，不会出现钱的错误，但调仓会停在一半，现金闲置到下一次全账户空闲。

**证据。**

- L2 复现 A/B：账户基本满仓。柜台空闲 11,000；policy 现金 10,000；etf_r5 现金 1,000，另持有 510300 共 10,000 股。etf_r5 先卖出 510300 回款 40,000，再买 510500 36,000：

```
A) policy 挂着一笔限价买单：etf_r5 可用 40995，柜台空闲 50615.0；买 36,000 -> strategy or global broker cash insufficient
B) 没有别的在途单：      etf_r5 可用 40995，柜台空闲 50995.0；买 36,000 -> UNKNOWN（已发出）
```

- 第二份评审 F4 的复现：A 有一笔没 refresh 的遗留意图；B 做了三轮 500 元的买卖，额度依次降到 1,390 / 885 / 380 元。此时柜台现金 1,970 元，B 自己可用 970 元，但含费 505 元的买单被拒；把 A 的遗留意图 refresh 结清后，同一笔买单立即通过。

**为什么现有测试没发现。** 多策略压测和并发测试都在模拟账户上跑，那里空闲现金约 880 万，`headroom` 从来不是瓶颈。相关单测只验证"不能用过期或偏高的柜台快照抬高额度"，比如 `tests/test_shared_account_ledger.py:243` 和 `tests/test_shared_pro_review.py:176`，这一点本身是对的。

**拟议修法。** 在 `close_sell_execution` 里（卖单确认终态、已有成交时），把"已记账成交额 − 该单费用上限"加回 `headroom`。第二份评审建议的"统一恢复遗留意图"（见 P2-2）是互补的：一个解决"卖出回款回不来"，一个解决"遗留意图一直占着"。

**为什么安全。**
- 加回的依据是账本里已经入账的成交，不是柜台快照，符合原设计"不靠柜台快照抬额度"的原则。
- 每笔下单在 `reserve` 之前都会重新读柜台现金，再取 `min(headroom, 柜台可用)`；`reserve` 本身也同时要求不超过 `broker_available`。所以就算回款在柜台暂时不可用（比如港股通、债券类），也只会被压回柜台真实可用数，不会透支。
- 策略级的卖出费用预留仍然单独扣除。

需要补的单测：A 场景能下单；卖单在 `void_lost_orders` 冲销后，下一次观察会把额度压回去；额度永远不超过柜台可用。

**请评审核对。** 有没有某种柜台状态，让"卖单已终态、成交已入账"但回款不能用于买入，而下一次柜台观察又没把额度压回去？`reserve` 和 `broker_observation` 之间的时间窗是否可能被利用？

### 3.2 P1-2 账本空闲时，柜台上一笔外部挂单会让所有策略的所有新单被拒

**机制（L1）。** 见 3.1 的代码：账本里没有未结单、但柜台有任何一笔非终态委托时，`_observe_broker_cash` 直接抛错（`shared_execution.py:154-159`）。这一步对买单和卖单都会调用，而且不区分（`:396`）。

**触发条件。** 用户在同一账户里手动挂单，或者港股通挂单，而且挂单期间各策略恰好都没有在途单。实盘账户里用户会手动交易 513300 和港股，所以这在 8003 上是现实场景。

**后果。** 挂单期间，这个网关上所有策略的所有新单都被拒，包括止损卖出（卖出本来不需要现金）。撤单和 refresh 不受影响。

**证据。** L2 复现 C：账本空闲，柜台有一笔外部挂单，etf_r5 卖出自己的 ETF，返回 `broker has unknown/working external order; cash cannot be rebased`。单测 `tests/test_shared_sale_fee_reserve.py:101-113` 把"抛错"当作预期行为来断言，但没有测它对下单的影响。

**拟议修法。** 发现外部挂单时不抛错，改走"有在途单"时的那条只降不升的保守路径：`broker_observation(available, observed_at=..., expected_token=token)`。也就是这次不重置额度，但不挡单。

**为什么安全。** 额度仍然只降不升，和账本有未结单时的处理完全一样。

**请评审核对。** 外部挂单存在时，取 `min(headroom, 柜台可用)` 是否仍然保守？外部买单冻结的现金已经不在"可用"里了。

### 3.3 P1-3 一只证券数量对不上，就整本账锁死，而且没有正式的解锁函数

**机制（L1）。** `reconcile_positions` 会核对所有"有主人"的证券（`owner != 'UNASSIGNED'`，**包括数量为 0 的**）。只要有一只证券在柜台的数量和账本不同、又不能用送转股解释，就上全局锁：

```python
# shared_account.py:1423, 1438-1447
tracked = db.execute("SELECT * FROM instruments WHERE owner!='UNASSIGNED'").fetchall()
changed = [r["security"] for r in tracked
           if (not pending_by_code[r["security"]] and actual.get(r["security"], (0, 0))[0] != r["quantity"])]
changed, held_back = self._book_corporate_shares(db, changed, actual)
if changed:
    db.execute("UPDATE control SET blocked=1 WHERE id=1")
```

- 全局锁一上，`reserve` 对买单和卖单都拒绝（`:655-657`）。
- 每次下单（`shared_execution.py:383`）、领养（`:426`）、读账户视图（`:667`）都会调用这次对账；锁住期间每次都会重新抛错。
- 代码里能清掉全局锁的只有 `void_lost_orders`（`shared_account.py:1767`），它是专门为"柜台丢了成交"设计的。
- 释放归属是惰性的：策略卖空后，这只证券仍然挂在原策略名下（数量 0），只有下一个买家来认领时才改主人（`_claim_on_first_buy`，`:592-616`）。用户 11-02 的决定是"卖到 0 且单子结清后自动释放"，现在的实现和这个决定不一致：对账仍然把这类证券当作"有主人"来核对。

**触发条件。** 任何一只有主人的证券，柜台数量和账本不一致，都会触发，例如：

- 用户手动买入某策略已经清仓的证券（实盘账本里有 10 只这样的证券，模拟账本有 44 只）；
- 用户手动交易某策略正在持有的证券；
- 模拟柜台隔夜丢成交；
- QMT 重新登录时持仓列表暂时不完整（推测，未验证）。

**后果。**
- 所有策略都不能下单，包括止损卖出。
- 账户视图 `GET /strategy-accounts/{id}` 对每个策略都返回 409。
- 委托、成交、事件、意图这几个读接口，以及 refresh 和撤单，不受影响。
- 解锁只能写临时脚本改库。688981 那次就是经用户批准、先备份后手工改成 UNASSIGNED 并清锁的（`docs/upgrade/qmt_python312_migration_20261025.md:82`）。

**证据。**
- L2 复现 D：policy 早已清仓的 601398 被手动买入 100 股后，etf_r5 卖出自己的 ETF 被拒，提示 `broker/strategy owned shares differ; manual reconciliation needed`，账本 `blocked=True`。
- L2 复现 E：此后 policy 和 etf_r5 读自己的账户视图都被拒。
- L3：实盘 policy 名下 10 只证券里有 9 只数量为 0；etf_test 有 1 只。

**为什么现有测试没发现。** S09 验证的是"会锁"（这一点是对的）。没有测试把"锁住其他策略的卖出和账户视图"当作问题，也没有正式的解锁路径。

**拟议修法（按改动量从小到大）。**
1. 发现不一致时，先隔 1–2 秒重读一次柜台持仓，再决定锁不锁，用来滤掉瞬时缺行。现在只有在送转扫描记录到新事件时才重读（`shared_execution.py:122-126`）。
2. 对"账本 0 股、没有未结意图、没有未到账送转"的证券，柜台多出来的股数直接转成 UNASSIGNED 并写审计，不上锁。这样实现就和用户"卖到 0 自动释放"的决定一致了。
3. 锁的范围缩小到这只证券和它所属的策略（新增一个策略级锁字段，`reserve` 时检查），其他策略照常交易。理由是：其他策略的现金是分开记的，全账户买入额度又总是不超过柜台真实可用现金，一个策略的库存异常不会让别的策略透支。注意 P1-7 是一个反例：数量总和对得上、但归属错了，这种情况对账根本发现不了，所以不能只靠对账来保证归属正确。
4. 新增一个正式解锁函数，要求：写明证据；把这只证券改成 UNASSIGNED（或改为指定主人）；事后每只有主人的证券都必须与柜台逐只相等才能解锁；写审计流水。用它替代手工改库。

**请评审核对。** 第 3 条"只锁主人策略"是否真的安全？有没有一种库存异常意味着别的策略的现金也错了（P0）？第 2 条会不会把策略自己"成交但还没入账"的股数误判为外部买入？现在的 `pending_by_code` 能否覆盖这种情况？

### 3.4 P1-4 实盘 8003 的资金上限和标的白名单已失效

**机制（L1）。**

- **标的白名单。** 11-02 起，`reserve` 允许第一个买家认领任何没人持有的沪深股票或 ETF（`_claim_on_first_buy`，`shared_account.py:592-616`）。`docs/upgrade/real_account_write_gateway.md:15` 写的保护"未登记标的下单被拒"已不成立。
- **资金上限。** 任何持有策略令牌的程序，都能调 `POST /strategy-accounts/{id}/holdings`（`api.py:307-313`），把 UNASSIGNED 的持仓整只领养到自己名下（`adopt_holding`，`shared_account.py:561-590`）。领养时现金不动，卖出后回款记进这个策略的现金。所谓"3 万上限"其实只是策略的初始会计现金，不是对可动用资金的限制。
- **不看写开关**（第二份评审 F1 补充）。领养接口只做普通策略鉴权，不检查 `TRADING_ENABLED` 和 `SHARED_ACCOUNT_ORDER_WRITES_ENABLED`，所以写开关关着的时候也能领养。
- **测试和实际账本不一致**（第二份评审 F1 补充）。保护测试 `tests/test_shared_execution_offline.py:730` 把 513300 预先设成 `blocked=1`，但实际实盘账本里它是 `blocked=0`。
- `docs/upgrade/real_account_write_gateway.md:7` 写的"513300 登记为 UNASSIGNED，网关永远不会卖它"，在有领养接口之后也不成立了：领养之后就能卖。

**现状（L3）。** 实盘账本里的 513300（用户自己的约 28 万）是 UNASSIGNED、未锁。policy 是 STOCK 策略，按 11-02 的规则可以持有 ETF；etf_test 是 ETF 策略。两者都能领养它。目前 513300 停牌，卖出会被涨跌停和停牌校验挡住；复牌后就能卖。

**后果。** 不需要用户单独确认，实盘可动用资金就可能从 3 万扩大到 30 万以上。触发它的可以是 Policy 页面的一次误操作（在手动模式下添加 513300 会自动调用领养），也可以是任何策略代码里的一个 bug。这和验收文档里"实盘通道受限使用：独立账本、白名单标的、policy 现金上限 3 万元……放量前需连续多日观察"（`docs/upgrade/production_acceptance_qmt2133_py312.md` 结论第 6 条）相矛盾。领养还会触发 P0-1。

**证据（L2，复现 F）。** 一个现金 3,000 的策略，用自己的令牌领养 10 万份 UNASSIGNED 持仓并卖出，现金变成 182,991。第二份评审另外复现了"两个写开关都为 False 时，普通 ETF 策略令牌领养返回 HTTP 200，之后卖出预留被接受"。

**拟议修法（需要用户决定规则）。** 8003 上可以：
- 关闭领养，或者改成单独的运维权限（与策略令牌分开）；
- 或者只允许领养白名单内的证券和数量；
- 或者把领养市值计入一个硬上限；
- 或者关闭"先买先得"，恢复只能买登记过的标的。

无论选哪种，都要同步更新 `real_account_write_gateway.md`。

**请评审核对。** 还有没有其他路径能让一个策略的现金或持仓超出它的初始分配？例如 `transfer`、`register_security`、分红入账（credit 模式）、`reassign_security`。

### 3.5 P1-5（已知限制）任一财务调用出错，所有策略停写，撤单也不能用

**机制（L1）。**

```python
# core_provider.py:106-111  _CoreClient.call
try:
    return super().call(method, p, account_id=account_id)
except BaseException:
    if financial:
        self._provider._armed = False      # 任何下单/撤单异常都关掉写授权
    raise
```

- 只有在 `_start_core_readonly`（`qmt_handler.py:850`）和 `_reconnect_core_readonly`（`:873`）里才会重新开写。心跳只是重算状态，不会重新开写（`:1202-1211`）。
- 写入关闭期间，撤单接口直接返回 503（`api.py:359-360`）。
- `PipeControl.call` 对核心任何 `ok=False` 的回复都抛错（`pipe_control.py:207-208`）。所以核心明确表示"根本没派发"的拒绝，比如请求在核心排队超过调用方截止时间被拒的 `RequestExpired`，也会被当作结果未知：意图记 `UNKNOWN`，并且关掉写授权。
- 核心自带 `get_request_outcome`，可以按请求号查到 `refused`（未派发）、`settled` 等状态（核心基线 `:11391-11412`），但网关从来没调用过它。

**已知情况。** 验收文档已列为已知限制："P0-2 写入被核心解除后只告警，不自动恢复"（`production_acceptance_qmt2133_py312.md` 结论第 4 条）。`scripts/write_ready_alert.py:6-9` 会在 3 分钟后发邮件；恢复靠人工重启网关，或者等 QMT 每日重启、换日。

**后果（对多策略的影响）。** 一个策略的一次超时，会让当天剩下的时间里所有策略都不能下单，也不能撤单。已经挂着的单可能继续成交，R5 调仓可能停在一半。

**拟议修法（需要用户决定）。**
1. 财务调用出错后，先用同一请求号查 `get_request_outcome`：结果是 `refused` 就记为 NOT_SUBMITTED，并且不关写授权；其他结果保持现在的处理。
2. 冷却 1–2 分钟后，如果连通检查、部署身份、事件管道都正常，就自动重建 provider 重新开写，同时照常发邮件。安全性和人工重启网关相同：未知单保留预留、不重发，核心在 10 分钟内还会对同一请求号去重。

**请评审核对。** 自动重新开写是否会漏掉人工重启前应做的核对？核心那一侧（E11 里观察到核心自己也会解除写授权）在重连后是否一定会恢复？

### 3.6 P1-6 整个账户没有任何持仓时，读账户、首次买入都被拒，最后一笔卖出的成交记不进账本

> 第二份评审 F3 首先列出。我第一轮读到了源码注释里对这个边界的说明，但没有把它列成问题。本人已独立复现（J1/J2）。

**机制（L1）。** `_check_broker_identity_and_positions` 用持仓行上的 `account_id` 来确认"读到的是这个账户"。持仓列表为空时，它一律当作"身份无法确认"处理：

```python
# shared_execution.py:113-115
rows = self.broker.get_positions()
if not isinstance(rows, list) or not rows:
    raise AccountBlocked("broker account identity unavailable from positions")
```

这个函数被下单（`:383`）、领养（`:426`）、refresh（`:470`、`:556`）、账户视图（`:667`）共同调用。源码注释（`:105-108`）承认：完全空仓的账户需要另一种经过核实的账户信息读取，但这个分支没有实现。

**触发条件。** 整个券商账户没有任何持仓，包括所有策略的持仓和手动持仓。现在两个账户都长期有持仓（实盘一直有 513300），所以还没触发；用户把实盘全部卖光、或者开一个纯现金的新账户时就会触发。

**后果。**
- 纯现金账户不能读账户视图，也不能下第一笔单。
- 卖掉账户里最后一只持仓后，refresh 在读取委托和成交之前就失败了：柜台实际成交了，账本却还是成交 0、状态 UNKNOWN。现金和持仓一直记不准，而且因为账户已经空了，之后的买单也全部被拒，形成死锁，直到账户里重新出现某只持仓。

**证据（L2）。**
- 复现 J1：纯现金账户，账户视图和首次买入都返回 `broker account identity unavailable from positions`，发出的委托数为 0。
- 复现 J2：卖出最后 100 股并成交后，refresh 返回同样的错误；账本里成交 0、状态 UNKNOWN。

**为什么现有测试没发现。** 离线测试的假柜台始终保留一只持仓（`tests/test_shared_execution_offline.py:33-41`），现场账户也一直有持仓。

**拟议修法。** 不要删掉账户身份检查，而是把"查询成功、结果为空"和"查询失败或身份不明"分开处理。持仓为空时，改用一个绑定了账户的证据来确认身份，例如 provider 在部署核对时已经验证过的账户（`PipeControl.bind_deployment` 校验了 `execution_authorization.account_id`），或者核心的 `query_account_infos`。需要补的测试：空仓账户能读账户、能下第一笔单；卖光最后一只后能正常结算；账户不符、查询失败时仍然拒绝。

### 3.7 P1-7 人工改归属不检查待到账送转，原主人应得的送股会记到新主人名下

> 第二份评审 F5 首先发现（对方评 P2）。本人已独立复现（K）。按本文的级别定义，跨策略错归属属于 P0 类后果，但只能经运维函数触发，所以定为 P1。

**机制（L1）。**

- `reassign_security` 只检查：这只证券已清空、没有被锁、没有未结委托（`shared_account.py:552-555`）。它**不检查**有没有待到账的送转。
- 自动认领路径 `_claim_on_first_buy` 反而有这个检查（`:606-611`），两个改归属的入口约束不一致。
- 送转股到账时，`_book_corporate_shares` 把股数直接加到这只证券**当前主人**的名下（`:1475-1481`），不核对事件的主人是谁。

**触发条件。** 运维在送转股到账之前，对一只证券调用 `reassign_security`。典型情形：A 在登记日持有，除权日或之后卖光，股份还没到账；运维把这只证券转给 B。

**后果。** 送转股到账后，自动记进 B 的持仓，而事件的主人仍然是 A：A 少了应得的股份，B 多了。账户总数量和柜台完全一致，所以普通的数量对账发现不了。

**证据（L2，复现 K）。** policy 登记日持有 600036 共 100 股，应得送股 100 股；policy 卖光后，`reassign_security` 把它转给 stock_b，被允许；送股到账后，stock_b 名下出现 100 股，而事件的主人是 policy。

**为什么现有测试没发现。** `test_claim_waits_for_bonus_shares_due_to_the_seller` 测的是自动认领被拒；`test_reassign_security_moves_only_an_empty_idle_security_within_its_asset_class` 没有包含公司行为。

**拟议修法。** `reassign_security` 复用自动认领路径里的待到账送转检查；`_book_corporate_shares` 入账前核对事件主人是否等于当前主人，不一致就单独锁住这只证券、把事件转成 MANUAL。

### 3.8 P2-1 撤单重试两头卡住

**情形 (a)（L1 + L2 复现 G）：撤单结果不确定之后，不能再撤。**

- 撤单调用抛出除 `CancelNotDispatched` 以外的异常（比如核心等满确认窗口仍未看到终态，返回 `TimeoutError`，见 `core_broker.py:131-139`）时，意图停在 `CANCEL_PENDING`（`shared_execution.py:636-639`）。
- 之后 refresh 看到单子仍在挂，也不会把状态改回去：`bind_child` 会保留 `CANCEL_PENDING`（`shared_account.py:863`）。
- 再次撤单要求状态是 `ACTIVE` 或 `UNKNOWN`（`:767-768`），所以会被拒。
- 结果是这笔还在挂的单当天无法通过网关撤掉，只能等它成交，或者收盘后人工 `expire_past_day_order`。在真实核心上，这种情况还会同时触发 P1-5。

复现 G：第一次撤单返回 `CANCEL_PENDING`；refresh 返回 `BROKER_ORDER_STILL_WORKING`；第二次撤单被拒，提示 `order cannot be canceled without a verified working identity`。

**情形 (b)（L1 + L2 复现 H）：撤单被拒后，10 分钟内的重撤到不了柜台。**

- 撤单被明确拒绝后，`record_cancel_rejection` 把意图改回 `ACTIVE`，账本的设计是允许"再查一次后重撤"（`shared_account.py:795-806`）。
- 但网关给核心的请求号由"账户 + 日期 + 方法 + 合同号"固定生成（`core_broker.py:76-79`、`:112-120`）。这是有意为之，`tests/test_core_broker.py:55-69` 专门断言它稳定。
- 核心对 `ORDER_METHODS`（包含 `cancel_order`，见核心基线 `:8581`）按 (账户, 请求号) 去重，保留 600 秒（`:11306-11331`）。重复请求不会派发，直接返回第一次的结果（`:11420-11433`）。
- 已部署的核心保留了这段逻辑：构建脚本只在去重之前插入了签名校验（`scripts/build_qmt_core.py:229-243`）。命名管道的请求同样走 `enqueue_payload` → `process_request`（核心基线 `:10897`、`:13165`）。
- 结果：10 分钟内的重撤不会到达柜台，策略收到的是第一次的"被拒"，以为柜台又拒了一次。

复现 H：对同一合同号连续撤两次，两次请求号完全相同（`core:54531f42ed2134ec...`）。

**为什么现有测试没发现。** 离线假柜台没有模拟核心的请求号去重；"不确定撤单后单子仍在挂"这条路径没有测试。C6 记录过"未派发"的情形，已用 `CancelNotDispatched` 修好，和这里是两回事。

**拟议修法。**
- 撤单请求号带上"第几次撤单"（记在账本里）。同一次撤单在传输层重传时，请求号仍然相同，所以防重复的作用不变。
- `CANCEL_PENDING` 状态下，如果 refresh 确认单子仍在挂，并且上一次撤单已经有结果（可以用 `get_request_outcome` 确认是 `settled`），就允许再撤一次。柜台对重复撤单会直接拒绝（错误码 251013），没有副作用。

**请评审核对。** 带序号的撤单请求号会不会在网关重启后被重用，从而撞上 10 分钟的去重窗口？

### 3.9 P2-2 没结的意图没有统一的恢复者，而且会放大 P1-1

**机制（L1）。**

- 收盘前没撤掉的单，比如 E11 复测时故意留的那笔（`production_acceptance_qmt2133_py312.md:69`："意图保持 ACTIVE、预留 674.52 不释放"），或者柜台断线留下的 `UNKNOWN`，第二天柜台都查不到原单了。refresh 一直返回 `NO_AUTHORITATIVE_ORDER`（`shared_execution.py:501-502`），这个意图就永远结不了。
- 当天的意图也一样：账本只在策略自己调用 refresh 时才前进。如果某个策略在下单后退出或崩溃、之后不再 refresh，它的意图就一直停着（第二份评审 F4）。
- 网关没有后台任务去统一 refresh 所有策略的未决意图。只能人工调用 `expire_past_day_order`（`shared_account.py:504`）或 `resolve_unsent`（`:730`）结案，而且都没有 HTTP 入口。
- `write_ready_alert.py` 的检查（`:63-84`）只看健康状态、写授权、全局锁和交易开关，不看这类意图。

**后果。** 它会一直占着预留、锁住这只证券，还会让 `has_pending_execution()` 一直为真，使 P1-1 需要的"全账户空闲"一直出现不了。第二份评审 F4 的复现说明，这会逐步吃光其他正常策略的买入额度。

**拟议修法。**
- 网关加一个只读的后台恢复任务：定期对所有策略的未决意图做一次和 refresh 相同的柜台核对，按现有的完整终态规则结算；始终无法确认的意图保留预留并告警。**不能靠超时自动释放。**
- 开盘前（或网关启动时）列出交易日早于今天、还没结的意图，发邮件提醒。要不要在满足 `expire_past_day_order` 条件时自动结案，由用户决定。
- 在这之前，接入约定里要写明：每个策略在退出或重启时必须把自己的意图 refresh 到结案。

### 3.10 P2-3 账本越用越慢

**机制（L1）。**

- 每个事务都以 `BEGIN IMMEDIATE` 开始，也就是拿写锁（`shared_account.py:141`）。每次还都执行建表语句和一次全表的 `INSERT OR IGNORE INTO fee_accounting … SELECT … FROM intents`（`:143-147`、`:286-288`）。
- 下单前读持仓和读现金时，乐观并发检查用的快照（`_observation_token`）每次都要读出全部意图（`:291-307`）。
- 策略事件流每推一个事件，每个订阅者都要开一次这样的事务来过滤（`api.py:900-904` → `owns_order_remark`，`shared_account.py:1886-1892`）。
- 除了主键和两个唯一约束，`intents` 表没有索引。

**证据（L2，`ledger_timing.py`；每个操作取 20 次平均）。**

| 意图条数 | 操作 | 模拟账本快照副本 | 合成账本（全部意图属于同一策略） |
|---|---|---|---|
| 2,658 | observation_token | 7.1 ms | 6.4 ms |
| 2,658 | view（账户视图的账本部分） | 2.4 ms | 3.1 ms |
| 2,658 | owns_order_remark（事件过滤） | 2.0 ms | 2.1 ms |
| 31,896 | observation_token | 180 ms | 143 ms |
| 31,896 | view | 31 ms | 314 ms |
| 31,896 | owns_order_remark | 30 ms | 119 ms |

快照副本是用 SQLite 备份接口从真实模拟账本只读复制到临时目录的，计时用的是按字母序第一个策略，用完已删除。合成账本模拟的是一个策略拥有大部分意图的情形，比如 Policy。

**后果。** 现在没有问题。按每天几十笔估算，一两年后下单路径会明显变慢，事件多时会出现锁等待。等锁超过 8 秒会抛 `sqlite3.OperationalError`，HTTP 返回 500，而不是干净的 NOT_SUBMITTED。调用方按"结果未知"处理是安全的，但会进入恢复流程。

**拟议修法。**
- 建表和补行只在启动时做一次；
- 快照改成 `control` 表里一个"每次写入加 1"的版本号；
- 只读方法用只读事务；
- 给 `intents(security, state)` 和 `intents(strategy_id, order_remark)` 加索引。

### 3.11 P3（小问题，按需处理）

- **P3-1 事件过滤不看日期**（第二份评审 F6，对方评 P2）。策略事件流按备注过滤，没有带日期（`api.py:875-885`、`shared_account.py:1886-1892`）。备注只在同一天内唯一（`:217`）。如果两个策略在不同日期用了同一个备注，后一天别人的委托事件会推给前一天用过这个备注的策略。我评 P3 的理由是：REST 入账还会核对意图、证券、方向和交易日，所以这只泄露信息、不会串账；现有 Policy 和 R5 的备注格式也不同。修法：按 (日期, 备注) 过滤，或者按已绑定的合同号过滤。
- **P3-2 账户级只读接口不要令牌。** `/positions`、`/orders`、`/trades`、`/assets`、`/corporate-actions`（`api.py:243-254`、`:364-390`、`:689-702`）都不需要令牌，任何本机程序都能看到所有策略的持仓和委托。写入隔离是强制的，读取隔离靠各策略自觉。网关默认只监听 127.0.0.1（`config.py:160`），风险限于本机。
- **P3-3 硬编码策略名。** refresh 里写死了 `strategy == "policy"`（`shared_execution.py:581`），这是手续费规则关闭时股票卖单的特例；其他股票策略走另一条路径。规则开着时不会触发。
- **P3-4 超时预算偏紧。** 下单接口的总超时是 `QMT_OPERATION_TIMEOUT`，默认 30 秒，8001 和 8003 都没改（`config.py:218`、`api.py:95-103`）。而一笔下单可能要花：发单闸排队最多 5 秒（`shared_execution.py:44`），当天第一单还要做分红扫描（`:109-110`），核心最长再等 20 秒（`core_provider.py:24`）。一旦超时，HTTP 返回 504，后台线程仍会继续发单。调用方按"结果未知"处理是安全的，但 Policy 会因此把这只股票锁进恢复流程。修法：给下单接口单独设 45 秒左右。
- **P3-5 refresh 只按备注匹配。** refresh 只按备注找柜台委托，不用已经绑定的合同号（`shared_execution.py:477-486`）。如果 QMT 重启后备注丢了，已绑定的单也会查不到。现有的重启测试（模拟 R05、实盘重启）显示备注都保留了，这里只记作残余风险。
- **P3-6 冲销不会通知策略。** `void_lost_orders` 冲销之后，被冲销的成交仍留在账本里作为历史（`shared_account.py:1714`），也仍会出现在策略的事件回放里（`accepted_events`，`:1102-1150`）。策略自己的库不会被纠正，需要人工同步。

---

## 4. 已核对、认为没有问题的部分（欢迎反驳，这里是找 P0 的重点）

注意：分红送转的权益推算不在这个清单里，它有 P0-1 和 P1-7 两个问题。

- **买单的额度净占用等于实际花费。**
  - 预留 = 数量 × 价格上限 + 费用上限（`shared_execution.py:363-371`、`shared_account.py:675`）。
  - 每笔成交从策略现金扣成交额，同时冲减意图的剩余预留（`:959-964`）。单笔成交额不得超过 数量 × 价格上限（`:923-924`），所以剩余预留不会变负。
  - 终态时 `close_native_execution` 先把"剩余预留 − 费用上限"退回 `headroom`，`_settle_fee` 再退回"费用上限 − 实际费用"。
  - 两步合计，`headroom` 的净占用 = 成交额 + 实际费用。零成交、部分成交、带费用延迟的路径，我都逐项推算过。
- **卖单只退回没成交的部分。** 卖单预留时先扣可卖数量（`:686-688`），成交减少持仓，终态时只退回没成交的部分（`:1170-1171`）。部成部撤只退一次，有单测 `tests/test_shared_sale_fee_reserve.py:51-60`。
- **防重复下单。**
  - (策略, request_id) 唯一，并且要求提交内容逐字段相同（`:641-653`）。
  - `claim_dispatch` 用条件更新抢占唯一一次发送（`:720-721`）。
  - 发送之后任何异常都只记 `UNKNOWN`（`shared_execution.py:410-419`）。
  - `submit` 的兜底只在状态还是 `PREPARED` 时才释放（`shared_account.py:351-366`）。
  - 核心那一侧还按备注派生的请求号做第二道去重。
- **成交入账。**
  - 按 (日期, 市场, 合同号, 成交号) 去重；重复成交的数量或金额一变就拒绝（`:927-929`）。
  - 超量成交、迟到成交（`:953-954`）、终态回退（`:884-885`）、56 状态与成交量不符（`:886-887`）都会被拒。
  - 委托和成交是分两次查询的，两次之间有时间差。这时会返回 `FRESH_ORDER_TRADE_MISMATCH` 或 `ORDER_TRADE_MISMATCH`，等下一次 refresh（`shared_execution.py:541-552`），不会少记或多记。
- **结案前必须与柜台持仓一致。** 终态结案前要求柜台持仓等于账本持仓，否则返回 `BROKER_POSITION_PENDING`（`:556-562`），不会在柜台持仓还没更新时就提前释放。
- **跨策略鉴权。**
  - 令牌用 `hmac.compare_digest` 比较，并要求每个策略的令牌不同（`config.py:205-212`）。
  - 读别人的单返回 404（`api.py:302-303`）；刷新或撤别人的单返回 409（`shared_execution.py:462-463`、`:605-606`）。
  - 一只证券同一时刻只有一个主人；认领失败时整个事务回滚。
- **核心签名。** HMAC 覆盖方法、账户、启动会话、参数、随机数、过期时间；随机数只能消费一次；读请求带签名会被拒（`pipe_auth.py:156-195`、`scripts/build_qmt_core.py` 的 `_core_validate`）。
- **发单前的拦截。** 收盘集合竞价窗口、柜台在线闸、买单整手和科创板 200 股、单笔 100 万股以上拒单、涨跌停带和停牌校验，都在预留之前拦住，拒绝都是干净的 NOT_SUBMITTED。
- **并发观察。** 乐观快照在柜台读取前后比对账本，有变化就重试，最多 6 次（`shared_execution.py:130-140`）。空闲时 refresh 不会改动快照涉及的字段，所以不会无谓地让下单失败。
- **策略间现金划拨。** `transfer` 在同一事务里一减一加、可重复调用；任一方有未决委托或未定费用时拒绝（`shared_account.py:1795-1818`）。

---

## 5. 新策略接入前要知道的约束（不是缺陷）

1. **一只证券只能有一笔未结单。** 同一证券同一时刻只属于一个策略，而且只能有一笔没结的单；已经结了的买单后面可以接卖单（`shared_account.py:668-672`）。网格双边挂单、把大单拆成多笔同时挂都做不了。
2. **先买先得。** 小微盘多因子等新策略如果和 Policy、R5 的池子重叠，后到的会被拒，钱空着。回测要么模拟这条规则，要么保证池子不重叠，否则实盘会系统性地偏离回测。
3. **必须主动刷新，包括退出时。** 推送事件只是提示，账本只有在策略调用 refresh 时才往前走。每个策略都要对自己的每个意图一直刷新到结案；退出或重启时也要先刷新完。否则预留一直占着，还会放大 P1-1（见 P2-2）。
4. **按返回码处理。**
   - 409 加 `NOT_SUBMITTED` 是干净失败，包括"gateway busy"，可以换新的 request_id 重试。
   - 504、5xx、超时一律用原来的 request_id 查回结果，绝不换号重发。
5. **备注唯一，长度要核实。** 委托备注当天必须全账户唯一，建议带上策略前缀；跨日也尽量不要重复（P3-1）。网关允许 128 个字符，但 QMT 实际能保存多长没有核实（Policy 代码注释提到有长度限制）。备注被截断的话，refresh 会永远找不到这笔单。新策略上线前用一笔小单核对一次。
6. **控制并发。** 同时最多发 3 笔，或者顺序发。
7. **收盘时段。** 14:57 之后不接新单，14:57–15:00 不接撤单。收盘前没撤掉的单会留到第二天，需要人工结案（见 P2-2）。
8. **别手动交易策略名下的证券。** 包括已经清仓的（见 P1-3）。手动交易前先查一下 `instruments` 表。

---

## 6. 复现方法

运行环境：Windows，仓库自带的 `.venv`。WSL 下需要一个装了 pydantic 和 aiohttp 的 Python。

```bat
cd D:\src\qmt_gate
.venv\Scripts\python.exe docs\analysis\multi_strategy_review_20261105\repro_scenarios.py
.venv\Scripts\python.exe docs\analysis\multi_strategy_review_20261105\ledger_timing.py
.venv\Scripts\python.exe docs\analysis\multi_strategy_review_20261105\ledger_timing.py --snapshot data\shared_account.sqlite3
```

- `fake_counter.py`：假柜台。买单挂单时冻结本金，卖出成交后回款立即可用。用固定的当日 10:00 时钟，避开收盘窗口的规则。脚本会把交易开关相关的环境变量强制设为关闭。
- `repro_scenarios.py`：场景 A–K。I、J、K 对应第二份评审首先发现的 F2、F3、F5，由本人独立重写。全部复现时退出码为 0。
- `ledger_timing.py`：默认用合成账本，不碰任何真实文件。`--snapshot` 会用 SQLite 备份接口只读复制一个真实账本到临时目录，测完就删掉。
- 安全性：只用临时库，不导入 QMT，不开命名管道，不访问网络，不读 `.env`。
- 第二份评审另有一套复现脚本 `data/review_20261105/reproduce_review.py`，结果在同目录的 `reproduction_results.json`。
- 基线测试：同一基线上运行 `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests`，983 项全部通过（2026-11-05）。这说明复现到的问题都落在现有测试没有覆盖的组合上，而不是现有测试本身有错。

2026-11-05 实际输出：

```
[REPRODUCED] P1-1 A: another strategy's resting order blocks reuse of sale proceeds
    etf_r5 available 40995, counter free cash 50615.0; etf_r5 buy 36,000 -> strategy or global broker cash insufficient
[REPRODUCED] P1-1 B: control - nothing else in flight, the same buy is sent
    etf_r5 available 40995, counter free cash 50995.0; buy -> UNKNOWN
[REPRODUCED] P1-2 C: one hand-placed working order, ledger idle -> every strategy's new order (even a sell) is refused
    etf_r5 sell -> broker has unknown/working external order; cash cannot be rebased
[REPRODUCED] P1-3 D: a hand buy of a security policy sold out earlier locks the whole ledger
    etf_r5 sell of its own ETF -> broker/strategy owned shares differ; manual reconciliation needed; ledger blocked = True
[REPRODUCED] P1-3 E: while locked, no strategy can even read its own account view
    policy: refused (broker/strategy owned shares differ; manual reconciliation needed); etf_r5: refused (...)
[REPRODUCED] P1-4 F: adoption + sale lifts a capped strategy's cash far above its cap
    policy cash 3000 -> adopted True -> after sale 182991
[REPRODUCED] P2-1 G: after an uncertain cancel the still-working order can never be cancelled again that day
    first cancel -> CANCEL_PENDING; refresh -> BROKER_ORDER_STILL_WORKING; second cancel -> refused (order cannot be canceled without a verified working identity)
[REPRODUCED] P2-1 H: a retried cancel reuses the first cancel's request id (the core dedups ORDER_METHODS by it for 600 s)
    request ids: core:54531f42ed2134ec... x2
[REPRODUCED] P0-1 I: an adopted ex-date purchase is credited a dividend it never earned (credit mode)
    record-date shares really 0; ledger inferred 1000; cash 10000 -> 11000 (CREDITED)
[REPRODUCED] P1-6 J1: an all-cash account can neither read nor place its first order
    account view -> broker account identity unavailable from positions; first buy -> broker account identity unavailable from positions; orders sent 0
[REPRODUCED] P1-6 J2: after the last position is sold, refresh fails and the real fill is never booked
    counter filled 100; refresh -> broker account identity unavailable from positions; ledger filled 0, state UNKNOWN
[REPRODUCED] P1-7 K: after a reassign, policy's bonus shares are booked to stock_b
    bonus entitlement owner policy; reassign allowed True; stock_b now holds 100 of 600036

12/12 scenarios reproduced as described
```

---

## 7. 局限和没有覆盖的部分

- **没有现场证据。** 所有问题都没有在模拟或实盘上验证过，生产中的实际触发频率未知。
- **P2-1 (b) 的依据是源码。** 结论来自核心基线和构建脚本，没有在运行中的核心上验证去重确实生效。不要打开已部署的核心文本来核对，构建时把控制密钥嵌进了文本（`scripts/build_qmt_core.py` 的 `_patch_rpc`）；请用基线文件加构建脚本核对。
- **两个推测未验证。** QMT 实际能保存的委托备注长度；QMT 重新登录时持仓列表会不会暂时不完整（P1-3 修法第 1 条的前提）。
- **P0-1 只复现了"除息日买入后领养"这一种情形。** "登记日前就持有、之后才领养"这种情形是从代码推出来的，没有单独复现。
- **部分成交仍只有离线覆盖。** R04（部分成交）在共享账本下仍然只有离线单测，和已有结论相同。
- **没有在运行进程上核对代码版本。** 结论针对仓库当前源码；没有逐模块确认 8001/8003 运行中的进程与 `4ed6bc7` 一致。

---

## 8. 给交叉评审模型的说明（可直接粘贴）

> 你是第三评审人。请独立核对这份评审，不要默认它是对的。
>
> **材料**：
> - 本文；
> - 第二份评审 `docs/analysis/shared_account_code_review_20261105.md`；
> - 仓库 `D:\src\qmt_gate`（WSL 路径 `/mnt/d/src/qmt_gate`），基线提交 `4ed6bc7`；
> - 复现脚本在 `docs/analysis/multi_strategy_review_20261105/` 和 `data/review_20261105/`。
>
> **硬性规则**：
> - 不下任何模拟或实盘委托，不调用 8001/8003 的写接口。
> - 不修改任何账本（`data/**/*.sqlite3`）、配置或代码。
> - 不读 `.env`、策略令牌、控制密钥（例如 `data/real_rw/*.txt`），也不读 `runtime/service/*.env` 里的 TOKEN/KEY 行。
> - 不打开已部署的核心文本（里面嵌有控制密钥），只看 `core/QMT_CORE_BASE_071_settle15.py` 和 `scripts/build_qmt_core.py`。
>
> **任务**：
> 1. 逐条核对第 3 节：机制是否如所述（写出你自己看到的代码行）、触发条件是否现实、级别是否合适、拟议修法是否安全（请找反例）。结论只用三种："确认""部分确认（说明哪里不对）""否定（给出反证）"。
> 2. 运行 `repro_scenarios.py`，确认 12/12。如果你认为假柜台在某一点上和真实柜台行为不符，指出是哪一点、会不会改变结论。
> 3. 重点核对第 4 节"认为没问题"的部分，尝试找出能导致算错钱、超卖、重复下单或跨策略串账的反例。这是最重要的 P0 搜索。分红送转、领养、改归属这些 11-02 以后才加的入口，和旧功能的组合最值得找。
> 4. 只收敛实质问题：P0（算错钱或持仓、重复下单、跨策略串账）和 P1（所有策略停摆、挡住减仓、绕过实盘限额）。风格、命名、文档措辞类的问题不要提。
> 5. 不要重新讨论用户已经做出的决定：一证券一主人、空仓先买先得、手续费按固定规则入账、14:57 之后不收新单。可以指出这些决定带来的后果。
> 6. 区分证据等级：代码推断、离线复现、现场证据。没有现场证据就不要写成"已证实"。
>
> **输出格式**：
> - 先给一张表：编号、你的结论、你看到的证据（文件:行）、你建议的级别、对拟议修法的意见。
> - 再列出你新发现的问题，格式相同，附代码行和复现思路。
> - 最后单独回答四个问题：
>   (a) P1-3 第 3 条"只锁主人策略"是否安全；
>   (b) P1-1 的修法有没有透支路径；
>   (c) 两份评审的级别分歧（P0-1 本文 P0 / 对方 P1；P1-7 本文 P1 / 对方 P2；P3-1 本文 P3 / 对方 P2）你站哪一边，理由是什么；
>   (d) P0-1 的修法能否同时覆盖"登记日前就持有、之后才领养"的情形。

---

## 9. 与第二份评审的对照

第二份评审：`docs/analysis/shared_account_code_review_20261105.md`，另一个模型同日完成；它的复现脚本和结果在 `data/review_20261105/`。

| 对方编号 | 对方级别 | 本文编号 | 本文级别 | 核对结论 |
|---|---|---|---|---|
| F1 普通策略令牌可以接管人工持仓 | P1 | P1-4 | P1 | 一致。对方补充了"领养不看交易写开关"和"保护测试把 513300 设成 blocked=1，与实际账本不符"两点，已并入。 |
| F2 接管后分红多记 | P1 | P0-1 | P0 | 我第一轮漏掉，已独立复现（I）。级别差异来自定义：本文把"普通用户操作就能记错钱"定为 P0。 |
| F3 整个账户空仓时卡死 | P1 | P1-6 | P1 | 一致。我第一轮读到了源码注释，但没有列成问题；已独立复现（J1/J2）。 |
| F4 策略不 refresh 会耗尽别人的额度 | P2 | P1-1 + P2-2 | P1 / P2 | 同一个"卖出回款不回补额度"的机制，对方用"遗留意图 + 另一策略反复买卖"做了独立复现。修法互补：本文改额度回补，对方补统一恢复任务。 |
| F5 reassign 漏查待到账送转 | P2 | P1-7 | P1 | 我第一轮漏掉，已独立复现（K）。跨策略错归属在本文定义里是 P0 类后果，但只能经运维函数触发，所以定 P1。 |
| F6 跨日复用备注会串事件 | P2 | P3-1 | P3 | 机制一致。级别分歧：本文认为 REST 入账不受影响，只泄露信息。 |
| — | — | P1-2、P1-3、P1-5、P2-1、P2-3、P3-2～P3-6 | | 对方报告没有提到。其中 P1-5 是已知限制。 |

对方报告还记录了：它重跑了 692 项相关离线测试，全部通过（376 + 316 项）；另外它把 10-29 主体验收与 11-02 新入口之间的时间差作为解释，这一点本文第 0 节已采纳。

---

## 附录 A：关键代码位置

| 主题 | 位置 |
|---|---|
| 事务、写锁、每次事务都执行的建表和补行 | `src/qmt_bridge/app/services/shared_account.py:129-154`、`:278-288` |
| 乐观快照 | `shared_account.py:291-307` |
| 预留（含认领、同证券在途检查、两层额度） | `shared_account.py:618-697`；认领 `:592-616` |
| 领养手动持仓 | `shared_account.py:561-590`；路由 `src/qmt_bridge/app/routers/api.py:307-313`；协调器 `src/qmt_bridge/app/services/shared_execution.py:424-429` |
| 人工改归属 | `shared_account.py:535-559` |
| 撤单状态 | `shared_account.py:757-842`；协调器 `shared_execution.py:602-649` |
| 成交入账 | `shared_account.py:900-965`、`:1027-1070` |
| 卖单终态、结算、费用 | `shared_account.py:1152-1277` |
| 柜台现金观察 / 额度重置 | `shared_account.py:1378-1399`；`shared_execution.py:142-161` |
| 持仓对账和全局锁 | `shared_account.py:1401-1454`；唯一清全局锁的地方 `:1767` |
| 送转股自动入账 | `shared_account.py:1456-1490` |
| 分红送转登记日权益推算 | `shared_account.py:1508-1598`；推算 `:1546-1564` |
| 账户身份确认（空持仓即拒绝） | `shared_execution.py:102-128` |
| 下单主流程 | `shared_execution.py:275-422` |
| refresh | `shared_execution.py:454-600` |
| 账户视图（会触发对账） | `shared_execution.py:651-695` |
| 财务调用出错即停写 | `src/qmt_bridge/core_provider.py:106-111`；重新开写 `src/qmt_bridge/app/services/qmt_handler.py:711-726`、`:850`、`:873` |
| 财务请求号 | `src/qmt_bridge/core_broker.py:76-79`、`:100-125` |
| 核心请求去重 | `core/QMT_CORE_BASE_071_settle15.py:8581`、`:11306-11331`、`:11414-11433`；构建补丁 `scripts/build_qmt_core.py:229-243` |
| 策略事件流过滤 | `api.py:875-922` |
| 写入告警 | `scripts/write_ready_alert.py:63-84` |

---

## 10. 复审之后的修复记录（2026-11-05）

复审文件：`docs/analysis/shared_account_cross_review_20261105.md`。复审的结论如下：
- 确认了本文的大部分问题。
- 新发现了 N1（卖单回款先变为可用、红利税后扣）和 N2（已冲销的成交仍参与分红倒推）。
- 否定了两条拟议修法：R1，清仓后柜台出现股数就自动转 UNASSIGNED，迟到的送股会被当成手动买入；R2，看到核心 `settled` 就允许重撤，`settled` 只表示 RPC 有了回复。

用户的决定：只修严重问题，小问题不改，不加复杂的校验机制。

### 10.1 已修复

| 编号 | 改了什么 | 位置 | 回归测试（`tests/test_shared_review_fixes.py`，另有两个旧测试文件的改动） |
|---|---|---|---|
| N1 | 卖单结束时，扣红利税和"回款变为可用"放进同一个事务 | `shared_account.py` `close_sell_execution`；`_book_dividend_tax` 改为返回本次扣了多少 | `test_an_order_slipping_in_right_after_a_sale_closes_cannot_spend_its_dividend_tax` |
| P1-1 | 在同一个事务里，把"成交额 − 费用上限 − 红利税"加回全账户额度。下一次读柜台现金时，仍会被压回柜台实际可用数 | 同上 | `test_sale_proceeds_refill_headroom_while_another_strategy_has_a_resting_order` |
| P1-2 | 账本空闲时，遇到格式正常的外部挂单，只做保守观察（不抬高额度），不再拒单。委托查询失败或格式异常时仍然拒绝（复审 R4） | `shared_execution.py` `_observe_broker_cash` | `test_shared_execution_offline.py` 两个用例；`test_shared_sale_fee_reserve.py` 一个旧断言改为新行为 |
| P0-1 | 登记日当天或之后有手动持仓被领养进来的证券，分红事件改为 MANUAL，不自动入账，由用户决定。"当天"这条边界是 `d151e76` 补上的 | `shared_account.py` `record_corporate_action` | `test_shares_adopted_after_the_record_date_send_the_dividend_to_a_human`、`test_shares_adopted_on_the_record_date_itself_also_go_to_a_human`；对照 `test_shares_adopted_before_the_record_date_keep_the_automatic_dividend` |
| N2 | 倒推登记日持股、计算红利税时，排除已被 `void_lost_orders` 冲销的成交 | `record_corporate_action`、`corporate_actions.dividend_tax_cents` | `test_a_voided_sale_does_not_count_when_working_back_the_record_date_holding` |
| P1-4 | 只有 `SHARED_ACCOUNT_ADOPTERS` 里的策略能领养手动持仓，默认只有 `policy`，现有部署不用改配置；其他策略的令牌会被拒 | `config.py`、`shared_execution.py` `adopt_holding` | `test_only_listed_strategies_may_adopt_hand_bought_holdings` |
| P1-6 | 持仓列表为空时，只要服务自报的账户就是本账本的账户，就当作纯现金账户处理。服务的账户由 core 部署核对过，持仓行上的账户号本来也只是 SDK 回填的这个账户。对账时如果账本还持有股份，空列表会被拒绝（可重试），但不锁账 | `shared_execution.py` `_check_broker_identity_and_positions` | 4 个空账户用例，含"别的账户仍拒绝"的对照 |
| P1-7 | `reassign_security` 检查待到账的送转股。送转股自动入账前，先核对事件主人和当前主人是否一致，不一致时只锁住这一只证券并写明原因 | `shared_account.py` `reassign_security`、`_book_corporate_shares`；两个入口共用 `_bonus_shares_due` | `test_reassign_waits_for_bonus_shares_due_to_the_current_owner`、`test_bonus_shares_are_not_booked_to_an_owner_who_was_not_entitled` |

改动集中在 4 个源文件，大约 70 行，没有新表、没有新服务，只新增了一个配置项。

### 10.2 按复审意见和用户决定，这次不改

| 编号 | 处理 |
|---|---|
| P1-3 全局锁 | 保持现状。复审 R1 的反例说明，迟到的送股和手动买入从外面看一模一样；原因不明时，全局锁有保护价值。继续按"不在策略名下的证券上手动交易"来运营。 |
| P1-4 恢复 3 万上限、登记白名单 | 不恢复。"先买先得"是用户确认过的新规则，初始资金本来就不是永久上限；这次只修未授权的领养通道。 |
| P1-5 停写后自动重新开写 | 保持邮件告警 + 人工重启。 |
| P2-1 撤单重试 | 暂不改。"被拒后用新的尝试身份重撤"留待排期；"结果不确定时不自动重撤"本来就是保护（复审 R2）。 |
| P2-2 遗留意图 | 继续按需 refresh、人工结案。 |
| P2-3 性能 | 当前只要几毫秒，暂不改。 |
| P3-1～P3-6 | 小问题，暂不改。 |

### 10.3 验证

- 全量离线测试 998 项全部通过，退出码 0。这 998 项 = 原有的 983 项 + 新增的 12 项 + 外部挂单的 3 个参数化用例；其中原有的 3 条断言按新行为改写了。`d151e76` 补上登记日当天的边界、新增第 13 个测试后，全量 999 项通过。
- 把新增的 12 个回归测试放到修复前的代码（`4ed6bc7`）上跑：10 个失败，2 个通过。通过的 2 个是保护性对照，修复前后都应该通过：别的账户返回空持仓仍然拒绝；登记日前领养的持仓，分红照常自动入账。
- 复现脚本在修复后的代码上：A、C、I、J1、J2、K 不再复现；B 是对照；D、E、F、G、H 按 10.2 保持不变。
- 没有任何现场验证。8001 和 8003 要重启网关才会加载这些改动，不需要改配置文件。改动已在本地提交，没有推送；修复说明见 `docs/analysis/multi-strategy-gateway-fixes-20261105.md`。

### 10.4 剩余事项（需要用户决定）

- 实盘的 513300（UNASSIGNED，约 28 万）现在只能由 `policy` 领养，也就是通过 Policy 页面。如果想彻底禁止领养它，需要把实盘账本里它的 `blocked` 设为 1。这属于改账本，需要用户同意后才能做。
- 修复后，可能出现新的 MANUAL 分红事件，备注是"登记日之后有手动持仓被领养进来"。它会和其他 MANUAL 事件一样发邮件，由用户决定这笔权益归谁。
- 已冲销的卖单如果当初扣过红利税，冲销时不会退回这笔税。冲销只在模拟柜台丢成交时才会用到，这次没改。
