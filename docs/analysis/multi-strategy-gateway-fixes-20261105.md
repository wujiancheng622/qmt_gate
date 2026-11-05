# qmt_gate 多策略共享账户：11-05 修复说明（供复核）

- 日期：2026-11-05。作者：Claude（Opus 5.5）。
- 代码：分支 `upgrade/xtquant-big-convert-0.3.53-final`，共两个提交：
  - 基线 `4ed6bc7`：评审时的代码。
  - `e03cd21`：首批 8 项修复。
  - `d151e76`：自查后补的一处边界（见 3.3）。
  - 全部代码改动：`git diff 4ed6bc7 d151e76 -- src tests`。只在本地提交，没有推送。
  - 第二轮复核（Codex）之后又调整了两处，见 3.8。
- 问题来源。编号沿用各文档里的写法，下文不再重复解释：
  - 我的评审 `docs/analysis/multi-strategy-gateway-review-20261105.md`：P0-1、P1-x、P2-x、P3-x，以及复现场景 A–K。第 3 节是原始分析。
  - 另一个模型的第一轮评审 `docs/analysis/shared_account_code_review_20261105.md`：F2、F3、F5。
  - 复审 `docs/analysis/shared_account_cross_review_20261105.md`：N1、N2、R1–R4。第 6 节划定了首批修复范围。
- 证据层：只有代码、离线测试和离线复现（临时账本 + 假柜台）。**没有任何模拟柜台或实盘的现场验证；8001、8003 也还没重启，修复尚未加载。**

---

## 0. 结论

- 复审第 6 节划定的首批 5 类问题，都按复审给的"最小修正方向"改了。具体是 8 项：N1、P1-1、P1-2、P0-1、N2、P1-4、P1-6、P1-7。另外修了一处我自查发现的边界：登记日当天的领养。
- 改动规模：4 个源文件，增 82 行、删 24 行（含注释）。没有新表，没有数据迁移，没有新服务。新增一个配置项 `SHARED_ACCOUNT_ADOPTERS`，默认值 `policy` 就是现在唯一的用法，所以部署不用改配置。
- 验证：全量离线测试 999 项通过。新增 13 个回归测试，其中 11 个放到修复前的代码上会失败；另外 2 个是对照，修复前后都通过。
- 复审建议暂缓的项，以及 P2、P3 小问题，都没有动（第 6 节）。
- 第二轮复核：Codex 提的两条都成立，已经按 3.8 调整。一条是 MANUAL 分红仍会扣红利税，另一条是柜台没回执的买单，它的钱会被再用一次。Codex 给的两个候选改法没有采用，理由也写在 3.8。
- **请复核两件事：这些改动有没有堵住原问题；有没有引入新的严重问题。** 判断标准和输出格式见第 7 节。

---

## 1. 背景：读懂改动需要的最少知识

- **账户与账本。** 一个 QMT 资金账户由多个策略共用：模拟 8001 上有 policy 等；实盘 8003 上有 policy 和 etf_test。网关用一个 SQLite 账本给每个策略记现金、持仓和委托，金额一律是整数分。8002 是只读行情服务，启动时强制关闭共享账户模式（`config.py:123-125`），不受这次改动影响。
- **两层资金闸。**
  - 每笔买单先过策略自己的可用资金（`reserve`），再过全账户额度 `control.headroom`。
  - 额度只在两个条件同时满足时，才按柜台可用现金重置：账本没有未结委托，柜台也没有工作中的委托。
  - 其他时候，每次下单前都读一次柜台现金，额度取 `min(额度, 柜台可用)`，只降不升。代码见 `shared_execution.py:157-180` 和 `shared_account.py:1396`。
- **委托状态与 refresh。**
  - 状态依次是：PREPARED → DISPATCHING → UNKNOWN/ACTIVE → CANCEL_PENDING → SELL_SETTLEMENT_PENDING（卖单已到终态、费用待结）→ DONE。
  - `refresh`（`shared_execution.py:476`）按备注去柜台匹配委托和成交。
  - refresh 不持有下单闸 `_SUBMIT_GATE`，所以别的策略的下单可以插在 refresh 的两个事务之间。
- **卖出回款的时序。**
  - 成交时，成交额就已经记进策略现金（`shared_account.py:966`）。
  - 但卖单到终态之前，这笔钱被 `_unsettled_sale_proceeds`（`:392`）扣掉，不能花。
  - `close_sell_execution`（`:1159`）把卖单转为 SELL_SETTLEMENT_PENDING 之后，回款才变为可用，只保留一份费用预算（`_terminal_fee_reserve`，`:406`）。
