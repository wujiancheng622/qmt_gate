# xtquant_big_convert 0.3.53 升级落地方案

> 文档状态：已执行（2026-09-23）；历史方案，仅作实施范围与验收门槛参考，当前运行结论见 [`APPROVAL.md`](./test-evidence/xtquant-0.3.53-upgrade/APPROVAL.md)  
> 编写日期：2026-09-22（Asia/Shanghai）  
> 目标版本：`xtquant-big-convert v0.3.53`  
> 目标提交：`1a4647181b69c185b4b1a5430d37640d205e29d1`  
> 计划编写时的基线：client/server 均为 `0.3.24`；执行后的状态请以放行记录为准  
> 关联评审：[升级背景与当前状态](./xtquant_big_convert_upgrade_review.md)

## 1. 文档目的和执行边界

本文档供后续执行模型或工程师实施升级。它定义变更范围、实施顺序、验证证据、放行门槛和
回滚剧本，不表示已经批准执行。

整条目标链路是：

```text
大QMT模拟客户端
  -> QMT内置Python中的xtquant_big_convert服务端
  -> Redis RPC/事件通道
  -> qmt_gate
  -> policy
```

升级必须保证该链路的查询、行情、交易回报、订单身份、重连和跨日处理可用，并且任何不确定
状态都优先停止交易，而不是猜测成功或自动重试。

### 1.1 本方案包含

- 将外部客户端和QMT端服务端同步到同一固定提交；
- 固化Redis Python客户端版本；
- 完善qmt_gate的连接恢复、数据完整性和版本门禁；
- 增加policy跨日异常持仓保护；
- 执行离线、只读、模拟交易、故障恢复和跨日验证；
- 保存可复核的证据并完成一次回滚演练。

### 1.2 本方案不包含

- 跟踪或直接合并浮动的`upstream/main`；
- 启用新的交易策略或修改网格/止盈止损业务规则；
- 切换Redis、ZMQ等传输架构；
- 处理港股、信用账户或期权等当前未启用能力；
- 顺便重写历史下载、批量行情或其他无关性能逻辑；
- 把`002906.SZ`事故归因于桥包或宣称桥升级会自动修复事故。

## 2. 当前状态和目标状态

### 2.1 目录

| 项目 | 路径 |
|---|---|
| qmt_gate | `D:\src\qmt_gate` |
| policy | `D:\src\policy` |
| 0.3.24桥源码 | `D:\src\xtquant_big_convert` |
| 0.3.53候选源码 | `D:\src\xtquant_big_convert_0353` |
| QMT Python目录 | `D:\国金QMT交易端模拟\python` |
| 0.3.24回退备份 | `D:\qmt_bridge_backup\20260922_0.3.24_pre_upgrade` |
| 0.3.53候选备份 | `D:\qmt_bridge_backup\20260922_0.3.53_candidate` |

### 2.2 当前生产基线

| 项目 | 基线 |
|---|---|
| qmt_gate分支 | `feat/bigqmt-migration` |
| qmt_gate客户端 | 0.3.24 |
| qmt_gate实际导入 | `D:\src\xtquant_big_convert\src` editable源码 |
| QMT端服务端 | 0.3.24 |
| 外部Redis Python客户端 | 8.1.0 |
| QMT内置Python | 3.6.8 |
| qmt_gate交易开关 | `TRADING_ENABLED=False` |
| policy/qmt_gate | 停止 |
| Windows看门狗 | 禁用 |

### 2.3 目标状态

| 项目 | 目标 |
|---|---|
| client/server源码 | 同一固定SHA `1a464718...` |
| qmt_gate依赖 | 不再由旧editable源码遮蔽固定依赖 |
| 外部Redis Python客户端 | 锁定一个已验证的`>=5,<8`版本；首选`5.2.1` |
| QMT端redis-py | 保持终端自带版本，不升级 |
| `rpc_background_threads` | 第一阶段显式`False` |
| `rpc_heavy_offload` | 第一阶段显式`False`，后续作为独立变更评估 |
| 版本错配 | 健康诊断可用；下单和撤单fail closed |
| 数据损坏 | 返回503；不得变成空仓或0持仓 |
| policy跨日数量异常 | 标的停机待对账，不调整probe/cost，不产生订单 |

## 3. 总体决策

采用“**固定SHA、双端全量升级、分阶段放行**”，不采用选择性合并。

