审计模式：PROJECT
识别模块：data, execution, live
强制规则：QSA-08, QSA-09, QSA-10, QSA-11, QSA-14, QSA-15, QSA-16, QSA-17, QSA-18, QSA-19, QSA-20, QSA-21, QSA-22, QSA-35, QSA-36, QSA-37, QSA-40, QSA-60, QSA-61, QSA-62, QSA-63, QSA-64, QSA-65, QSA-66, QSA-67, QSA-68, QSA-69, QSA-70, QSA-71, QSA-72
扩展规则：QSA-EXT-06, QSA-EXT-11, QSA-EXT-12, QSA-EXT-13, QSA-EXT-16, QSA-EXT-17, QSA-EXT-20, QSA-EXT-21, QSA-EXT-22, QSA-EXT-23, QSA-EXT-24, QSA-EXT-25, QSA-EXT-26, QSA-EXT-27, QSA-EXT-37, QSA-EXT-38, QSA-EXT-41, QSA-EXT-42, QSA-EXT-47, QSA-EXT-48
规则来源：核心层 QSA-01..72（视频衍生，冻结）+ 扩展层 QSA-EXT-01..52（独立复核）
未出现模块：ai、portfolio 为能力型，网关不实现；research、signal、backtest、analysis、validation、experiment 属策略研究义务，位于调用方而非本次被评网关，状态 UNCERTAIN，未验证且不作为网关缺陷。检查证据：README.md:27、src/qmt_bridge/main.py、src/qmt_bridge/sdk.py、git ls-files src tests。此次任务是网关代码复核，不评价外部策略有效性。
审计者独立性声明：本轮未编写或修改被审生产实现；阅读了既有验收及历史上下文，属于知道历史结论的代码复核，不称完全盲审。旧结论只作为已有场景的证据。

# qmt_gate 共享账户代码复核 — 2026-11-05

> 同日交叉复核更新：[交叉评审收敛结论](shared_account_cross_review_20261105.md) 新增了红利税结算并发导致策略现金为负的反例，并扩大了 F4 的触发范围；修复优先级以该附录为准。本文件保留第一轮的原始证据。

被审基线：`4ed6bc7`，分支 `upgrade/xtquant-big-convert-0.3.53-final`。开始时工作区干净。生产源码、配置、真实账本和服务进程均未修改，没有报单、撤单、重启、发邮件或推送。

**结论：当前代码存在 6 类可复现问题，其中 3 类应在扩大策略接入前优先修复。** 普通下单、资金预留、成交去重及重启不重发等主链路已有较充分的证据。问题主要出现在权限和功能组合边界，不能由单功能验收通过推导为安全。

本轮两组相关离线测试分别 **376 项、316 项全部通过，共 692 项**；另用临时账本和假券商复现了下面 6 类问题（7 个场景，空仓有两个场景）。“测试通过”和“存在新反例”同时成立。这里没有用少量反例否定既有全部测试，也没有把旧测试当作新功能组合的证明。

## 1. 按严重程度排列的发现

### F1 — P1 / BLOCKER：普通策略令牌可以接管原本不属于它的人工持仓

风险类型：RED。主依据 QSA-68；关联 QSA-69。

位置：

- `src/qmt_bridge/app/routers/api.py:307`：`POST /strategy-accounts/{id}/holdings` 只调用普通策略鉴权，没有管理员权限或逐证券授权，也不检查交易写开关。
- `src/qmt_bridge/app/services/shared_account.py:561`：只要是未分配且未 blocked 的持仓，股数与券商一致，就直接变更 owner 和 sellable。
- `src/qmt_bridge/app/routers/api.py:385`：账户级持仓查询没有鉴权，可以获知证券及数量。
- `tests/test_shared_execution_offline.py:725`：原保护测试把 513300 的 blocked 人工设为 1；这与本次只读核对的实际账本不同。

**现实相关性已核实：** 对 `data/real_rw/shared_account.sqlite3` 使用 SQLite `mode=ro` 查询，仅输出了保护字段：513300.SH 是 `owner=UNASSIGNED, blocked=0`。没有读取或输出令牌、账号号、密钥。仓库 `docs/upgrade/real_account_write_gateway.md:7` 却将它描述为不会被网关卖出的未分配持仓。UNASSIGNED 只能阻止直接卖单，不能阻止“先接管、再卖”。