- **归属规则。** 一只证券只有一个主人。
  - 空仓时谁先买归谁，这是用户 11-02 的决定，见 `_claim_on_first_buy`（`:601`）。
  - 用户手动买的持仓记为 UNASSIGNED，可以通过 Policy 页面"领养"给策略。入口是 `adopt_holding`（`shared_execution.py:443` → `shared_account.py:563`），凭证号为 `adopt:<证券>:<纳秒>`。
  - 运维可以用 `reassign_security`（`:535`）改主人，前提是数量为 0。
- **分红送转。**
  - 扫描到除权事件时，`record_corporate_action`（`:1529`）倒推登记日持股：当前数量 − 登记日之后的净成交 − 之后已入账的送股。
  - 推不准的事件记为 MANUAL，发邮件给用户处理，不动钱。
  - 现金分红：实盘用 credit 模式，直接记进策略现金；模拟用 receivable 模式，等确认到账后再记。
  - 卖出时，按持有期估算差别化红利税，从策略现金扣掉（`_book_dividend_tax`，`:1296`，凭证号 `div-tax:<委托>`）。
  - 送股在持仓对账时自动入账（`_book_corporate_shares`，`:1475`）。
- **冲销。** 模拟柜台丢成交时，运维用 `void_lost_orders`（`:1739`）反向修正现金和数量。原成交保留作审计，凭证号 `void-lost:<委托>`。

---

## 2. 修复总表

以下行号都以 `d151e76` 为准。表中省略 `src/qmt_bridge/app/services/` 前缀，测试也只写函数名，均在 `tests/test_shared_review_fixes.py` 里（另有注明的除外）。

| 编号（来源） | 原问题 | 修法 | 代码 | 回归测试 |
|---|---|---|---|---|
| N1（复审） | 回款变为可用之后，红利税要到另一个事务才扣；插进来的买单能把税花掉，复现中策略现金变成 −162.04 元 | 卖单到终态的同一个事务里扣税 | `shared_account.py:1180-1189`，`_book_dividend_tax` 改为返回本次扣了多少 | `..._cannot_spend_its_dividend_tax` |
| P1-1（我的 3.1） | 别的策略只要有一笔挂单，卖出回款就不能再用于买入 | 同一个事务里，把 成交额 − 费用上限 − 税 加回额度 | 同上 | `test_sale_proceeds_refill_headroom_while_another_strategy_has_a_resting_order` |
| P1-2（我的 3.2，R4） | 账本空闲时，柜台上一笔外部挂单会挡住所有策略的所有新单 | 委托表能读、只是有工作中的单时，只做只降不升的观察；读不了或格式异常时仍拒绝 | `shared_execution.py:171-180` | `test_shared_execution_offline.py` 两个用例 |
| P0-1（我的 3.0，F2） | 登记日之后才领养进来的手动持仓，被算进登记日持股，分红记给了策略 | 有登记日当天或之后的领养凭证时，事件记为 MANUAL | `shared_account.py:1580-1586` | 3 个，见 3.3 |
| N2（复审） | 已冲销的成交仍参与分红倒推和红利税计算 | 两处查询都排除有 `void-lost:` 凭证的委托 | `shared_account.py:1568-1572`，`corporate_actions.py:128-132` | `test_a_voided_sale_does_not_count_...` |
| P1-4（我的 3.4） | 任何策略的令牌都能领养手动持仓 | 只有 `SHARED_ACCOUNT_ADOPTERS` 里的策略能领养，默认 `policy` | `config.py:198-201`，`shared_execution.py:77-82, 445-447` | `test_only_listed_strategies_may_adopt_hand_bought_holdings` |
| P1-6（我的 3.6，F3） | 持仓列表为空时一律按"身份不明"拒绝：纯现金账户下不了第一笔单，卖光最后一只后结不了单 | 服务自己的账户号就是本账本的账户时，接受空列表；账本还有策略持股时拒绝，可重试，不锁账 | `shared_execution.py:126-130` | 4 个，见 3.6 |
| P1-7（我的 3.7，F5） | 改归属时不看待到账的送转股，送股记到了新主人名下 | 有待到账送转时拒绝改归属；送股自动入账前核对主人 | `shared_account.py:556, 595, 1494` | 2 个，见 3.7 |
| 二-1（第二轮复核） | 策略没拿到的分红（领养前的、归用户的、确认未发放的）卖出时仍扣红利税 | 这三类分红不计入红利税所得 | `corporate_actions.py` 的 `dividend_tax_cents` | 6 个，见 3.8 |
| 二-2（第二轮复核） | 柜台没回执的买单没冻结资金，保守观察把额度压到柜台现金后，它的钱能被第二笔买单再用一次 | 准入时从柜台可用现金里扣掉这类买单的预留 | `shared_account.py` 的 `reserve` | 4 个，见 3.8 |