原因：0.3.29—0.3.53之间的请求去重、结算身份、事件监听、drain线程模型、行情自愈和异步
错误回报相互依赖。选择性摘取会形成上游没有测试过的代码组合。

升级分为两个独立审批点：

1. **允许部署候选**：只允许在交易关闭状态部署、启动和只读验证；
2. **允许交易放行**：必须满足本文全部P0门槛和验证矩阵。

当前默认状态为`NO-GO`。只有第12节的所有门槛通过后，才能改为`GO`。

## 4. 工作包和责任边界

| 工作包 | 仓库/组件 | 主要产物 | 是否为交易前置 |
|---|---|---|---|
| WP-01 制品固化 | xtquant_big_convert | 固定源码、wheel、文件manifest | 是 |
| WP-02 qmt_gate兼容 | qmt_gate | 依赖锁、版本门禁、503、重连保护 | 是 |
| WP-03 超时订单安全 | qmt_gate + policy | 未知结果对账与禁止盲重试 | 是 |
| WP-04 跨日持仓安全 | policy | `002906.SZ`回归与hold状态 | 是 |
| WP-05 离线验证 | 三个仓库 | 测试报告、skip审查 | 是 |
| WP-06 QMT双端部署 | QMT + qmt_gate环境 | 同SHA部署 | 是 |
| WP-07 只读与故障验证 | 完整链路 | 只读、重连、错配证据 | 是 |
| WP-08 模拟交易验证 | 完整链路 | 拒单、撤单、部分成交、超时证据 | 是 |
| WP-09 跨日观察 | policy + 完整链路 | 至少一个完整跨日证据 | 是 |
| WP-10 回滚演练 | 全系统 | 回滚计时、恢复对账 | 是 |

后续模型不得并行修改同一文件。建议WP-02、WP-03由同一个执行者串行完成；WP-04可在policy
仓库独立进行，但合并验证必须在固定qmt_gate候选之上完成。

## 5. 实施前冻结和预检

### 5.1 必须保持的安全状态

- `TRADING_ENABLED=False`；
- policy停止；
- qmt_gate停止；
- `QmtGateSupervisor`和`QmtPolicySupervisor`禁用；
- QMT桥策略停止自动消费RPC；
- 不提交、撤销或重试任何订单；
- 不清空Redis请求队列；
- 不覆盖QMT私有配置。

### 5.2 预检记录

执行者必须生成一份`preflight.json`，至少记录：

- 三个仓库的分支、HEAD和工作区状态；
- qmt_gate实际Python解释器；
- `bigqmt_signal_trader.__file__`、包版本和distribution版本；
- 外部redis-py版本；
- QMT端`version.py`版本和已加载路径；
- QMT账号类型（账号值脱敏）；
- Redis host/port/db（密码绝不写入证据）；
- policy、qmt_gate、QMT策略和看门狗状态；
- Redis RPC请求队列长度；
- QMT当日委托、成交、持仓和在途数量；
- policy数据库最近快照、成交游标和活动任务数量。

如果存在在途订单、无法解释的Redis请求、活动policy任务或不明进程，停止升级并人工处理。

### 5.3 工作区保护

qmt_gate和policy当前可能存在用户未提交修改。执行者必须：

- 不执行`git reset --hard`、`git clean`或覆盖式checkout；
- 先列出用户修改并判断是否与升级文件重叠；
- 为升级创建新分支或独立worktree；
- 不把运行配置、账号、密码或数据库提交到Git。

## 6. WP-01：固化0.3.53候选制品

### 6.1 源码身份

只接受：

```text
version = 0.3.53
commit  = 1a4647181b69c185b4b1a5430d37640d205e29d1
```

不能用tag解析结果替代SHA，不能在执行当天重新取`main`。

### 6.2 构建产物

从同一checkout产生：

1. qmt_gate外部Python使用的wheel或不可变Git依赖；
2. QMT端`bigqmt_signal_trader`完整目录；
3. `bigqmt_signal_trader_strategy.py`；
4. `bigqmt_signal_trader_redis_rpc_runtime.py`；
5. `BIGQMT_REDIS_DRYRUN.py`；
6. SHA-256文件清单`artifact-manifest.json`。

manifest至少包含：

```json
{
  "project": "xtquant-big-convert",
  "version": "0.3.53",
  "source_commit": "1a4647181b69c185b4b1a5430d37640d205e29d1",
  "files": {
    "relative/path.py": "sha256"
  }
}
```

