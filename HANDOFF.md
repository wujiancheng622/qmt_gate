# 交接说明（qmt_gate）

> **2026-10-12 20:40五项规则复核已完成并加载：** 加权首仓、全买入制动、独立尾盘撤单已实现；跨日退出保持，紧急退出采用先撤买再卖。旧五项差异已收敛，历史未定说明不再适用。
> [裁定与验证](../policy/docs/policys/rule-alignment-20261012.md)；Policy443项通过，运行成本/参考价/持仓/预算与成交124保持，明日T+1跟进继续。

> **2026-10-12 19:39费用预留与ETF显示修复已加载：** Policy可用582958.29元，股票86262元卖出款仅保留199.06元费用预算；完整费税仍待证，不冒充DONE。ETF旧错误经认证GET归档，失败次数0、最近意图DONE，盘外等待正常。
> [修复与剩余限制](docs/verification-log.md#sale-fee-reserve-fix-20261012)。gate200/Policy6项通过；明日T+1跟进保留。

> **2026-10-12 盘外补测：** 新增故障验证发现回放JSON读取的身份/价格校验缺口，已复用原准入校验修复并加载；
> 相关gate157/Policy20项通过。今日新成交后的实际Policy重启持仓3500、成交124未重复应用，中央经济行不变。
> [盘外记录](docs/verification-log.md#shared-account-afterhours-20261012)。普通共享入口拒绝盘外新单，未放宽正常时段保护。

> **2026-10-12 收盘前现场验证：** 现有Policy完成BUY200股挂单零成撤销、实际BUY200股、真实去重/资金隔离及当日可卖限制。
> 同请求重放、改请求/跨策略撤单/旧入口拒绝、尾盘状态18及收盘后持久拒单均已验证，柜台无在途。
> 002236持仓3300→3500、可卖仍3300；Policy可用496895.35，ETF现金499559.87不变。
> [现场明细与未覆盖项](docs/verification-log.md#shared-account-close-live-20261012)。明日核对新增200股和ETF100股解禁。
> SELL零成撤销未赶上安全窗口、实时部成未捕获；留待交易时段补测。ETF14:40后WAITING_SESSION正常。

> **2026-10-12 施工完成：** A/B/C三组已加载模拟网关，gate240/Policy51项定向验证通过。
> GET仅回放已接纳事实，True分支漏检和SDK点段已修；旧库材料补齐未改经济记录。
> Policy自然卖出2200股的86262元本金待全费税，可用仍50万；ETF恢复且没有重发首笔。
> 最新事实与剩余跨日项见 [施工验证记录](docs/verification-log.md#shared-account-implemented-20261012)。
> 下方“尚未实施/FAIL”是历史评审状态；当前工程有条件通过，明日T+1/轮动与R5仍未验收。

> **2026-10-12 第二轮评审已收敛：** Pro 接受 F1—F4，下一步按
> [施工设计](docs/analysis/shared-account-implementation-design-20261012.md) 完成三个修改组。
> 文档包含旧库兼容、成交/终态导出合同及定向验收清单；目前仅完成设计，修复尚未实施。

> **2026-10-12 交叉评审更新：共享执行闭环尚未通过。** Pro 多数修复合理，但冻结候选和
> 本轮所取 D 盘版本均存在“中心拒收成交仍可从 scoped events 导出”及原生交易状态 True
> 分支漏检；D 盘还缺候选的量价额一致性、SDK 点路径段防护。本轮仅交付分析与方案，
> 没有把修复部署到运行服务。早盘正常成交与迁移事实保留，不能扩展成异常路径已通过。
> 后续先读 [交叉评审与选择性重测清单](docs/verification-log.md#shared-account-cross-review-20261012)，
> 只重测受修改影响的功能；次日 T+1/轮动仍属待首次现场验证。运行服务与既有定时任务本轮未调整。

> **2026-10-12：共享模拟账户已正式启用。** 网关为 `enforced`，旧账户级报撤单返回 409；
> Policy 已启用策略专属账户，原策略规则、持仓成本和预算保留。独立 ETF 测试服务
> `scripts/shared_etf_service.py` 已运行，100 股 510300 的模拟柜台成交完成对账，ETF 现金
> 499559.87 元，Policy 现金 500000 元；ETF 当日可卖为 0。**R5 尚未接入。**
> 不要用旧入口绕过共享账本，也不要复用此模拟账本切换真实资金账户。
> 最新结果、仍待验证的跨日/卖出场景和服务恢复方式见
> [10-12 接入记录](docs/verification-log.md#shared-account-enforced-20261012)。

> **09-11 15:06 收盘验证**：14:59—15:05连续27轮，行情与三只policy收盘基准一致，
> 持仓1000/900/100股不变，无新增委托或告警；10项隔离边界测试通过。
> qmt_gate本轮调用14个业务HTTP接口及WS；发现资产字段差额-240/-260元、未来日历返回不完整，
> 均未结案，不能宣称全部接口验收完成。[详细证据与限制](docs/verification-log.md)。

> **09-11 14:21 最新验证**：用户开启policy新三标的后，首仓3张委托/4条成交均完成并对账一致。
> 300468.SZ 1000股、600875.SH 900股（两笔成交）、603259.SH 100股；观测无重复/新增告警。
> [现场首仓观察证据](docs/test-evidence/2026-09-11-live-probe-observation.json)，不代表其他柜台场景已全部验收。

> **09-11 14:08 最新状态**：policy新增300468.SZ/600875.SH/603259.SH（各10万元）后已再次重启，
> 工作PID19668，三只行情预热/订阅完成、策略心跳正常、pending0；均保持Stop，qmt_gate未重启。

> **09-11 14:03 更新**：用户手动卖出并删除policy原两只股票后，policy引擎已重启，工作PID61320。
> 活跃标的配置为空，无在途任务，qmt_gate仍connected=true；本次没有重启或改动qmt_gate。
> 新增标的后需再次重启policy再Start，以加载新配置。

> **09-10 修复轮完成**：R1–R19 已在源码修复；policy **326 个功能用例全通过**，
> 另5项旧规则差异保留；gate **168项全通过**。旧数据库只读副本恢复数量/成本一致。
> **19:01 已核对加载成功**：gate、policy引擎及监控后端均已逐个重启，新代码已加载。
> 连接/心跳正常，两只仍Stop，旧快照待对账保护保留。先前批量命令被拒并不代表所有重启均被禁止。
> [最新修复、验证和加载状态](docs/verification-log.md#policy-migration-fixes-20260910)。

> **09-10 第二轮（11:18）**：方案按 22 个场景族整理，新增 75 项已执行。
> policy 当前 **252 项：214 通过、33 个功能失败、5 个规则核对失败**；qmt_gate
> 156 项通过。含 6 条20日合成生命周期；未改生产源码/运行账户。
> [最新方案、结果与剩余工作](docs/verification-log.md#policy-migration-round2-plan)。

> **2026-09-10 新回归**：qmt_gate 156 项通过；policy 扩展到 177 项，155 通过、
> 17 个功能失败、5 个规则核对失败。真实只读行情及独立首仓数量检查 3 轮通过。
> 详见 [连续场景回归及待修复项](docs/verification-log.md#policy-migration-regression-20260910)。
> 这是新增测试后的现状，下文 09-09 的验收数目和“生产可用”属于当时的覆盖范围。
> **线上状态补充**：09-10 09:30 两只 policy 标的因缺昨日收盘基准被 `rollover_guard`
> 自动 Stop；服务仍运行。本轮未重新开启，细节见上述记录末节。

写给接手继续调试的人。**先读这一份，再按指针去读细的。**
最后更新 2026-09-08 收盘后，对应分支 `feat/bigqmt-migration`。

## 一句话背景

MiniQMT 的 `xtquant` 在 **2026-09-18 之后不可用**。qmt_gate 的后端因此从
「直连 MiniQMT 的 xtquant」换成了「经 Redis RPC 调用大 QMT 内置 Python 里的
`xtquant_big_convert` 桥接策略」。

**对外的 HTTP / SDK 契约刻意保持不变** —— 这是整个迁移的硬约束，改动全部压在
qmt_gate 内部。下游 `D:\src\policy` 的 engine 和策略一行没改。

## 先读哪几份

| 文件 | 是什么 |
|---|---|
| **`docs/verification-log.md`** | **权威记录**。未解决问题（分 P0/P1/P2）、已解决问题 + 提交号、每个场景标「线上验过 / 只有单测 / 做不到 / 没测」的覆盖清单 |
| `docs/api/reference.md` | 桥与 MiniQMT 的**语义差异**（不是 bug，是接口本身就不一样）。取历史数据的三条规矩在这里 |
| `../policy/HANDOFF.md` | 下游那半边 —— **剩余测试工作的大头在那边的策略层**，接口层验过但没护栏 |
| `../xtquant_big_convert/HANDOFF.md` | 桥本身，以及上游有哪些更新值得同步 |

**新发现的问题请追加到 `docs/verification-log.md`**，不要再另起一份。这份
HANDOFF 只是入口。

## 本轮改了哪些代码，为什么

只列**代码**改动；纯文档提交略过。每条的详细复现和实测数据在
`docs/verification-log.md` 的「已解决」表里。

| 提交 | 文件 | 改了什么 / 为什么 |
|---|---|---|
| `9384526` | `services/qmt_handler.py` | **重连失败会漏掉一个 trader**。原来只有 `else` 分支 `stop()`，而桥真死时 `connect()` 抛的是异常，走的是不 stop 的 `except`。实测断线 42 分钟漏了 278 个 trader，桥恢复后**每条委托/成交事件被推 279 遍**。改成 `finally` 里统一收，新增分支不会再漏 |
| `a6e2b53` | `services/qmt_handler.py`, `sdk.py` | 历史行情三个坑：① 分钟线光给 `count` 只取得到今天（`1m count=500` 实测回 241 根＝当天全部）且看不出被截断 → `_query_start_for()` 替调用方折算起点；② 认不出的周期（`7m`/`1s`/`abc`/空串）**静默退化成日线** → `_validate_period()` 直接报错；③ `fill_data=True` 会在标的还不存在的日子上编 K 线（跨上市日时 O=H=L=C=**0**，算收益率会除零）→ `_warn_if_placeholder_bars()` 出声告警 |
| `69f4b53` | `core/config.py` | **仓库根目录不在 `sys.path` 上时，Redis 凭据静默读不到**。凭据在根目录的 `bigqmt_signal_trader_client_config.py`（gitignore 掉的私有文件），按模块名 import。读不到就无密码连 Redis，回 `NOAUTH`，而服务照常启动、进重连循环、`/health` 报 `connected:false`，**日志只字不提真正原因**。`python -m uvicorn` 恰好能用而 `uv run qmt-bridge`（也就是仓库自带的 `run.ps1 start`）恰好不能。现在 config.py 自己补 path，`qmt_handler` 启动时再确认一次并打明确的 ERROR |
| `a179f2e` | `routers/api.py` | 撤单失败一律 404 `not found or cannot be cancelled`，把「委托还挂着」混进「查无此单」。现在撤后回查：404（真没这单）/ 409 带 `still_working`（还在盘上）分开 |
| `117ec65` | `routers/api.py` | **`status 55`（部成）被报成 `not_cancelled` + `confirmed:true`**。55 是「成了一部分、剩下的还在盘上」，报成「确定失败、已了结」会让调用方重发 —— 那是重复下单。48/49/50 同样。现在四分支：`cancelled` / `not_cancelled` / `pending_cancel` / `unknown` |

新增测试：`tests/test_market_window_contract.py`（21）、`tests/test_production_contract.py`（23）。

## 测试到哪了（2026-09-09 收盘）

**qmt_gate 这一层可以认为达到了生产可用**，但那句话有边界，见下一节。

| 轮次 | 项数 | 验的是什么 |
|---|---|---|
| 全端点扫描 | **78** | 17 个端点的正常路径 · 参数校验 · 不存在资源 · 行情边界 · 并发压测 · 下单校验层 |
| WebSocket 补测 | **6** | 连接 · 多订阅者 · 断开重连 · 制造真实委托验推送 |
| 生产级验收 | **57** | 字段契约 · 跨端点对账 · 8 类证券 · 54 组参数 · 读的稳定性 · SDK 层 · 韧性 |
| 单元测试 | **153** | `pytest tests/ -q`，离线，不需要 QMT |

**当天 141 项实测检查（78+6+57），0 失败。**

几个值得知道的数：

- **并发**：桥是单线程 RPC，但 10 并发 × 60 次 0 失败，p50 ~100ms；
  持续 30 秒 4 并发跑了 **1261 次 0 失败**，压完 `/health` 仍 `connected: true`
- **跨端点对账全平**：`assets.market_value` 精确等于 positions 之和（差 0.00）；
  每笔委托的 `traded_volume` 等于其成交记录之和；成交金额逐笔等于 量×价
- **韧性**：SQL 注入形状 / 路径穿越形状 / Unicode 控制字符 / 2000 字符超长参数
  / 负数 count —— 全部有正常 HTTP 响应，没打挂服务

复现脚本在会话 scratchpad（未入库）：`qmt_gate_full.py`（78 项）、
`qmt_gate_prod.py`（57 项）、`ws_event_test.py`。要复现按
`docs/verification-log.md` 的场景表重写即可。

## 「17 个端点全可用」的三条边界

这句话是真的，但单独说出来会误导：

1. **`/sectors` 只能给 13 个写死的板块名** —— 枚举不到终端的真实板块表，
   自建板块永远列不出来。**但 `/sector_stocks` 是真数据**（沪深A股 5218 只）
2. **`/market_data/batch` 一次 300 只会 504** —— 实测 100 只一批稳定。
   桥是单线程，批量越大越容易撞 API 总超时
3. **接口全通不等于下游没问题** —— 同一天下午，qmt_gate 每个接口都健康，
   而 policy 的前复权把预算撑破了 2.7%。策略逻辑在 policy 里，这边测满分也发现不了

## 还没解决的

完整清单在 `docs/verification-log.md#未解决`，这里只提最要紧的三条。

### P0-1 下单会被柜台拆成几十笔，而 `place_order` 只回一个 id ⚠️ 等决策

大 QMT 按 **1,000,000 股**一笔拆单。实测一次调用产生 38 笔委托
（30 笔废单 + 8 笔挂单冻结 814 万现金），返回值只有一个。**调用方撤掉自己拿到的
那个 id 就以为平了，其余 N-1 笔还挂着并占着资金。**

不是只有极端量才碰得到：1.163 元的标的，120 万元仓位就是 103 万股，已经过线。

**2026-09-09 实测边界**：全市场 A 股最低 0.770 元、ETF 最低 0.337 元，而
「20 万元 = 100 万股」的临界单价是 **0.20 元** —— **全市场 0 只**标的低于它。
所以单笔 20 万以内的账户碰不到。**但 policy 不是按固定金额下单的**
（预算×25% 起步 + 网格加仓），预算配大了会超。

三个修法**等用户决策**，别自己挑：
1. 提交后按 `order_remark` 回查当日委托，多于一笔就全部返回（依赖调用方发唯一
   remark，policy 已保证）。给 `OrderResponse` 加**可选**字段，不破坏 SDK 契约。
2. 超过 100 万股直接拒绝，逼调用方自己切片。
3. 至少先打一条 WARNING。

### P0-2 全链路没有任何交易时段校验

15:02 下的单照样被受理，拿到正常 order_id 和 `order_status=50`，与真正在挂的
委托**无法区分**。qmt_gate 和 policy 都没有 session 检查。

### P0-3 柜台不校验价格越界（模拟账号）

买价挂到现价 3 倍、卖价挂 3 折都被接受。好消息是**成交在盘口价**，所以小数点
错位的后果是「意外的市价成交」而不是血亏。实盘账号是否同样不拦，**未验证**。

### 其余（P1/P2 摘要）

- 收盘集合竞价窗口里 `cancelable_only=true` 与 `DELETE` 互相矛盾 —— QMT 自身两个
  接口不一致，桥这层修不了，只做到了让失败原因可分辨
- 不存在的证券代码下单返回 500，该是 4xx（不危险：下单 `attempts=1`，永不重试）
- `total_asset ≠ cash + market_value`，固定差 14,233.79 —— **两个值各自可信，别互推**
- 港股整体不可用，需实盘账号验证。且 qmt_gate 只暴露一个账户，
  `BIGQMT_ACCOUNT_TYPE_MAP` 按 `account_id` 解析类型，**同一 account_id 表达不了
  两种类型** —— 港股通正是这种用法
- 部分成交（status 55/53）在模拟账号上**做不出来**，四次探测都是全成或零成交。
  只有单测覆盖
- 真实断线（桥进程挂掉）没测过，有搞挂用户 QMT 策略的风险
- 桥上确实拿不到的：`/sectors` 只能给 13 个写死的常用板块名（**但 `/sector_stocks`
  是真数据**）；`get_market_data()` 恒空表，行情一律走 `get_market_data_ex()`。
  `/financial` 和 `/subscribe/whole_quote` 已于 2026-09-08 删除
- **`total_asset ≠ cash + market_value` 那个固定差已查清** —— 是债券的应计利息。
  2026-09-09 卖掉两只债券 ETF 和一只可转债后，同一个检查测出来是 **0.00**。
  持有债券类资产时两者必然对不上，各自可信

## 怎么跑起来

```powershell
cd D:\src\qmt_gate
.\run.ps1 start          # 127.0.0.1:8001
curl 127.0.0.1:8001/health
```

`/health` 回 `{"status":"ok","connected":true,...}` 才算通。`connected:false` 且
`stale_seconds` 一直涨 = **大 QMT 里的桥策略停了**（见下），不是 qmt_gate 的问题。

依赖两个不在 git 里的东西：

- **Redis**：跑在 WSL Ubuntu-24.04，systemd 托管，`bind 127.0.0.1`
- **桥策略**：必须在大 QMT 终端里以**运行模式=实盘**手工跑起来。
  详见 `../xtquant_big_convert/HANDOFF.md`

## 怎么跑测试

```powershell
.venv\Scripts\python.exe -m pytest tests\ -q     # 2026-09-09: 153 passed
```

全部是离线的契约测试，不需要 QMT 或 Redis。

**每次同步上游 `xtquant_big_convert` 之后都应该跑一遍**，另外把
`docs/verification-log.md` 里那几轮实测（78 / 6 / 57 项）也重跑 ——
桥的行为变了，这边的假设就可能不成立。

## 交接给下一个人的几条

1. **SDK 契约要保持稳定** —— 这是用户定的硬约束。要加字段就加**可选**字段。
2. **不要相信「指令被受理」等于「事情办成了」**。这个仓库里已经因此改过两处
   （撤单状态、下单失败判据）。凡是回 `result_code=0` 的地方都要回查真实状态。
3. **修掉事件重复只是止血**。重复事件流过的地方，凡是做累加的都要回头核对 ——
   上一次是下游策略的持仓账本被累加成真实值的 280 倍，而快照机制会把一次瞬时
   故障**固化成永久状态**。细节见 `docs/verification-log.md` 里那一节。
4. 桥的行为有不少是**实测出来的、不是文档写的**。改之前先看
   `docs/api/reference.md`，那里每条都注明了是怎么测出来的。
5. 上游 `xtquant_big_convert` 更新很快，其中几个已修的问题正是本仓库绕过去的。
   见 `../xtquant_big_convert/HANDOFF.md`。**升级由用户决定，别自己动。**