---

## 3. 逐项说明

### 3.1 N1 + P1-1：卖单到终态的同一个事务里，扣税并回补额度

**原问题**

- **N1**（复审第 2 节）：回款在 `close_sell_execution` 的事务里变为可用。红利税却要等后面 `close_native_execution` 或 `settle` 的另一个事务才扣。这两个事务之间插进来的买单，可以把这笔税花掉。复审用确定性交错复现：A 策略最后现金 −162.04 元，全局锁也没有触发。
- **P1-1**（我的评审 3.1）：全账户额度只在完全空闲时才重置。只要别的策略有一笔挂单，卖出回款就不能再用于买入，正常调仓被挡住。

**改法**（`shared_account.py:1180-1189`）

在 `close_sell_execution` 的同一个事务里，状态改成 SELL_SETTLEMENT_PENDING 之后，做两件事：

1. `tax = self._book_dividend_tax(db, intent)`：扣掉这笔卖单应扣的红利税。函数改为返回本次扣了多少分；没有税或者已经扣过，就返回 0。
2. `headroom += max(0, 成交额 − 费用上限 − tax)`。

`close_native_execution`（`:1246`）和 `_settle_fee`（`:1292`）里原有的扣税调用都还在。它们靠凭证号 `div-tax:<委托>` 保证幂等，不会重复扣。测试 `test_corporate_actions_offline.py::test_sell_close_books_tax_once_and_etf_is_exempt` 覆盖了这一点。

**对照复审 R3 列出的前提**

| R3 的要求 | 现在的实现 |
|---|---|
| 完整终态、成交一致才回补 | 沿用 `close_sell_execution` 原有的检查（`:1167-1176`）：所有子委托都是终态，成交数等于柜台报的成交数，否则抛错，不回补 |
| 同一事务里只加一次 | 状态已经是 SELL_SETTLEMENT_PENDING 或 DONE 时，直接返回 False（`:1165`），不会第二次回补 |
| 费用和红利税在资金可用之前扣掉或留出 | 税在同一个事务里扣。费用预算照旧由 `_terminal_fee_reserve` 在策略层留出；回补额度时也先减掉了费用上限 |
| 之后照旧检查新鲜的柜台现金、乐观观察版本和策略预算 | 没改。每次 `reserve` 之前都会读柜台现金并取 min（`shared_execution.py:415`）；观察版本（token）和策略可用资金的检查不变 |
| UNKNOWN 的资金保护不按时间清零 | 没改 |

**额度会不会被重复计算**（预先回答一个容易被质疑的点）

- **可能出现的情况：**
  - 回补加的是这笔卖单的净回款。
  - 卖单成交以后、close 之前，如果别的下单读过一次柜台现金，而且当时的额度高于"柜台现金减去这笔回款"，那么那次取 min 已经把一部分回款算进了额度。
  - close 时再加一次，额度就会暂时高于柜台可用现金，最多高出这笔净回款。
- **为什么用不掉多算的部分：** 每次 `reserve` 都会用刚读到的柜台可用现金封顶。`_observe_broker_cash` 的每条路径要么调用 `broker_observation`，要么直接拒绝，见 `shared_execution.py:166-180`。
- **更正（第二轮复核）：** 原稿写的是"取 min 就能把多算的部分压回去"。这句话对柜台没回执的买单不成立。发送超时的买单，柜台还没冻结它的钱，读到的柜台现金里仍含着这笔钱，取 min 反而把它的预留抹掉了。修复前就有的撤单释放也会撞上同样的问题。现在准入时会先扣掉这类买单的预留，见 3.8。
- **唯一的窗口：** 某笔下单"读完柜台现金"和"reserve"之间，恰好提交了一笔 close。即使撞上：
  - 单个策略仍受自己的可用资金约束；
  - 如果整个账户的钱真的不够，柜台会以资金不足拒单（废单），不会记错账。