### 6.3 Python环境

不要在旧editable环境上直接覆盖。推荐建立并验证一个并行候选环境，使旧0.3.24环境仍可回退。

候选环境必须证明：

- 实际导入路径不是`D:\src\xtquant_big_convert\src`；
- 实际源码对应固定SHA；
- `redis`解析为锁定版本而不是8.x；
- qmt_gate的服务启动脚本明确使用候选解释器；
- 回滚时可明确切回旧解释器，而不是现场重新安装旧依赖。

首轮建议将外部redis-py固定为`5.2.1`。如果执行者选择其他5.x—7.x版本，必须写明原因并
独立验证Redis重试和request_id去重行为。QMT内置Python中的redis-py不升级。

## 7. WP-02：qmt_gate兼容改造

候选提交`ca54c96`只能作为变更参考，不能直接视为完成版本。它仍是WIP，并且现有版本门禁只
比较`0.3.53`版本号，不足以证明两端来自同一SHA。

### 7.1 依赖锁定

目标文件：

- `pyproject.toml`
- `uv.lock`

要求：

- 桥依赖固定到完整提交SHA；
- redis-py小于8，且锁文件固定到一个明确版本；
- 不保留旧editable覆盖；
- 锁文件中桥源码提交必须是`1a464718...`。

### 7.2 运行时身份门禁

目标文件：

- `src/qmt_bridge/app/services/qmt_handler.py`
- `src/qmt_bridge/main.py`
- 对应测试文件

`/health`至少暴露：

- `connected`；
- `last_ping_at`、`stale_seconds`；
- client版本、client实际导入路径；
- server版本、server加载路径；
- `rpc_revision`；
- 期望的完整source SHA；
- client/server制品manifest标识；
- `bridge_version_match`；
- `write_ready`及不可写原因。

门禁规则：

```text
write_ready = connected
              AND client_version == 0.3.53
              AND server_version == 0.3.53
              AND source identity / manifest匹配
              AND rpc_revision匹配
              AND redis_client_version在批准范围
              AND TRADING_ENABLED=True
```

版本未知、字段缺失或不匹配时，默认`write_ready=False`。不得因为测试double缺少字段而在生产逻辑
中放行；测试必须显式构造匹配身份。

如果上游`get_deployment_info`不能返回完整SHA，执行者必须采用以下一种方案，并记录选择：

1. 扩展QMT端部署报告，返回构建时写入的`source_commit`和manifest ID；或
2. 固化并验证目标提交唯一的`rpc_revision`，同时用已加载包路径和文件manifest补强。

单纯比较`client_version == server_version == 0.3.53`不满足本方案。

### 7.3 写接口fail closed

下列操作进入底层trader之前必须检查`write_ready`：

- 下单；
- 撤单；
- 后续新增的任何交易型RPC。

错配期间允许：

- `/health`和版本诊断；
- 资产、持仓、委托、成交等只读对账接口，但响应应包含或日志应明确标记版本错配；
- 如果只读协议也无法安全解释，则该接口返回503，不能伪造空结果。

### 7.4 初始连接和重连

保留候选分支的方向，但补足以下验收：

- 初始`connect()`抛异常时HTTP服务仍能启动；
- `connected=False`、`write_ready=False`；
- 只启动一个重连线程；
- 失败trader始终`stop()`；
- 重连采用新trader并重新读取部署身份；
- 版本错配的新trader可以被用于诊断，但不能写；
- 重连成功后先订阅、建立版本门禁，再补回订单/成交；
- 补回失败时明确告警，不得声称恢复完整；
- 多次失败不会增长线程数、Redis pubsub连接数或事件倍数。

### 7.5 持仓完整性

以下情况必须返回503：

- RPC异常；
- 返回`None`；
- POSITION缺少`stock_code`或数量关键字段；
- 数量无法转换为有效数值；
- 同一证券出现不能解释的冲突记录。

以下情况是合法响应：

- 明确的空列表，表示真实空仓；
- 数量为0但对象形状完整且业务契约允许的记录。

policy必须把503视为“本轮不可决策”，不能转换为空仓。

### 7.6 分红因子兼容

0.3.24可能返回字典，0.3.53可能返回DataFrame。qmt_gate对外必须统一为既有SDK响应：

- columns顺序稳定；
- timestamp单位稳定；
- NaN/NumPy标量可JSON序列化；
- 空DataFrame和空字典语义一致；
- 不能把DataFrame真假判断写成`if raw`。

