# 交给第三方模型的升级审计提示词

你是一名负责量化交易基础设施变更评审的高级工程师。请对下面这套系统做“只读审计”，
不要执行任何命令、不要修改文件、不要安装依赖、不要重启服务、不要下单或撤单。

## 审计目标

评估是否可以把当前生产基线从 `xtquant-big-convert 0.3.24` 升级到官方固定提交：

```text
v0.3.53
1a4647181b69c185b4b1a5430d37640d205e29d1
```

并设计一套可审计、可回滚、不会误交易的实施方案。

## 当前系统

```text
policy -> qmt_gate -> xtquant_big_convert -> Redis -> 大QMT策略 -> 大QMT模拟柜台
```

目录：

- qmt_gate：`D:\src\qmt_gate`
- policy：`D:\src\policy`
- 本地桥源码：`D:\src\xtquant_big_convert`
- 候选桥源码：`D:\src\xtquant_big_convert_0353`
- QMT Python：`D:\国金QMT交易端模拟\python`
- 回退备份：`D:\qmt_bridge_backup\20260922_0.3.24_pre_upgrade`

当前回退基线：

- qmt_gate分支：`feat/bigqmt-migration`
- client版本：0.3.24
- QMT端版本：0.3.24
- qmt_gate实际导入本地editable源码：`D:\src\xtquant_big_convert\src`
- Redis客户端：8.1.0
- `TRADING_ENABLED=False`
- qmt_gate/policy当前暂停；两个Windows看门狗任务暂时禁用。

候选升级曾经做到过：

- qmt_gate现有168项测试 + 4项升级回归全部通过；
- 官方候选测试2323 passed、5 skipped；
- QMT Python 3.6.8编译通过；
- qmt_gate只读检查通过，曾看到client/server均为0.3.53；
- 没有发送测试订单；之后已完整回退。

## 已知业务事故

`002906.SZ`曾发生：policy前一日账本4200股，QMT次日返回2900股，policy把数量差异误判为
比例调整，触发了假的12%止损。

这条事故不能简单归咎于桥包。请把它作为独立的policy跨日安全问题，要求升级方案必须提供
回归测试：没有成交事件但日初数量变化时，不得自动缩放probe/cost，不得生成止损订单。

## 请重点分析

### A. 上游0.3.53稳定性变化

- heavy read worker是否会改变QMT adjust/tick_app时序；
- Redis不可达时LPOP退避是否会影响请求可靠性；
- settlement slow request日志是否只增加观测、不改变交易语义；
- 上游0.3.42-0.3.52的订单身份、重连、异步拒单、行情自愈改动是否与现有适配兼容。

### B. qmt_gate耦合和候选代码

审查 `qmt_gate/src/qmt_bridge/app/services/qmt_handler.py` 对以下契约的依赖：

- `XtQuantTrader`、`StockAccount`、回调类；
- positions/orders/trades对象字段；
- `get_market_data_ex`、`get_full_tick`、`get_divid_factors`；
- `order_stock`、`cancel_order_stock`及其超时/结算行为；
- 断线重连、事件去重和订单身份。

候选分支中的额外保护包括：connect异常仍启动重连、持仓数据错误返回503、client/server版本
门禁、Redis<8。请逐项判断必要性、误报风险和测试缺口。

### C. 部署和回滚

必须同时考虑：

- qmt_gate外部Python环境；
- QMT内置Python 3.6.8；
- QMT顶层策略文件必须真正重启，不能只热加载；
- QMT端本地账号/Redis配置不能被覆盖；
- client/server必须固定到同一SHA；
- 备份目录必须在QMT Python搜索路径外；
- 任何版本不一致时，查询可诊断但下单/撤单应fail closed。

## 必须给出的结果

请按以下结构回答：

1. 事实核对：哪些版本、提交、测试数字可以从仓库/日志直接证明；
2. 升级收益：按稳定性、正确性、可观测性分类；
3. 风险清单：按P0/P1/P2分级，说明触发条件和后果；
4. 兼容性结论：哪些API/字段/时序可能破坏当前qmt_gate或policy；
5. 推荐方案：全量升级、选择性合并或暂缓，并说明理由；
6. 验证矩阵：离线、只读、拒单、撤单、部分成交、超时、重连、版本错配、跨日；
7. 放行门槛：每项必须是可观察、可复现的条件；
8. 回滚方案：明确停止顺序、备份、恢复和重新对账步骤；
9. 不应执行的动作：在审计结论前列出禁止事项。

## 约束

- 不要把“测试通过”误写成“所有生产路径已验证”；
- 不要把`002906.SZ`跨日问题说成桥包已经修复；
- 不要建议直接跟踪`upstream/main`；
- 不要建议只升级客户端或只替换QMT端；
- 不要执行任何外部写入、服务重启或交易操作；
- 如果证据不足，请明确写“未证实”，不要猜测。