- `void_lost_orders` 冲销一笔已经回补过额度的卖单时，同样如此。

**行为变化**

- 红利税凭证 `div-tax:<委托>` 在卖单到终态时就出现，不再等费用结算。
- 别的策略有挂单时，卖出回款也能马上再用于买入。
- 回补减的是费用上限，不是实际费用。所以在下一次空闲重置之前，额度会比实际可用略低，偏保守。
- 重启时，如果还有已经处在 SELL_SETTLEMENT_PENDING 的股票卖单（旧代码已经做过 close），它们的税仍按旧时序在费用结算时扣，也不回补额度。这类单通常在同一次 refresh 里就结清了。

**测试**

- `test_an_order_slipping_in_right_after_a_sale_closes_cannot_spend_its_dividend_tax`：用 patch 在 close 提交之后、后续结算之前插入一笔买单。结果是这笔买单以 "cash insufficient" 被拒，最终现金 5,792.96 元，和复审里串行结算后的数值一致。
- `test_sale_proceeds_refill_headroom_while_another_strategy_has_a_resting_order`。

### 3.2 P1-2：柜台有外部挂单时只做保守观察，不再挡住所有新单

**原问题**

- 账本空闲时，委托表里只要有一笔状态不在 {53 部撤、54 已撤、56 已成、57 废单} 之内（包括用户手动挂的单），`_observe_broker_cash` 就抛错。
- 这笔单挂着的整段时间里，所有策略的所有新单都被拒，减仓卖单也一样。

**改法**（`shared_execution.py:171-180`）按复审 R4 的要求，区分"能读"和"读不了"：

- 委托查询返回的不是列表，或者某一行不是字典、状态不是整数：照旧拒绝。
- 能读，但有工作中的委托：走"有在途单"时那条只降不升的观察（取 min），不重置额度，照常下单。
- 全部是终态：照旧按柜台现金重置额度。

**为什么安全**

- 外部买单挂着时，柜台已经冻结了它的本金，可用现金里已经扣掉；取 min 只会让额度更低。
- 持仓对账没改。外部委托如果动了策略名下的证券，下一次对账照样会锁账。

**测试**

- `test_shared_execution_offline.py::test_external_working_order_keeps_cash_observation_conservative_but_does_not_block`。
- `test_shared_execution_offline.py::test_unreadable_or_malformed_order_book_still_refuses_at_an_idle_boundary`：覆盖返回 None、缺状态字段的行、非字典的行三种情况。
- `test_shared_sale_fee_reserve.py::test_fee_only_pending_can_refresh_global_cash_but_external_working_order_cannot`：旧断言从"抛错"改为"额度保持不升"。

### 3.3 P0-1：登记日当天或之后才领养的持仓，分红转人工

**原问题**（我的评审 3.0，第一轮评审 F2）

- 倒推登记日持股时，只扣掉登记日之后的成交。领养不是成交。
- 所以登记日之后才领养进来的手动持仓，会被当成登记日那天就在策略名下。
- 实盘用 credit 模式，用户自己那部分分红会直接记进策略现金。

**改法**（`shared_account.py:1580-1586`）

- 只要这只证券有一条领养凭证 `adopt:<证券>:%`，其上海时间的日期 ≥ 登记日，就给事件加一条原因，记为 MANUAL。不自动入账，由用户决定这笔分红归谁。
- `e03cd21` 里写的是 `>`。自查时发现，登记日**当天**的领养分不清是在收盘前还是收盘后，于是在 `d151e76` 改成了 `>=`。代价是当天领养的也要人工确认一次。
- 登记日之前领养的，照旧自动处理。

**为什么不做得更细**

- 复审 5(d) 的结论是：接管之前的未知权益转人工处理，不为此去建历史分户平台。
- 领养只在用户在 Policy 页面添加证券时发生，频率很低。

**测试**

- `test_shares_adopted_after_the_record_date_send_the_dividend_to_a_human`
- `test_shares_adopted_on_the_record_date_itself_also_go_to_a_human`
- 对照：`test_shares_adopted_before_the_record_date_keep_the_automatic_dividend`

### 3.4 N2：已冲销的成交不再参与分红倒推和红利税计算

**原问题**（复审第 3 节）

- `void_lost_orders` 保留原成交，只反向修正现金和数量。倒推登记日持股时，这些成交照样会被算进去。
- 例子：登记日持有 100 股，除息日卖出 100 股，之后这笔卖出被冲销。系统会算出登记日持有 200 股，应收 200 元。