**复现：** 普通 ETF 策略令牌在两个交易写开关都为 False 时，接管临时账本中的 100 股未分配 ETF，HTTP 返回 200；随后该策略的账本 SELL 预留被接受。无真实金融调用。这证明的是权限缺口，未执行真实证券出售，也不推断每个时刻券商一定允许成交。

影响：任一持有合法策略令牌的调用方，在误用接管接口时，可以获得未授权的人工持仓；卖出所得也计入该策略现金。策略身份认证并没有证明用户批准转移这些资产。

最小修正：将接管归属作为单独的人工操作权限，或为指定策略配置明确的接管证券与数量授权；受保护证券须独立禁止接管。先补 513300 的保护是可选的临时措施，但本次评审未改实盘账本。不能只在前端隐藏按钮。

修复后的反证测试：普通策略令牌接管受保护/未授权证券必须拒绝且 owner、现金、sellable 不变；获准的人工接管路径仍成功。

### F2 — P1 / BLOCKER：登记日之后接管的人工买入持仓，会被倒算成登记日持仓并记入不应有的分红

风险类型：RED。主依据 QSA-EXT-13；关联 QSA-14、QSA-69。

位置：

- `shared_account.py:585`：接管只写当前数量和一条金额为 0 的 transfers，没有记录证券数量的历史变动及取得时间。
- `shared_account.py:1547`：登记日数量 = 当前数量 − 登记日之后的网关成交净量 − 后续送转入账；没有扣除登记日之后的接管数量。
- `shared_account.py:1580`、`:1596`：credit 模式下股票分红直接增加策略现金。

**复现：** 某股票登记日实际持股 0，除息日手工买入 1,000 股后交给策略；自动记录每股 1 元的分红事件。代码推算登记日持股为 1,000 股，直接给策略增加 **1,000 元**，事件状态 CREDITED。