### 7.7 行情语义

继续使用`get_market_data_ex`，保留现有周期白名单、分钟窗口扩展和placeholder告警。

首轮显式关闭`rpc_heavy_offload`，原因是本次先验证正确性，不把调度时序变化混入升级。待整条
链路稳定后，可另开变更单验证heavy worker。

必须特别验证：

- 1m、1d、1w/1mon当前未完成K线；
- `time`字段单位和上海时区索引；
- `preClose`、`suspendFlag`等新增/补齐列；
- placeholder自愈是否触发下载并改变延迟；
- 单只和100只批量调用；
- 300只调用仍按既有限制处理，不因升级取消保护。

## 8. WP-03：订单超时和身份安全

这是候选提交尚未完整解决的P0项。

### 8.1 风险

qmt_gate的HTTP超时只会终止等待，不能保证底层线程或QMT没有随后下单。policy如果收到超时后
生成新的唯一remark重试，可能形成两笔真实委托。

### 8.2 必须实现的状态

订单提交至少区分：

- `CONFIRMED`：取得可验证的订单身份；
- `REJECTED`：确定未建单；
- `UNKNOWN`：超时或连接中断，结果待查；
- `RECONCILED`：UNKNOWN经查询后确定结果。

### 8.3 最低安全规则

- 提交前持久化trace/request/remark身份；
- UNKNOWN状态不得用新remark自动重试；
- 先按request_id、完整remark、证券、方向和提交时间窗口查询；
- 查询到一笔时绑定其order_id；
- 查询到多笔时立即停止该标的并人工对账；
- 查询不到时保持UNKNOWN，直到超过人工定义的对账窗口；
- qmt_gate重连补回事件必须能够关闭UNKNOWN状态；
- 同一逻辑订单的HTTP响应、ORDER_REPORT、TRADE_REPORT只能记账一次。

可以评估上游`order_stock_result()`或`query_execution_snapshot()`，但不得为了使用新API而破坏
qmt_gate现有SDK契约。新增字段应保持向后兼容。

## 9. WP-04：policy跨日持仓安全

目标位置：

- `D:\src\policy\src\qmt_policy\strategy\policy_strategy.py`
- `_roll_trading_day`及相关持仓同步逻辑；
- policy对应测试。

### 9.1 硬性不变量

当满足以下条件时：

```text
previous_ledger_qty != broker_opening_qty
AND no matching trade event explains the difference
```

policy必须：

- 不调用`_apply_front_adjustment`；
- 不修改`p_probe`；
- 不修改`p_cost`和`cost_total`；
- 不调整预算和grid_state；
- 不生成止损、止盈、加仓或减仓订单；
- 将标的置于`rollover_guard`或等价的`RECONCILIATION_HOLD`；
- 记录旧数量、新数量、成交游标、最后交易日和价格基准；
- 要求人工或权威公司行为证据解除。

数量差异本身不能作为送转比例证据。

### 9.2 必须新增的回归

至少覆盖：

1. 精确复现`002906.SZ`：4200→2900、无成交，probe/cost不变、无订单、标的停机；
2. 4200→2900且有完整卖出成交，按成交账本正常更新，不触发比例调整；
3. 数量不变的普通跨日不受影响；
4. qmt_gate持仓接口503时不执行跨日调整；
5. 柜台暂时返回空列表后恢复时不重置持仓；
6. 存在权威公司行为因子时，只按经过验证的因子调整；
7. 调整因子与数量比不一致时fail closed；
8. hold状态重启恢复后仍保持hold，不因进程重启自动解除。

### 9.3 放行关系

该修复是桥升级交易放行的前置条件。即使桥的所有测试都通过，该回归未通过仍是`NO-GO`。

## 10. WP-05：离线验证

### 10.1 xtquant_big_convert

- 在隔离环境运行官方完整测试；
- 目标结果基线为`2323 passed, 5 skipped`；
- 5个skip逐项记录测试名、原因和是否涉及当前Redis/交易路径；
- QMT部署文件用QMT Python 3.6.8执行语法编译；
- 不在QMT内置Python中升级redis-py或其他依赖。

### 10.2 qmt_gate

- 现有168项全部通过；
- 候选4项升级回归全部通过；
- 增加本方案要求的SHA门禁、合法空仓、DataFrame分红、超时UNKNOWN、重连不泄漏测试；
- 使用真实0.3.53客户端源码运行，而不是mock全部桥接口；
- 测试输出保存JUnit和完整文本。