**改法**：两处查询成交时，都排除有 `void-lost:<委托>` 凭证的委托：

- `record_corporate_action`（`shared_account.py:1568-1572`）；
- `corporate_actions.dividend_tax_cents`（`corporate_actions.py:128-132`）。

**边界**

- 一笔卖单如果先扣了红利税、后来又被冲销，冲销时不会退回这笔税。
- 冲销只在模拟柜台丢成交时才会用到。这次没改，真遇到时人工处理。

**测试**：`test_a_voided_sale_does_not_count_when_working_back_the_record_date_holding`。

### 3.5 P1-4：只有指定的策略能领养手动持仓

**原问题**（我的评审 3.4）

- 任何策略都能用自己的令牌调用 `POST /strategy-accounts/{自己}/holdings`，把 UNASSIGNED 的手动持仓领养到自己名下。
- 例如实盘的 513300（约 28 万）：策略没花一分钱就拿到了这些持仓，卖出后回款进了它自己的现金。

**改法**

- 新增配置 `SHARED_ACCOUNT_ADOPTERS`（`config.py:198-201`），逗号分隔，默认 `policy`；设为空字符串表示谁都不能领养。
- `adopt_holding` 先查这个名单，不在名单里的策略直接拒绝（`shared_execution.py:445-447`）。

**为什么默认是 policy、部署不用改配置**

- 现在唯一调用领养接口的，是 Policy 页面的 `_adopt_at_gateway`（`D:\src\policy\src\qmt_policy\monitor\api.py:596`）。
- 它用的策略 id 默认就是 `policy`，见同一仓库的 `config.py:55`。
- ETF 仓库里没有调用领养接口的代码（搜过 `src/` 和 `tools/`）。

**刻意没做的**

- 没有恢复 3 万上限和登记白名单。"空仓谁先买归谁"是用户确认过的规则。
- `policy` 仍能领养任何没被锁住的 UNASSIGNED 持仓。所以复现 F（policy 领养 513300 后卖出）按设计仍然成立。
- 要彻底保护 513300，需要把它在实盘账本里的 `blocked` 设为 1。账本层的 `adopt_holding` 本来就会拒绝被锁住的持仓（`shared_account.py:579-580`）。这一步要改账本，等用户决定。

**测试**：`test_only_listed_strategies_may_adopt_hand_bought_holdings`。

### 3.6 P1-6：纯现金账户不再被当成"身份不明"

**原问题**（我的评审 3.6，第一轮评审 F3）

- `_check_broker_identity_and_positions` 靠持仓行上的账户号核对身份。持仓列表一空，就直接拒绝。
- 后果有两个：纯现金账户读不了账户，也下不了第一笔买单；卖光最后一只证券以后，结束这笔卖单的 refresh 也会失败。

**改法**（`shared_execution.py:126-130`）持仓列表为空时，按顺序判断：

1. 服务自己的账户号不等于本账本的账户：照旧拒绝。这个账户号是构造 core 服务时显式给定的，core provider 的账户必须和它一致，见 `qmt_handler.py:682-705`。
2. 对账模式下（下单和领养之前），账本里还有策略持股：拒绝，并提示可以重试（"retry query"），不锁账。
3. 其他情况：当作纯现金账户，放行。

**refresh 不受影响**

- refresh 用的是非对账模式（`reconcile=False`，见 `:492` 和 `:578`）。这时空列表的唯一效果，是把柜台持仓读成 0。
- 卖光整只证券时，0 正好和账本对得上，放行。
- 部分卖出或者买入时，0 和账本对不上，返回 BROKER_POSITION_PENDING，等下次再查。不会记错账。

**已知边界**

- 有一种情况分不出来：账本里所有策略都没有持股，而用户手里又有还没领养的手动持仓。这时瞬时的空回包，和真正的空账户看起来一样。
- 如果此时某个策略恰好第一次买入其中一只，`_claim_on_first_buy` 会因为读到的柜台数量是 0，而认领这只证券。
- 下一次对账会发现柜台数量和账本对不上，现有保护会锁住这只证券并全局锁账。需要人工处理，但不会记错账。
- 要同时满足上面几个条件才会发生，所以没有为它再加检查。

**测试**

- `test_cash_only_account_reads_and_places_its_first_order`
- `test_selling_the_last_position_still_settles`
- `test_an_empty_answer_while_the_ledger_holds_shares_is_refused_without_locking`
- 对照：`test_an_empty_answer_for_another_account_is_still_refused`