登记日之后买入不享有该次分红，这是交易所说明明确的权利边界。[深交所投资者教育说明](https://investor.szse.cn/institute/video/classroom/knowledge/t20090603_537803.html)。

影响：本来只是“接管已有资产”，却产生了没有券商入账依据的新增现金。全账户现金上限仍可防止账户整体透支，但错误增加的策略额度可能占用其他策略或未分配资金。送转权益推算也使用同一数量来源。

旧测试为何没发现：接管测试检查当前股数和当前现金不变；公司行为测试检查原有仓位和网关成交；没有组合“登记日后人工买入 → 接管 → 自动扫描”。

最小修正：接管事件保存证券、数量、生效时间及权利归属；回推登记日时纳入接管变动。对取得时间或登记日持股无法核实的接管仓位，旧事件进入 MANUAL，不能自动信用入账。

修复后的反证测试：上例不得自动信用 1,000 元；另用“登记日前已持有且证据完整”的样本证明正常分红不被漏掉。

### F3 — P1 / HIGH：整个券商账户空仓时，账户查询、首次买入和最后一笔卖出的结算都被挡住

风险类型：RED。主依据 QSA-69；关联 QSA-68。

位置：`shared_execution.py:113`，将 `get_positions() == []` 一概视为无法确认账户身份。此函数同时被新单、账户快照、refresh 调用；`qmt_handler.py:1296` 明确允许正常返回空列表。

**复现 A：** 已初始化、资金充分的空仓账户，读策略账户和首次买入都返回 `broker account identity unavailable from positions`，发单次数 0。

**复现 B：** 最后一只股票实际卖出 100 股后，券商持仓变成空列表。即使委托已终态、成交记录齐全，refresh 在读取这些记录之前就失败：实际成交 100，账本成交仍 0，意图仍 UNKNOWN。

影响：纯现金的新账户无法开始；全部策略清仓后可能无法结账和再次买入。当前长期保留人工持仓的账户不容易触发，所以有大量交易测试通过并不矛盾。

旧测试为何没发现：`tests/test_shared_execution_offline.py:33` 的基础 FakeBroker 始终保留一只股票，零股行也会保留；既有实测账户也有其他持仓。源码注释承认空仓需要另一个身份读取，但没有实现该分支。

最小修正：使用经过账户绑定验证的 account-info/asset/deployment 证据确认身份，将“成功查询后的合法空列表”与“查询失败/身份未知”分开。不能简单删除账户身份检查。

修复后的反证测试：空仓查询和首次买入成功；清空最后一仓仍能确认成交并结清；错误账户、未知身份或失败查询仍拒绝。

### F4 — P2 / MEDIUM：一个策略不再 refresh，可能逐步耗尽其他策略的全局买入额度

风险类型：RED（恢复职责与共享资源的耦合）。主依据 QSA-68；关联 QSA-EXT-11。

位置：

- `shared_execution.py:153`：有任何未决执行意图时，券商现金只能保守降低全局 headroom。
- `shared_account.py:1389`：只要未决意图存在，就不能重新建立全局现金额度。
- `shared_account.py:1264`：BUY 消耗的本金不会因另一笔 SELL 结清直接加回全局 headroom；等待空闲观察重新建立额度。
- `api.py:341`、`main.py:31`、`qmt_handler.py:1202`：生产模块没有统一遍历并 refresh 所有策略未决意图的后台任务；目前靠调用方主动 refresh。检查的 `write_ready_alert.py` 和 `cash_drift_report.py` 也不做此恢复。

**复现：** A 有一笔券商已撤、但调用方退出前没 refresh 的 UNKNOWN；B 完成三轮每次 500 元的买卖，每边费用 5 元。全局额度依次变成 1,390 / 885 / **380 元**。此时券商实际现金 **1,970 元**，B 自己可用 **970 元**，下一笔含费 **505 元**的买单仍因全局资金不足被拒。回查结清 A 后，同样买单立即可预留。

影响：资金没有被重复花掉，但一个退出的策略可以拖累其他正常策略；health/write_ready 不一定反映这个状态。若长期不恢复，跨日原始委托查询能力不足还会放大处理难度。

这里保留 UNKNOWN 和资金预留的保护是正确的，**不能靠超时自动释放**。最小修正是网关定期对全账户未决意图作只读事实回查、依既有完整终态规则结算；始终无法确认的意图持续保留并告警。若暂不实现，必须明确要求所有接入策略在退出/重启时完成持久恢复，且有统一的遗留意图接管人。

修复后的反证测试：让 A 客户端退出、柜台订单已确定终结，只运行网关恢复任务及 B；B 额度应恢复。另让 A 结果确实未知，验证没有错误放款或重发。

### F5 — P2 / HIGH：人工 reassign 路径绕过待到账送转保护，能把 A 的送股记给 B

风险类型：RED。主依据 QSA-EXT-13；关联 QSA-69。

位置：

- `shared_account.py:535`：`reassign_security` 只检查空仓、blocked 和未结委托，不检查待到账送转。
- `shared_account.py:608`：自动首次买入路径反而有待到账送转检查，两个变更归属入口的约束不一致。
- `shared_account.py:1475`：自动入账送转只更新 security 对应的 instruments，没有再核对事件 owner 与当前 owner。

**复现：** A 登记日持有 100 股，应得送股 100；A 先卖清原有股票；调用 reassign 转给 B 被允许。送股到账后 reconcile 自动把 **100 股记到 B**，而 corporate_actions.owner 仍是 A。

影响：跨策略持仓直接错归属，数量总和与券商还完全一致，普通全账户数量对账发现不了。触发需要调用受信任的管理方法，因此优先级低于普通策略可自行触发的 F1。

旧测试：`test_claim_waits_for_bonus_shares_due_to_the_seller` 验证了自动买入抢占被拒；`test_reassign_security_moves_only_an_empty_idle_security_within_its_asset_class` 没有包含公司行为。

最小修正：reassign 复用待送转检查；自动和人工送转入账都核对事件 owner，遇不一致转人工核查。

修复后的反证测试：待送转时 reassign 拒绝；旧事件 owner 与当前 owner 不符时不得自动入账；全部权益结清后可正常重新分配。

### F6 — P2 / MEDIUM：跨日复用备注时，策略 WebSocket 会收到另一策略的事件

风险类型：RED（归属键缺日期）。主依据 QSA-68；关联 QSA-70。

位置：`shared_account.py:217` 只约束 `UNIQUE(day,order_remark)`；`:1891` 的 owns_order_remark 却忽略交易日；`api.py:885` 仅凭这个结果决定是否推送。

**复现：** A 昨天使用 `rebalance`，B 今天使用同一备注。B 今天的 CORE_EXEC_HINT 同时被判定属于 A 和 B。

影响：破坏承诺的策略事件隔离。现有 REST 入账仍需核对意图、证券、方向及交易日，因此此反例**不等于已发生现金或持仓串账**。使用默认自动生成备注时不易出现，允许自定义备注就能触发。

最小修正：由交易日和备注（有正式订单号时再核对订单身份）共同确定唯一 owner；没有可信交易日的事件不能用历史任意同备注记录确定策略归属。

修复后的反证测试：覆盖 A 昨日/B 今日同备注，只有 B 收到；无日期、迟到旧事件分别处理；保持普通当日和多客户端扇出正常。

## 2. 逐项检查清单

“通过”表示本表限定的保证有代码和已有/本轮测试支持，不等于覆盖所有未知状态。

| 要点 | 结果 | 核对依据和边界 |
|---|---|---|
| 一证券一 owner，能否同时分给两个策略 | 正常下单路径通过 | shared_account.py:592、:645；归属与预留同事务；自动抢占相关测试通过 |
| 已持有/在途证券能否被其他策略买走 | 通过 | reserve 的 owner、pending 检查；test_different_request_for_same_security_is_blocked_while_unknown |
| 空仓后其他策略能否首次买入占用 | 通过，但账户整体空仓另见 F3 | test_a_held_security_refuses_the_other_strategy_until_sold_out |
| 未分配持仓能否被直接卖出 | 直接卖出被拒；整体保护 FAIL | 普通 reserve 需 owner；接管路径可绕过，见 F1 |
| 人工接管是否保持现金不变 | 单次操作通过，后续权益 FAIL | adopt_holding 不扣现金；F2 证明之后扫描可错误增加现金 |
| 两策略会不会各把总账户现金当自己的额度 | 正常路径通过 | strategies.cash_cents 分户；reserve 同时检查策略余额与全局额度 |
| 线程/进程并发会不会重复占用现金 | 通过 | BEGIN IMMEDIATE；tests/test_shared_account_ledger.py 的线程、进程竞争；本轮重跑 |
| 幂等 request_id 的范围 | 通过 | UNIQUE(strategy_id,request_id)；相同请求回查，不同经济内容拒绝 |
| 发送前是否先持久化 | 通过 | PREPARED → DISPATCHING 事务后才调用 broker；claim_dispatch 只成功一次 |
| HTTP 超时会不会再次报单 | 共享路径通过 | SDK 对 orders/cancel POST 一次发送；UNKNOWN 保留；test_http_wait_timeout_thread_continues_but_cannot_duplicate |
| 排队过久是否迟到报单 | 已覆盖 | 到达时间计入 5 秒闸门预算，独立 4 线程池；10-28 真实 T1/T2 压力复测 |
| 单笔自动拆单是否破坏归属 | 当前有限支持明确 | >=100 万股拒绝；只接受唯一且数量相符的子单，不假称支持任意拆单 |
| 成交是否按原始事实记账 | 通过 | actual traded_amount，整数分；数量×价格交叉核对；不把委托 ACK 当成交 |
| 重复/乱序/冲突回报 | 已覆盖主要路径 | fills 复合主键含日期、市场、委托、成交；重复经济量变化拒绝，终态倒退拒绝 |
| 部分成交后撤余量 | 离线覆盖；自然现场限制保留 | tests/test_shared_*；验收 R04 没有完整现场部分成交撤余量证据 |
| 取消受理是否提前释放资源 | 通过 | CANCEL_PENDING 不释放；完整终态+成交量一致才结算 |
| 跨策略撤单和旧日订单号复用 | 通过 | strategy/intent 身份；cancel 核交易日；test_review_old_day_order_id_cannot_cancel_new_days_reused_broker_id |
| T+1 和可卖数 | 已有现场及离线证据 | 券商 can_use_volume + 自有仓位；未决 SELL 预扣；reconcile 匹配后更新 |
| 股票/ETF 报价精度、整手、科创板最小量 | 已覆盖支持范围 | 固定执行价保留；资金向上取分；买入整手/科创板检查；SH/SZ 支持范围明确 |
| 停牌、涨跌停和旧 tick | 通过限定合同 | 使用原生 UpStopPrice/DownStopPrice、状态字段、时间戳；旧/未来行情拒绝 |
| 午休、非交易日、14:57 边界 | 已有实测 | exchange calendar；新单 14:57 后拒绝；E11 在模拟/实盘复测通过 |
| 手续费归谁、是否重复最低佣金 | 现行约定下通过 | 按策略、每订单累计成交额计算；tests/test_fee_rule.py、test_shared_final_fees.py |
| 最终费用与估计费用能否混淆 | 有明确约定和限制 | 当前默认采用固定规则自动最终确认；它是该账户约定，不是任意券商通用费率 |
| 策略间现金划拨 | 通过 | transfer 同事务守恒、幂等；任一侧有未决订单/费用拒绝 |
| 停写后重放原请求是否误发新单 | 通过 | API 先做 idempotency lookup，停写不阻止既有请求查询 |
| 核心重启、换日和错误版本 | 已覆盖 | provider 账户/版本/session 校验、停写锁；签名绑定会话与方法 |
| 管道底层会不会暗中重试写入 | 通过 | pipe_control.single_call_sender 一次 write/read；CoreRpcClient 稳定身份；wire 测试 |
| 某策略退出后的订单归宿 | FAIL / F4 | 没有生产级全策略后台 refresh；保守预留会影响公共 headroom |
| 整体清仓、新账户纯现金 | FAIL / F3 | 把空持仓查询当身份失败 |
| 股票现金分红/ETF 应收 | 常规样本已测；组合 FAIL | 已有 72.00、11.20、1.80 实际对账见公司行为文档；接管跨登记日 F2 |
| 送转到账与归属变化 | FAIL / F5 | 自动抢占保护存在；reassign 与入账 owner 校验有缺口 |
| 按策略 REST 委托/成交查询 | 已覆盖 | 返回本策略 committed events；普通读取不接纳新成交 |
| 按策略 WS 与多订阅者 | 扇出通过；跨日隔离 FAIL / F6 | 每订阅者独立队列；归属只看历史备注 |
| 旧账户级读取接口 | 明确使用边界 | /assets、/positions、/orders、/trades 无鉴权；当前是可信本机网关，不能宣称完整多租户隐私隔离 |
| 旧账户级报单/撤单接口 | enforced 下拒绝 | E11/guards 现场及生产契约测试；并非所有 legacy 读取一起关闭 |
| 持仓不符与账本锁 | 主要路径通过 | 对非在途异常差异持久锁账；公司行为可局部锁；F5 的总量相等但归属错例外 |
| 断线/写失效告警 | 继承已有运营约定 | broker_link + write_ready_alert；只告警、人工处理，不误要求自动重启 |
| 行情与交易进程隔离 | 通过限定配置 | market 白名单不注册账户路由；强制交易 False；仍需用 8002 做研发 |
| 分页、重复 K 线与复权 | 代码及既有证据支持 | bar_queries 预算和重叠一致性检查；调用方决定完成 bar 和研究复权，不保证 PIT |
| 财务 DAT 与交易隔离 | 代码及既有证据支持 | 本地只读、独立限流池；布局/半截文件检查；as_of 同时过滤公告日和报告期 |
| 财务数据是否绝对 PIT 安全 | 不作此保证 | financial_data.md 已披露修订、异常公告日和退市覆盖；as_of 不是可信原始披露时间的证明 |

## 3. 旧验收结论怎样使用

主要读取了 HANDOFF.md、docs/verification-log.md、docs/upgrade/production_acceptance_qmt2133_py312.md、real_account_write_gateway.md、corporate_actions_design.md，以及 tests/test_shared_* 和对应实现。

接受已有证据所覆盖的事实：多策略真实并发、跨策略拒绝、正常资金预留和释放、正常 T+1、固定费用对账、网关/QMT 重启保留在途归属、原 request_id 重放不重发、E11 收盘撤单保护。没有为这些项目重复制造现场订单或人为故障。

关键时间差：主体生产验收结论是 **10-29**；人工接管、股票策略持 ETF、首次买入自动归属的提交 **90f386e、d9a298d 在 11-02**。因此 10-29 的验收不可能覆盖这些新入口与旧公司行为/权限保护的全部组合。此次 F1、F2、F5 恰好落在这类组合上。

保留的原限制：部分成交撤余量主要离线验证；模拟柜台隔夜丢成交靠盘前核对；送转自然事件仍待观察；写失效告警后人工处理。这些是已披露边界，本次没有重新包装成“新发现”。

## 4. 模块、状态和时间链

| 层 | 入口/生产者 | 消费者与约束 |
|---|---|---|
| SDK | sdk.py:_request_json_with_retry / submit_strategy_order | 上层持久化 request_id；GET 可重试，共享发单/撤单不自动重试 |
| 身份与 HTTP | api.py:_authorized_ledger | strategy token 对应策略；接管和账户级读取边界见 F1 |
| 协调 | shared_execution.py:SharedOrderCoordinator | 读取券商、检查市场、预留、一次发送；显式 refresh 接纳成交 |
| 账本 | shared_account.py:SharedAccountLedger | SQLite 事务分配现金/证券；请求、子单、成交、费用分别保存 |
| 公司行为 | corporate_actions.py / ledger 方法 | 登记日权益、应收/入账、送转和红利税；F2/F5 是跨入口不一致 |
| 适配与通信 | qmt_handler.py → core_provider.py → core_broker.py → pipe_control.py | 固定账户/会话/版本；HMAC；底层金融请求不重试 |
| 事件 | EventHub → scoped WS；accepted_events REST | WS 只作提示，REST 是账本已经接纳的事实 |
| 数据 | bar_queries.py、financial_dat.py | 行情预算/原生语义；财务本地读取，不产生交易 |
| 运维 | write_ready_alert.py、cash_drift_report.py | 告警、只读差额报告；没有统一未决订单结算循环 |

| 输入或状态 | 事件时间与可用时间 | 后续可执行边界 |
|---|---|---|
| 实时行情 | 原生 tick 时间；取回后校验年龄 0–120 秒及当日 | 交易时段、日历、原生价格带检查后才预留；dispatch 前复核时段 |
| 客户端下单 | request_id 和经济内容先持久化；到达时记录 monotonic | claim_dispatch 持久化后只发送一次 |
| 委托/成交 | 原生 order_time/traded_time 转上海交易日 | refresh 匹配 owner/remark/code/side/day 后入账；终态及成交量一致后释放 |
| 公司行为 | 登记日决定权利、除息日发现和可能入账 | 目前接管变动不参与回推，F2；转归属后送转 owner 不复核，F5 |
| 财务 | 文件中的公告日与报告期；可后续修订 | as_of 过滤只是已存字段的视图；调用方要处理公告盘后及数据来源限制 |

引擎/配置矩阵：网关 full 模式执行账户账务；market 模式只提供数据；真实与模拟实例可配置不同账本、核心管道和现金分红模式。TRADING_ENABLED、SHARED_ACCOUNT_MODE、SHARED_ACCOUNT_ORDER_WRITES_ENABLED、ledger.trading_enabled 控制新单；fee_rule、CA_CASH 沿协调器进入账本。接管接口没使用交易写开关，这是 F1 的一部分。策略调仓、权重、收益聚合、最大回撤等属于外部调用方，本轮未验证其跨引擎一致性。

选择漏斗与数据复用矩阵：本仓库本次范围没有策略候选搜索、参数调优、训练/验证/盲测区间；不计算搜索次数/年数、不报告策略业绩。外部策略研究义务保持 UNCERTAIN，不用网关测试替代策略验证。

## 5. 实际验证和局限

已运行检查：

- 已运行：`test_shared*.py` + corporate_actions_offline、fee_rule、core_broker、core_cancel_preflight、cancel_not_dispatched，共 376 项，退出码 0；另 collect-only 核对 376 个测试节点。
- 已运行：core_provider、core_service_writable、core_writable_sdk_wire、pipe_auth、pipe_control、production_contract、order_path_contract、event_stream_contract、broker_link、backend_selection，共 316 项，12.23 秒，全通过。两组测试文件不重叠；测试数不代表代码覆盖率。
- 已运行：技能 `quant_static_audit.py src/qmt_bridge`，未检出其支持的未来传播/切分等语法模式；它无法检出本报告的账户状态问题。
- 已运行：`python -X utf8 data/review_20261105/reproduce_review.py`，7 个假券商/临时库场景全部复现预期缺陷，结果为 `data/review_20261105/reproduction_results.json`。脚本对当前缺陷行为作断言，是复现证据，不是修复验收。
- 复现脚本首次运行因脚本自身未关闭 SQLite 读连接而在 Windows 临时目录清理时报错；已改用 closing、重跑成功，遗留临时文件已清理。该错误未计入网关发现。
- 生产核验只有读取源码/文档和对实盘账本的只读 SELECT；没有使用真实策略令牌调用变更接口。未验证在运行进程逐模块与 HEAD 相同，因此结论针对当前源码及明确读取的账本字段。
- 未运行检查：现场下单、部分成交、断网、QMT 重启、盘前跨日实验；没有修改行情查询代码，未重复运行 query_smoke/query_stress。
- 财务数据继承 11-03 已保存的全量文件↔HTTP 保真结论，并检查关键代码，未重新抓取全量财报或 Tushare；本次也不是内嵌上游 SDK 全部源码的逐行审计。
- 新增文件仅为本报告和本地复现证据；生产修复尚未实施。
- 技能 audit_report_check.py 已运行。其 PROJECT 模式无条件要求声明全部策略研究模块，不能表示本次仅评网关的范围，因此结构检查保留 FAIL（undeclared_obligatory_areas）。本报告已逐项披露外部策略研究未审，不宣称是完整的策略研究审计；这与生产代码反例的结论分别记录。

## 6. 规则覆盖表

本表用于说明审计边界，不把“网关没有研究模型”当作本轮产品缺陷。与调用方有关且本轮未核实的项保留 UNCERTAIN。功能上应优先处理的是 F1–F6。

| 规则 | 状态 | 证据 | 结论/剩余不确定性 |
|---|---|---|---|
| QSA-08 | UNCERTAIN | README.md:27; shared_execution.py:316 | 实盘执行已追踪；调用方历史撮合假设未审 |
| QSA-09 | UNCERTAIN | README.md:27; 本报告模块表 | 外部策略研究假设不在网关范围 |
| QSA-10 | PASS | 本报告 F1–F6; data/review_20261105/reproduction_results.json | 用可执行反例支撑，不以架构叙述代替行为 |
| QSA-11 | PASS | data/review_20261105/reproduce_review.py | 构造正常用例没覆盖的反例 |
| QSA-14 | FAIL | shared_account.py:1547; F2 | 登记日权益推算漏掉接管数量的时间 |
| QSA-15 | UNCERTAIN | financial_dat.py:382; docs/guides/financial_data.md | 网关过滤已有日期；调用方信号可用时间及源数据真实性未全证 |
| QSA-16 | UNCERTAIN | financial_dat.py:390; docs/guides/financial_data.md:84 | 按公告字段筛选，但源字段修订限制存在 |
| QSA-17 | UNCERTAIN | bar_queries.py:validate_bar_result; README.md:27 | bar 完成判断交给策略，本轮不审策略 |
| QSA-18 | PASS | shared_execution.py:408; shared_account.py:1027 | 网关只记实际券商成交，发送晚于持久意图 |
| QSA-19 | UNCERTAIN | financial_dat.py:187; docs/guides/financial_data.md:84 | 文件稳定性有守卫，源数据可就地修订 |
| QSA-20 | UNCERTAIN | docs/guides/research_query.md; docs/guides/financial_data.md | 成分/退市覆盖不由网关证明 |
| QSA-21 | PASS | bar_queries.py:ADJUSTMENTS; shared_execution.py:163 | 报价用未复权原生 tick/限价字段，研究复权由请求指定 |
| QSA-22 | PASS | docs/api/reference.md; docs/guides/financial_data.md | API 与财务字段语义和局限有文档 |
| QSA-35 | UNCERTAIN | README.md:27; 本报告引擎配置矩阵 | 未审外部回测引擎 |
| QSA-36 | PASS | git status --short; 本报告第5节 | 本轮未改生产底座 |
| QSA-37 | PASS | 本报告第5节; data/review_20261105/reproduce_review.py | 未通过改变撮合规则生成策略收益结论 |
| QSA-40 | UNCERTAIN | 本报告选择漏斗与数据复用矩阵 | 不评价策略业绩、容量及风险暴露 |
| QSA-60 | UNCERTAIN | 本报告开头独立性声明 | 本轮未写生产实现，但读到历史预期与验收 |
| QSA-61 | PASS | 本报告模块表、逐项清单、规则覆盖表 | 网关范围逐项列证，外部义务列明未审 |
| QSA-62 | PASS | 本报告 F1–F6 | 风险、证据、复现、最小修正和修后验证齐全 |
| QSA-63 | PASS | data/review_20261105/reproduction_results.json | 6 类发现都有具体代码与可运行反例 |
| QSA-64 | PASS | docs/upgrade/production_acceptance_qmt2133_py312.md | 已有模拟/受限实盘阶段；本轮不扩大授权 |
| QSA-65 | UNCERTAIN | docs/upgrade/production_acceptance_qmt2133_py312.md | 有现场延迟样本；不证明任意策略的延迟假设 |
| QSA-66 | UNCERTAIN | docs/upgrade/production_acceptance_qmt2133_py312.md; tests/test_shared_broker_amount.py | 已有真实成交/费用样本，不涵盖未来策略容量冲击 |
| QSA-67 | PASS | shared_execution.py:80、:163、:340; 验收 E11/S07 | 支持范围内日历、时间、整手、原生价带与可卖检查 |
| QSA-68 | FAIL | api.py:307; shared_execution.py:153; shared_account.py:1891 | F1/F4/F6 的权限、恢复及事件隔离缺口 |
| QSA-69 | FAIL | shared_execution.py:113; shared_account.py:1547、:1477 | F2/F3/F5 的经济状态或归属错误 |
| QSA-70 | PASS | tests/test_shared_execution_offline.py:107; sdk.py:322 | 经济请求幂等及一次发送通过；提示事件隔离单列 F6 |
| QSA-71 | UNCERTAIN | shared_account.py:674; README.md:27 | 资金/数量边界已审；调用方仓位、换手及日亏损风控未审 |
| QSA-72 | PASS | 本报告第5节; docs/upgrade/production_acceptance_qmt2133_py312.md | 不因自动化或旧标签省略新组合验证 |
| QSA-EXT-06 | UNCERTAIN | bar_queries.py:validate_bar_read; docs/guides/research_query.md | fill_data 为调用方选择，因子如何处理缺失未审 |
| QSA-EXT-11 | UNCERTAIN | scripts/write_ready_alert.py:66; F4 | 停写/锁账告警存在，统一遗留意图恢复和策略下线契约仍欠缺 |
| QSA-EXT-12 | UNCERTAIN | docs/upgrade/production_acceptance_qmt2133_py312.md; docs/guides/financial_data.md | 不保证所有策略研究源与实盘源一致 |
| QSA-EXT-13 | FAIL | shared_account.py:1547、:535、:1477; F2/F5 | 公司行为权益时间及 owner 校验有可复现错误 |
| QSA-EXT-16 | PASS | 本报告开头独立性声明 | 披露作者参与和已接触历史结论边界 |
| QSA-EXT-17 | PASS | 本报告模块表与覆盖表 | A–J 范围：AI未出现；B/E/F/G/H外部策略未审；C/D/I/J本轮按网关语义取证 |
| QSA-EXT-20 | UNCERTAIN | docs/guides/financial_data.md:72 | 供应商历史回填的真实首次可用时间未全证 |
| QSA-EXT-21 | UNCERTAIN | financial_dat.py:173; README.md:27 | 网关按代码提供数据，没有证明历史发行主体连续性 |
| QSA-EXT-22 | PASS | shared_execution.py:183; bar_queries.py:ADJUSTMENTS | 资金/价带使用原生绝对价格；原生复权模式不暗换 |
| QSA-EXT-23 | PASS | docs/guides/financial_data.md; shared_execution.py:444 | 字段单位/公告日期/主键与上海交易日语义已追踪 |
| QSA-EXT-24 | PASS | 本报告开头模块分类 | 外部研究义务未标成通过或能力型豁免，保持 UNCERTAIN |
| QSA-EXT-25 | PASS | 本报告总评 | 存在 FAIL 行，总评 FAIL |
| QSA-EXT-26 | PASS | 本报告规则覆盖表 | 逐行提供代码、文档、命令或复现定位 |
| QSA-EXT-27 | UNCERTAIN | README.md:27; docs/guides/research_query.md | 没有在网关制造代理历史；外部策略是否使用代理未审 |
| QSA-EXT-37 | UNCERTAIN | README.md:27; 本报告模块表 | 换手与滞回逻辑在外部策略 |
| QSA-EXT-38 | PASS | 本报告 F1–F6 | 都是实现/状态边界缺陷，不把正常运行状态称为过拟合 |
| QSA-EXT-41 | PASS | shared_execution.py:80、:340、:389 | 已验证支持范围内的实际市场约束；外部回测一致性仍未覆盖 |
| QSA-EXT-42 | UNCERTAIN | docs/guides/research_query.md; docs/guides/financial_data.md | 历史池、退市与当时状态由研究方另核 |
| QSA-EXT-47 | FAIL | shared_account.py:585、:1547; F1/F2 | 常规现金预留通过，但接管与错误分红会越过预期策略资产分配 |
| QSA-EXT-48 | PASS | shared_account.py:686; core_broker.py:98 | 网关只做受限现金股票/基金买卖，不能凭负仓位建立空头 |

**总评：FAIL。** 原样扩大到所有策略接入前，先修 F1/F2/F3；F4/F5/F6 一并明确责任并补齐对应组合测试。已执行的 692 项相关测试、7 个反例及静态检查见第 5 节；未做真实交易复验和全量数据重验。本结论是当前代码的评审结果，不是任何策略的收益判断或新的实盘授权。