### 10.3 policy

- 现有功能测试全部通过；
- 既有5项`spec_review`差异单列，不得混入升级失败；
- 新增第9节所有跨日回归；
- qmt_gate 503、版本错配和订单UNKNOWN路径全部验证不交易。

### 10.4 离线放行条件

- 没有新增失败；
- 没有关键测试被skip或xfail；
- 没有测试通过依赖真实账号、现场Redis缓存或执行顺序；
- 所有测试报告包含代码SHA、Python版本、依赖锁摘要和开始/结束时间。

## 11. WP-06—WP-09：部署与在线验证

### 11.1 正式部署顺序

全部服务停止后执行：

1. 再次确认policy、qmt_gate和两个看门狗停止；
2. 确认QMT没有在途订单，Redis请求队列没有未知写请求；
3. 校验0.3.24回退备份完整性和哈希；
4. 完整退出大QMT终端，确保Python模块缓存释放；
5. 将旧桥包移出QMT Python搜索路径后再复制候选完整包，避免新旧文件混合；
6. 替换三个受控顶层文件；
7. 保留并校验以下现场文件，不覆盖：
   - `bigqmt_signal_trader_local_config.py`；
   - `BIGQMT_GATE.py`等本地加载文件；
   - 账号、Redis凭据和券商配置；
8. 在现场配置中显式设置`rpc_background_threads=False`和`rpc_heavy_offload=False`；
9. 使用候选解释器启动qmt_gate，但保持`TRADING_ENABLED=False`；
10. 启动大QMT并确认是模拟账号；
11. 以终端要求的运行模式启动桥策略；
12. 等待qmt_gate连接并核对双端身份；
13. policy继续停止，进入只读验证。

不得在QMT运行期间覆盖包文件，也不能只点“重新运行策略”代替终端完整重启。

### 11.2 只读验证

必须对以下接口保存请求、响应摘要、耗时和业务断言：

- health和deployment info；
- 资产；
- 持仓；
- 全部委托和可撤委托；
- 成交；
- 单证券tick；
- 1m、1d和批量K线；
- 合约详情；
- 板块降级能力；
- 历史交易日期和未来交易日历；
- 分红因子。

只读阶段的通过标准：

- client/server/manifest身份一致；
- Redis外部客户端不是8.x；
- 所有关键字段类型正确；
- 无静默空仓、假0持仓或不可解释的NaN；
- QMT持仓、委托、成交与qmt_gate响应一致；
- 连续观察期间没有队列增长、线程增长或重复事件；
- 没有任何新订单或撤单。

### 11.3 故障和重连验证

仅在交易关闭状态进行：

1. 停止桥策略，观察qmt_gate进入`connected=false/write_ready=false`；
2. 确认只读诊断仍可访问；
3. 恢复桥策略；
4. 确认只有一个trader和一个有效监听；
5. 确认订阅恢复；
6. 确认订单/成交补回不重复；
7. 重复至少三轮，线程和Redis连接数不增长；
8. 模拟client/server错配，确认下单和撤单在本地被拦截；
9. 模拟Redis不可达，确认LPOP退避不拖垮adjust节奏；
10. 恢复Redis后确认陈旧写请求不会执行。

### 11.4 模拟交易验证

进入本阶段需要用户单独确认。必须再次确认：模拟账号、交易开关、测试标的、最大数量和测试时间。

按以下顺序执行，每一步通过后才能进入下一步：

1. 本地参数拒绝，不到达QMT；
2. 模拟柜台拒单，验证单一错误回报；
3. 最小数量、远离成交价的限价挂单；
4. 撤销该订单并回查最终状态；
5. 最小数量可成交单；
6. 部分成交场景；
7. 下单响应超时但服务端可能成功的注入场景；
8. 成交期间断开并恢复桥；
9. 每一步完成后对账QMT、qmt_gate和policy账本。

安全要求：

- 使用明确的模拟柜台；
- 数量和金额有硬上限；
- 每次只允许一个逻辑订单；
- remark和trace ID唯一且预先记录；
- 任何意外成交、重复事件或UNKNOWN多单立即停止后续测试；
- 不自动撤销或补单，由观察者确认当前状态后决定。

### 11.5 跨日验证

至少观察一个完整的收盘—午夜—次日开盘周期：