### 3.7 P1-7：改归属不再抢走待到账的送股

**原问题**（我的评审 3.7，第一轮评审 F5）

- `reassign_security` 只要求数量为 0、没锁、没有在途委托，不看有没有待到账的送转股。
- 送股到账时，`_book_corporate_shares` 把它记到当前主人名下。结果新主人拿到了原主人应得的股份。

**改法**

- `reassign_security`（`shared_account.py:556`）发现有待到账的送转股，就拒绝改归属。
  - 这个判断抽成了 `_bonus_shares_due`（`:595`）。`_claim_on_first_buy` 原来内联了同一条查询，现在两处共用。
- `_book_corporate_shares`（`:1494`）自动入账之前，先核对事件记录的主人和当前主人是否一致。
  - 不一致就不入账，只锁这一只证券，备注里写明原因，不触发全局锁。
  - 除了改代码之前做过的改归属，另一种会出现主人不一致的情况是：UNASSIGNED 的证券有送转还没到账时，就被领养了。

**测试**

- `test_reassign_waits_for_bonus_shares_due_to_the_current_owner`
- `test_bonus_shares_are_not_booked_to_an_owner_who_was_not_entitled`：主人不一致时，这只证券的数量保持不变并被锁住，全局不锁。

### 3.8 第二轮复核（Codex）后的两处调整

Codex 提了两条严重问题。我用实际代码和离线复现独立核对，两条都成立；但它给的两个候选改法都不采用。

**二-1：策略没拿到的分红，卖出时仍扣红利税**

- 原问题：
  - `dividend_tax_cents` 只排除 REVERSED 事件。
  - 领养来的股份不是成交，会被并进"按建账首日取得"的期初批次，所以登记日在领养之前的分红，也被算成了这些股份的所得。
  - 例子：用户在除息日手动买入，领养给 policy，第二天卖出。账本扣了 200 元红利税，柜台并不会扣。
- 不用 Codex 的 `state!='MANUAL'`，原因有三：
  - 人工按文档用 `ca_tool close --not-paid` 结案后，事件变成 DONE/NOT_PAID，仍然会扣。
  - 登记日归用户（NOT_OWNED）、之后才领养的，仍然会扣。
  - 因为"登记日有未结清委托"等其他原因转人工的事件，如果在人工处理前卖出，本该扣的税会漏扣，事后也不会补。
- 改法（`corporate_actions.py` 的 `dividend_tax_cents`，+9 行）：以下三类分红不计入所得。
  - `cash_state` 是 NOT_OWNED：登记日归用户。
  - `cash_state` 是 NOT_PAID：已确认未发放。
  - 登记日在这只证券最近一次领养的当天或之前，并且没有经过人工改写（`source` 不是 MANUAL）。这个边界和 3.3 的 `>=` 一致。
- 为什么安全：只去掉"策略没拿到的分红"对应的税。用户自己的分红和它的税都留在账外，账本现金始终不高于柜台现金。
- 不受影响的情况：已经入账的分红，以及人工改写为策略应得的分红，照常扣税。因为其他原因转人工、还没处理就卖出的分红，也照常扣税。

**二-2：柜台没回执的买单，它的钱被第二笔买单再用一次**

- 原问题：
  - 发送超时的买单状态是 UNKNOWN，`provisional_ack` 为空。柜台没冻结它的钱，但这笔单之后仍可能成交。
  - 柜台上有用户手动挂单时，保守观察会把额度压到柜台可用现金。可用现金里含着这笔钱，等于把它的预留抹掉了。
  - 之后账本每加回一笔钱，第二笔买单就能用上这笔钱。加回的来源有两种：3.1 的卖出回补，以及修复前就有的撤单和废单释放。
  - 离线复现：柜台只有 995 元可用时，放行了两笔 800 元的买单。
- 不删 3.1 的卖出回补，原因有二：
  - 撤单释放走同样的路径，同样会超额放行，这和卖出无关。
  - 删了以后，P1-1 的轮动买单又会被挡住。
- 改法（`shared_account.py` 的 `reserve`，+5 行）：
  - 准入比较时，从 `broker_available` 里减去三类买单的剩余预留：PREPARED、DISPATCHING，以及没有回执的 UNKNOWN。
  - 只是一条只读查询，不改已经存下来的额度。
  - 正在准入的这笔单此时还没写进表，不会扣到自己。
