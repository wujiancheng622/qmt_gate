# xtquant_big_convert 升级背景与当前状态

> 状态说明（2026-09-23）：下方第三方预审材料为执行前历史记录，不再作为当前运行状态或操作禁令。0.3.53 已部署并运行；当前放行和现场结果以 [`docs/test-evidence/xtquant-0.3.53-upgrade/APPROVAL.md`](./test-evidence/xtquant-0.3.53-upgrade/APPROVAL.md) 为准。源码所有权已对齐到用户 fork：`bigqmt-bridge` / `main` 指向固定 SHA `1a4647181b69c185b4b1a5430d37640d205e29d1`，旧 `qmt-gate` 分支保存在 `qmt-gate-legacy-0.3.24`；qmt_gate 客户端依赖也固定到该 fork SHA。QMT 端部署树仍是同一 SHA，无需因仓库 URL 变更重新覆盖。

## 文档用途

本文档用于交给第三方模型审计升级可行性和实施方案。第三方模型只做分析、风险识别和
验收方案设计，不应执行合并、安装、覆盖文件、重启服务或下单。

原始实施进度（2026-09-22）：候选 0.3.53 完成双端部署和只读验证，client/server 完整 SHA 与 manifest 一致。其后的模拟交易、Policy 运行、事件监听修复和收盘复核均见当前放行记录。

## 当前系统拓扑

```text
policy -> qmt_gate HTTP/WebSocket -> xtquant_big_convert client
        -> Redis (WSL) -> 大QMT内置 Python 桥接策略 -> 大QMT模拟柜台
```

- qmt_gate：`D:\src\qmt_gate`
- policy：`D:\src\policy`
- xtquant_big_convert：`D:\src\xtquant_big_convert`
- QMT端：`D:\国金QMT交易端模拟\python`
- Redis：WSL Ubuntu 24.04，systemd 托管
- QMT端 Python：3.6.8

## 当前回退后的基线

当前已经回退到升级前版本：

| 组件 | 当前状态 |
|---|---|
| qmt_gate Git分支 | `feat/bigqmt-migration` |
| qmt_gate 客户端 | `xtquant_big_convert 0.3.24` |
| qmt_gate 实际导入路径 | `D:\src\xtquant_big_convert\src\bigqmt_signal_trader` |
| QMT端桥接包 | `0.3.24` |
| qmt_gate Redis客户端 | `redis 8.1.0`（旧基线） |
| qmt_gate交易开关 | `TRADING_ENABLED=False`，等待新方案期间安全暂停 |
| policy/qmt_gate进程 | 已停止 |
| QmtGateSupervisor/QmtPolicySupervisor | 暂时禁用 |
| QMT终端 | 仍打开，但升级期间的桥接服务和policy未恢复运行 |

注意：当前是“旧代码恢复 + 安全暂停”，不是完全恢复无人值守运行。重新启用交易前需要
先由用户确认新的审计方案。

## 候选升级版本

官方上游当前候选：

```text
xtquant-big-convert v0.3.53
commit 1a4647181b69c185b4b1a5430d37640d205e29d1
```

0.3.53 相比 0.3.52 的主要变化：

1. 重型只读 RPC 可交给 `bigqmt-rpc-heavy` 工作线程，减少 `get_market_data_ex`、全市场
   `get_full_tick`、financial 查询阻塞 QMT adjust/tick_app。
2. Redis 不可达时，adjust 线程的 LPOP 进入 5 秒起步、最高 30 秒的退避，避免每个 adjust
   周期被连接超时拖住。
3. 结算扫描纳入 slow request 日志。

## 已进行过的候选验证

升级候选曾实际准备并验证过，但随后按用户要求回退：

- qmt_gate 原有 168 项测试在 0.3.53 客户端下全部通过；新增的 4 个升级回归测试也通过。
- 官方 0.3.53 独立环境测试：2323 passed、5 skipped、5 warnings。
- QMT Python 3.6.8 对候选 package 和三个顶层入口文件编译通过。
- 候选代码曾部署到 QMT端，qmt_gate 读-only 检查通过，且 `client/server=0.3.53`。
- 读-only检查包括 health、资产、持仓、委托、成交、Tick、日线、批量行情、交易日历、
  分红因子和合约信息。
- 升级期间没有提交测试交易，没有新增订单。

## 候选分支和备份

候选代码仍保留：