- 收盘前冻结三层持仓、成交、订单和游标；
- 记录QMT日终和自动重启行为；
- 次日先查询后启动policy决策；
- 验证无成交时持仓数量不应异常变化；
- 如数量变化，policy必须进入hold且不调整probe/cost；
- 09:30前后无重复订单、旧事件或假止损；
- 次日收盘再次完成三层对账。

仅完成一次盘中测试不能替代跨日验证。

## 12. 最终放行门槛

以下条件必须全部满足：

- [ ] 目标源码完整SHA为`1a464718...`；
- [ ] client/server由同一manifest构建；
- [ ] QMT端不存在0.3.24/0.3.53混合文件；
- [ ] qmt_gate实际导入候选环境，不受旧editable路径遮蔽；
- [ ] 外部redis-py版本固定且小于8；
- [ ] QMT端redis-py未被升级；
- [ ] `rpc_background_threads=False`；
- [ ] `rpc_heavy_offload=False`；
- [ ] qmt_gate完整测试和新增升级测试通过；
- [ ] policy完整测试和`002906.SZ`回归通过；
- [ ] 关键skip已审查；
- [ ] 双端身份门禁在错配时阻止下单和撤单；
- [ ] 持仓损坏返回503，合法空仓仍返回200；
- [ ] 分红因子dict/DataFrame双形状兼容；
- [ ] 订单超时不会触发盲目重试；
- [ ] 三轮重连没有线程、连接或事件泄漏；
- [ ] 拒单、撤单、部分成交和超时场景通过；
- [ ] 至少一个完整跨日周期通过；
- [ ] 三层持仓、订单、成交、现金和成本一致；
- [ ] 回滚演练成功；
- [ ] 用户或指定审批人书面确认GO。

任一项未通过，保持`TRADING_ENABLED=False`，不得启用policy或看门狗。

## 13. 回滚方案

### 13.1 自动触发回滚的条件

- client/server/manifest任一不一致；
- 出现未知或重复委托；
- 持仓错误被转换为空仓或0；
- 订单/成交事件重复、丢失或无法关联；
- Redis恢复后执行陈旧请求；
- qmt_gate持续断连或重连资源增长；
- policy修改了无成交数量异常下的probe/cost；
- 出现无法解释的仓位、现金或成本差异；
- 无法证明QMT加载的是完整0.3.53制品。

### 13.2 停止顺序

1. 停止policy，阻止新决策；
2. 关闭qmt_gate写入口并停止qmt_gate；
3. 保持看门狗禁用；
4. 记录QMT当前持仓、委托、成交和在途状态；
5. 记录Redis请求队列和未完成request_id；
6. 停止QMT桥策略；
7. 完整退出QMT终端。

不要盲目清空Redis。特别是回滚后的0.3.24缺少新版的部分过期请求保护；如果请求队列里还存在
状态变更请求，直接启动0.3.24可能消费陈旧订单。

### 13.3 Redis队列处理

恢复0.3.24前必须确认请求队列中没有状态变更请求。

如果存在未知请求：

- 导出并保存原始队列证据；
- 解码method、request_id、创建时间和账号；
- 不启动任何桥服务；
- 由用户确认是否将整个队列原子迁移到隔离key；
- 不允许执行模型自行删除或丢弃请求。

### 13.4 恢复步骤

1. 校验`D:\qmt_bridge_backup\20260922_0.3.24_pre_upgrade`；
2. 从QMT Python搜索路径移除0.3.53包；
3. 恢复0.3.24完整包和顶层文件；
4. 恢复原QMT配置并核对哈希；
5. 将qmt_gate启动器切回保留的0.3.24环境；
6. 恢复原锁定依赖，包括旧Redis Python客户端；
7. 启动QMT并验证server=0.3.24；
8. 启动qmt_gate并验证client/server=0.3.24；
9. policy保持停止；
10. 对账资产、持仓、订单、成交、在途请求和policy账本；
11. 逐笔处理升级期间的UNKNOWN订单；
12. 对账完成后才允许启动policy观察模式；
13. 看门狗最后恢复。

回滚到旧代码不等于自动恢复交易。回滚后仍需要独立的对账和GO审批。

## 14. 证据目录和交付物

建议使用：