- 代价：回执丢了、但柜台其实已经收下的买单，在 refresh 按备注找到它之前会被多扣一次，期间可能暂时拒绝新买单。这个方向是偏保守的。

**已知并接受的残余**

- 已经拿到回执、但柜台还没冻结资金的那几秒（10-26 观察到柜台应答慢约 8 秒），这笔单不在扣除范围内。它和资金回包滞后是同一类窗口，修复前的撤单释放路径也有。
- 人工把领养来的股份改写成"部分应得"时，计税仍然按全部在册股数，最多多扣被排除那部分分红的 20%。第二天的现金差值报告能看出来。

**测试**（都在 `tests/test_shared_review_fixes.py`）

- 新增 10 个测试。放到调整前的代码（`16d37c0`）上跑，有 7 个失败，3 个对照通过。
- 二-1 的 4 个场景，调整后都不再扣税：
  - `test_shares_bought_by_hand_on_the_ex_date_owe_no_dividend_tax`：Codex 的反例。
  - `test_a_dividend_closed_as_the_users_owes_no_tax`
  - `test_a_dividend_the_user_got_before_handing_the_shares_over_owes_no_tax`
  - `test_a_receivable_the_broker_never_paid_owes_no_tax`
- 二-1 的 2 个对照，仍然扣税：
  - `test_a_manual_dividend_restated_as_the_strategys_is_still_taxed`
  - `test_a_dividend_sent_to_a_human_for_another_reason_is_still_taxed_if_sold_first`
- 二-2 的 4 个：
  - `test_a_sale_closing_after_an_unanswered_buy_does_not_free_that_buys_cash`：Codex 的反例。
  - `test_a_cancel_seen_after_an_unanswered_buy_does_not_free_that_buys_cash`：不经过卖出回补的同类路径。
  - `test_answered_buys_in_a_row_are_counted_once`：对照。
  - `test_a_buy_whose_answer_was_lost_counts_twice_only_until_a_refresh_finds_it`：上面说的代价，refresh 之后恢复。
- 原有的 P1-1 轮动测试不变，仍然通过。

---

## 4. 部署

- 不改表结构，不迁移数据。8001 和 8003 重启网关后生效，不用改配置文件。8002 不受影响，不用重启。
- 建议在收盘后、没有在途委托时，由用户重启。如果当时有 SELL_SETTLEMENT_PENDING 的股票卖单，见 3.1"行为变化"的最后一条。
- 跑测试请直接用 `.venv\Scripts\python.exe -m pytest`，不要用 `uv run` 或 `uv sync`。它们会尝试重装项目，而运行中的网关正占着可执行文件。
- 重启后可能看到的变化：
  - 柜台有手动挂单时，策略照常下单；
  - 卖出以后，账户额度马上回升；
  - 红利税凭证提前到卖单终态时出现；
  - 可能出现新的 MANUAL 分红事件，备注是"登记日当天或之后有手动持仓被领养进来"；
  - 可能出现"送转股应归登记日持有者……"的单只锁定备注；
  - 非 policy 策略调用领养接口会被拒绝；
  - 领养之前登记的分红、归用户或确认未发放的分红，卖出时不再扣红利税（3.8）；
  - 有发送超时、还没被 refresh 找到的买单时，同一时段的新买单更容易以资金不足被拒（3.8）。
- 回退：把 `src/` 退回 `4ed6bc7`，然后重启。已经写进账本的东西，在旧代码下都是合法状态，不用清理，包括提前扣的红利税凭证、MANUAL 事件和单只锁定。额度会在下一次空闲时重置。

---

## 5. 验证

| 项目 | 结果 |
|---|---|
| 全量离线测试（`.venv\Scripts\python.exe -m pytest -q`） | 999 项全部通过，退出码 0。构成：基线 983 项 + 新文件 13 项 + `test_shared_execution_offline.py` 净增 3 项（1 个旧测试换成了 1 个新测试和 1 个 3 参数的测试） |
| 按新行为改写的旧测试 | 3 处：外部挂单不再抛错（2 个文件）；红利税在卖单终态时就入账 |
| 新测试放到修复前的代码上跑 | 前 12 个在 `4ed6bc7` 上跑：10 个失败；2 个通过，都是对照（别的账户返回空持仓仍然拒绝；登记日之前领养的，分红仍自动入账）。第 13 个（登记日当天领养）在 `e03cd21` 上失败，在 `d151e76` 上通过 |
| 复现脚本 `docs/analysis/multi_strategy_review_20261105/repro_scenarios.py` | 修复后，A、C、I、J1、J2、K 不再复现；B 是对照；D、E、F、G、H 按第 6 节的决定保持原样 |
| 第二轮调整后（3.8） | 全量 1009 项通过，退出码 0，即 999 项加上新增的 10 个。新增测试在调整前的代码上跑：7 个失败，3 个对照通过。运行时用了隔离钩子：不读 `.env`、桥接私密配置和 `data/` 账本，不连 6379、8001-8003、8766、8767 |
| 没有做的 | 模拟柜台和实盘的现场验证；网关重启；真实的并发压力测试（N1 只做了确定性交错） |