- qmt_gate候选分支：`upgrade/xtquant-big-convert-0.3.53`
- 候选qmt_gate提交：`ca54c96`
- 官方候选源码工作树：`D:\src\xtquant_big_convert_0353`
- 0.3.24回退备份：`D:\qmt_bridge_backup\20260922_0.3.24_pre_upgrade`
- 0.3.53候选QMT文件备份：`D:\qmt_bridge_backup\20260922_0.3.53_candidate`

## 已知耦合点

qmt_gate直接导入：

- `bigqmt_signal_trader.xtquant_compat`
- `StockAccount`
- `XtQuantTrader`
- `XtQuantTraderCallback`
- `query_stock_asset/positions/orders/trades`
- `order_stock/cancel_order_stock`
- 行情、订阅和事件回调对象

qmt_gate还针对旧桥行为保留了本地适配：

- 行情主路径使用 `get_market_data_ex`；
- 分红因子兼容字典和DataFrame；
- 自己维护重连、事件去重和错误码解析；
- 对大额拆单只返回一个订单号做告警；
- policy依赖稳定的持仓、订单和成交字段。

升级不能只更新qmt_gate客户端，必须保证qmt_gate客户端、QMT端桥接策略和版本标记来自同一
固定提交。

## 与当前历史事故的关系

### 002906.SZ跨日假止损

此前出现过：policy前一日账本为4200股，大QMT日初返回2900股，policy把数量变化当成比例
调整，随后错误触发12%止损。

这不是单纯的xtquant_big_convert字段映射问题。它属于：

- 大QMT模拟柜台跨日持仓语义；
- policy `_roll_trading_day`；
- policy账本与日初柜台快照的对账策略。

任何升级方案都必须单独验证：没有成交事件但日初持仓变化时，不得自动按比例缩放 probe/cost，
也不得因此生成止损订单。

### 重连和重复事件

历史上曾出现重连失败导致多个 trader/listener 泄漏，恢复后同一订单/成交事件重复推送。qmt_gate
已有本地 finally 清理和事件去重；上游0.3.50也增加了connect失败时清理监听。第三方模型需要
判断两层清理是否互补、是否会改变事件时序。

## 候选升级中新增的qmt_gate保护

候选提交 `ca54c96` 中增加了：

1. 初始 `connect()` 抛异常时，qmt_gate保持HTTP服务存活并启动后台重连；
2. QMT POSITION关键字段缺失时，将数据完整性错误映射为HTTP 503，而非HTTP 422；
3. `/health`增加client/server bridge version、rpc_revision和match字段；
4. 客户端/服务端版本不一致时允许查询诊断，但下单/撤单fail closed；
5. Redis依赖约束为 `>=5,<8`；
6. 第一阶段QMT配置显式保持 `rpc_heavy_offload=False`。

这些改动目前没有部署在回退基线上，只保留在候选分支，等待新的审计结论。

## 第三方模型需要重点审计的问题

1. 0.3.24到0.3.53的RPC调度、heavy worker、LPOP退避、结算扫描是否会改变交易查询和
   事件时序？
2. qmt_gate现有重连、事件去重、订单身份和超时逻辑与上游新行为是否冲突？
3. Redis 8降到`redis<8`是否是当前QMT端和qmt_gate端都可接受的安全约束？
4. 3.6.8 QMT环境是否需要额外的导入、编译或依赖处理？
5. 版本门禁是否应阻止下单和撤单？版本未知时是否允许只读？
6. QMT端自动运行策略、策略重启和文件替换的顺序是否安全？
7. 002906跨日回滚问题是否应作为升级前置阻断条件？
8. 大额拆单、集合竞价撤单、300只批量行情边界是否需要保留旧限制？

## 建议的审计输出

请第三方模型输出：

- 是否建议升级到固定的0.3.53提交；
- P0/P1/P2问题清单；
- 必须修改的文件和不应修改的文件；
- 客户端/QMT端双端部署顺序；
- 离线、读-only、极小交易、重连、超时、拒单、部分成交和跨日测试矩阵；
- 明确的放行门槛和回滚条件；
- 哪些问题属于桥包，哪些问题属于policy或QMT柜台；
- 在没有通过门槛前不得执行的操作。

## 当前禁止事项

在新的审计方案确认前，不要：

- 合并候选分支；
- 修改QMT端文件；
- 启用heavy worker；
- 重新启用交易开关；
- 启用两个看门狗任务；
- 提交任何测试订单；
- 重写`download_history_data2`或其它无关性能逻辑。