```text
docs/test-evidence/xtquant-0.3.53-upgrade/
  00-artifact-manifest.json
  01-preflight.json
  02-upstream-tests.txt
  03-upstream-tests.xml
  04-qmt-gate-tests.txt
  05-qmt-gate-tests.xml
  06-policy-tests.txt
  07-policy-tests.xml
  08-python36-compile.txt
  09-deployment-manifest.json
  10-readonly-checks.json
  11-reconnect-checks.json
  12-version-mismatch-checks.json
  13-simulated-trade-checks.json
  14-cross-day-checks.json
  15-final-reconciliation.json
  16-rollback-drill.json
  APPROVAL.md
```

每份证据必须包含：

- 时间和时区；
- 执行人或模型标识；
- 仓库SHA和依赖版本；
- 命令或操作步骤；
- 退出码；
- 原始结果摘要；
- 明确的pass/fail判断；
- 未覆盖范围。

不得把账号、Redis密码、API凭据或完整个人路径凭据写入证据。

## 15. 给后续执行模型的任务清单

### Task A：准备候选分支

- 从干净的`feat/bigqmt-migration`基线创建新分支；
- 参考而非盲目合并`upgrade/xtquant-big-convert-0.3.53`和`ca54c96`；
- 保留用户未提交修改；
- 更新评审文档中仍引用0.3.52的旧内容。

完成标准：差异只包含升级相关代码、测试、锁文件和文档。

### Task B：补强qmt_gate

- 完成第7、8节；
- 增加完整SHA/manifest门禁；
- 删除或修正“缺少门禁字段即可放行”的测试便利逻辑；
- 增加合法空仓、分红双形状、UNKNOWN订单和重连资源测试。

完成标准：版本错配、身份未知、持仓损坏和订单UNKNOWN均fail closed。

### Task C：修复policy跨日安全

- 完成第9节；
- 精确复现4200→2900事故；
- 保持正常成交和正常跨日路径不回归；
- 将hold状态持久化和展示给监控端。

完成标准：没有成交解释的数量变化不会改变锚点、成本或产生订单。

### Task D：构建和离线验证

- 生成同SHA双端制品；
- 运行第10节全部测试；
- 保存证据；
- 审核5个skip。

完成标准：离线门槛全部通过，制品manifest可复核。

### Task E：停机部署和只读验收

- 取得用户明确批准；
- 按第11.1节部署；
- 完成只读、错配和重连测试；
- 不启用交易。

完成标准：完整链路只读稳定，三轮重连无资源增长。

### Task F：模拟交易和跨日

- 再次取得交易测试批准；
- 严格按第11.4和11.5节执行；
- 完成三层对账；
- 完成回滚演练。

完成标准：第12节全部勾选，形成GO/NO-GO记录。

## 16. 禁止事项

- 禁止依赖浮动`main`或`>=0.3.53`；
- 禁止单边升级；
- 禁止只核对版本号而不核对制品身份；
- 禁止在旧editable环境上假设固定依赖已生效；
- 禁止在QMT运行时覆盖Python文件；
- 禁止覆盖本地账号、Redis配置和加载器；
- 禁止升级QMT内置redis-py；
- 禁止在首轮升级同时启用heavy worker；
- 禁止把持仓异常变成空仓；
- 禁止在订单超时后自动换remark重试；
- 禁止把4200→2900数量比当作复权因子；
- 禁止未经用户确认发送或撤销测试订单；
- 禁止在对账和跨日验证完成前恢复看门狗；
- 禁止为了回滚直接清空Redis队列；
- 禁止把测试通过表述为所有生产路径已验证。

## 17. 最终GO/NO-GO模板

```text
Change: xtquant-big-convert 0.3.24 -> 0.3.53
Target SHA: 1a4647181b69c185b4b1a5430d37640d205e29d1
Decision: GO / NO-GO

Artifact identity: PASS / FAIL
Offline tests: PASS / FAIL
Read-only full chain: PASS / FAIL
Version mismatch fail-closed: PASS / FAIL
Reconnect/leak test: PASS / FAIL
Rejected/cancel/partial-fill test: PASS / FAIL / NOT RUN
Timeout reconciliation: PASS / FAIL
002906 cross-day regression: PASS / FAIL
Observed cross-day run: PASS / FAIL / NOT RUN
Rollback drill: PASS / FAIL
Final reconciliation: PASS / FAIL

Open P0:
- ...

Open P1 accepted by:
- ...

Approver:
Approved at:
Evidence directory:
Rollback package:
```

只要存在未关闭的P0、未运行的关键交易/跨日测试或无法解释的账本差异，最终决定必须为
`NO-GO`。