---

## 6. 这次不改的项（按复审意见和用户决定）

| 项 | 处理和理由 |
|---|---|
| P1-3 全局锁 | 保持现状。复审 R1 给了反例：迟到的送股和手动买入，从外面看一模一样。原因不明时，全局锁有保护价值。运营上继续遵守"不在策略名下的证券上手动交易" |
| 3 万上限、登记白名单 | 不恢复。"空仓谁先买归谁"是用户确认过的新规则；这次只修了未授权的领养通道（3.5） |
| P1-5 停写后自动重新开写 | 保持邮件告警 + 人工重启 |
| P2-1 撤单重试的身份 | 暂不改。"明确被拒后，用新的尝试身份重撤"留待排期。"结果不确定时不自动重撤"本身就是保护（复审 R2） |
| P2-2 遗留意图 | 继续按需 refresh、人工结案 |
| P2-3 性能 | 当前每次只要几毫秒，暂不改 |
| P3-1～P3-6 | 小问题，暂不改 |
| 冲销不退回红利税 | 见 3.4 |
| 空回包和未领养的手动持仓分不清 | 见 3.6，后果是失败安全的锁账 |

用户对这轮工作的要求：只修严重问题；小问题不改；不加复杂的校验和验证机制；按单人维护的规模来做。

---

## 7. 给复核模型的说明（可直接粘贴）

（11-05 晚：第二轮复核已经做完，见 3.8。用户决定不再交叉复核，本节留作存档。）

> 请复核 `D:\src\qmt_gate`（WSL 下是 `/mnt/d/src/qmt_gate`）的一组已经提交的修复：`git diff 4ed6bc7 d151e76 -- src tests`。修复说明见 `docs/analysis/multi-strategy-gateway-fixes-20261105.md`；原始问题和讨论在同一目录下另外三份 11-05 的文档里。
>
> 只回答两个问题：
> 1. 每项修复有没有真正堵住它针对的问题？有没有一条正常路径能绕过修复？
> 2. 这些改动有没有引入新的严重问题？
>
> "严重问题"的标准：会记错钱、记错持仓或归属，会错误放行超出资金的委托，或者会在正常运行中误锁账、误拒单；并且触发方式是正常操作，或者策略令牌就能做到的事。
>
> 要求：
> - 每条发现都要给出具体的触发步骤：输入、状态、结果。最好附一段能离线复现的代码，用临时账本加假柜台即可，可以参考 `tests/test_shared_review_fixes.py` 里的 `Counter` 和 `gateway` 夹具。只靠推测、给不出触发路径的，不要列。
> - 修复说明第 6 节已经决定不改的项，除非你能给出新的、会记错钱的反例，否则不要再提。P2/P3、代码风格、命名、注释、测试写法，以及"建议再加一层校验"之类的意见，都不要。
> - 维护者只有一个人。如果你认为需要修，请给出最小的改法，几行代码以内为宜。不要提新的表、服务、校验框架或流程。
> - 没有发现严重问题，就直接写"无需调整"，并列出你核对过的点。
>
> 安全约束：
> - 只读代码，只离线运行测试。跑测试用 `.venv\Scripts\python.exe -m pytest`，不要用 `uv run` 或 `uv sync`。
> - 不要连接 8001、8002、8003，不要下单或撤单。
> - 不要读 `.env`、令牌或密钥文件，例如 `data/real_rw/*.txt` 和 `runtime/service/*.env`。
> - 不要写 `data/` 下的任何 sqlite 账本。
>
> 输出：一张表，列为 编号、严重度（P0/P1）、对应的修复项、触发步骤、后果、最小改法、证据（代码行号或复现代码）。表后用几句话写总体结论。
