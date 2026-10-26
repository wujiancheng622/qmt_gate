# QMT 内置 Python 3.6 → 3.12：对新桥的影响与迁移步骤（2026-10-25）

来源：迅投《QMT python 版本升级操作流程》PDF（14 页），原件存 `docs/upgrade/vendor/迅投QMTPython版本升级3.12操作流程_20261025.pdf`，文字版 `vendor/qmt_py312_upgrade_20261025.txt`。QMT 客户端 2.1.33.0；`bin.x64/python312`（3.12.10）。

**当前状态（10-25 21:34 用户切换并重启后）**：已切到 3.12——QMT 进程 `XtItClient` 加载的是 `PythonFormula312.dll` 与 `bin.x64\python312\python312.dll`，没有 3.6 的 python dll。核心 0.3.71 已加载、8001/8002 `/health` 正常、版本匹配。启动日志有一条 `order identity journal read segment: PermissionError: Forbidden fileIO: ...\python\state\order_identity\...`（见下文"未决"）。读写路径都还没有在 3.12 下做功能测试。

## 一、文档逐节内容

| 节 | 内容 | 对我们 |
|---|---|---|
| 1 全新安装 | 选 py3.12 → 下载 python 库 → 保存 → 重启 → 新增策略并加到模型交易界面运行 | 我们是覆盖安装，按 2.1 |
| 2.1 覆盖安装用 py3.12 | 同上；3.12 是**可选库包**（`python312x64_2026-10-23.zip`），3.6 文件仍在 | 已执行。原 `QMT_RO_PIPE_DEMO` 未重建也能运行 |
| 2.2 回到 py36 | 选 py36 → 确定 → 重启 | 回退路径，10-25 已实测 py36 在 2.1.33.0 可用 |
| 3 接口变更（唯一一节） | `ContextInfo.get_market_data`、`get_financial_data`、`get_top10_share_holder`：**多股票且多日期**时返回值由 `pandas.Panel` 改为列二级索引（股票/字段）的 `DataFrame` | 见第二节 |
| 3.1 变动总览 | `p.items/major_axis/minor_axis/major_xs/minor_xs/to_frame/swapaxes`、`isinstance(x, pd.Panel)` 失效；`df['代码']`、`df['代码']['close']` 写法不变 | 我们没有任何代码对 QMT 返回值用这些写法 |
| 3.2 各接口示例 | 三个接口的新旧返回形状；十大股东单元格内仍是 list | 不调用这三个接口 |
| 3.3 取数对照 | 旧写法→新写法对照（`get_level_values(0)`、`xs(date).unstack()`、`xs('close', level=1, axis=1)` 等） | 无需改动 |
| 3.4 常见报错 | `AttributeError: 'DataFrame' object has no attribute 'major_xs'/'items'`、`module 'pandas' has no attribute 'Panel'` | 以后遇到这几种报错，先查是否碰到这三个接口 |
| 3.5 迁移建议 | 全局搜索 Panel 写法；只用 `data[股票][字段]` 的不用改 | 已搜索，见下 |

**文档没有写任何接口参数变化**，只有返回类型变化。

## 二、变化落在哪里，对我们有没有影响

这个变化是在 QMT 自带的 Python 包装层 `python/_PyContextInfo.py` 里实现的（3.6 与 3.12 共用同一个文件，10-14 版）：`_pd_data()` 按 pandas 版本选择——pandas < 0.25 用 `Panel`，否则用 `pandas.concat(..., axis=1)` 生成二级列索引 DataFrame，首次触发时打印 `[INFO]pandas.Panel已废弃，由MultiIndex DataFrame代替`。用到 `_pd_data` 的只有 `get_market_data`（多股票+有时间范围/count 分支）、`get_financial_data`、`get_top10_share_holder`。

我们实际调用 QMT 的路径：

| 网关功能 | 核心实际调用的 ContextInfo 接口 | 是否经过 pandas | 影响 |
|---|---|---|---|
| K 线/历史行情（`get_market_data_ex`，8002 主要功能） | `get_market_data_ex_ori` → C++ `context.get_market_data2` 原始 dict，核心自己转 JSON（`_raw_market_data_payload` 不用 pandas） | 否 | 无 |
| 同上，`_ex_ori` 不存在时的兜底 | `get_market_data_ex`，再不行才 `get_market_data` | 是 | 不会走到：本机 `_ex_ori` 存在 |
| 月/季/半年/年线救援（上游 #237，仅当主路径为空） | `get_market_data`，**每次只问一只股票** | 单股票分支返回普通 DataFrame | 文档说的变化只在多股票时发生，无影响 |
| 全推行情/快照 | `get_full_tick` → C++ | 否 | 无 |
| 除权因子 `get_divid_factors` | C++ 直通 | 否 | 无 |
| 交易日历 `get_trading_dates` | C++ 直通 | 否 | 无 |
| 合约信息 `get_instrument` | `get_instrumentdetail` | 否（字段字典） | 无 |
| 板块 `get_stock_list_in_sector/get_sector_list` | 直通 | 否 | 无 |
| 财务、十大股东 | 核心未开放（`build_qmt_core.py` 的 READ_METHODS 不含），网关无此接口 | — | 无 |
| 账户/持仓/委托/成交、下单撤单（8001） | `get_trade_detail_data`、`passorder`、`cancel` 等 | 否 | 文档未涉及；另有 PermissionError 待查 |

核心里旧的 Panel 处理代码（`redis_rpc.py` 的 Panel→JSON 信封、`_single_code_frame` 的 Panel 分支）在 pandas 3 下不会再被触发，也不会出错。

网关进程本身（8001/8002 的 FastAPI）跑在网关自己的 Python 环境里，不受 QMT 切 3.12 影响。

**结论**：文档里的接口变化对 8002 的查询功能**没有影响**。8002 剩下的风险不来自文档，而是来自"整个 QMT 内 Python 换成 3.12.10 + pandas 3.0.2 + numpy 2.4.4"，需要用 `query_smoke.py`/`query_stress.py` 实测一次再下定论。

## 三、文档没写、但实际不同的地方

- 3.12 环境：Python 3.12.10、pandas 3.0.2、numpy 2.4.4（3.6 环境是 pandas 0.22、numpy 1.x）、xtquant 250807（网关侧是 250516）、无 redis/zmq/msgpack/dbutils/pytest。
- 核心用 3.12.10 解析通过；没有 3.12 已移除的标准库用法；redis/zmq 等只在管道模式不走的分支里 import。
- **3.12 下 QMT 限制策略读写文件**：启动时读 `python\state\order_identity\<账户哈希>\*.jsonl` 被拒（`Forbidden fileIO`）。这是无 Redis 部署的"订单身份 journal"，用于 QMT 重启后恢复"哪笔委托属于哪个策略"。只影响 8001 的重启恢复，是否连写入也被拒未验证。

## 3.12 下 8002 实测（10-25 22:0x，周日静态数据，只读）
- `query_smoke.py 127.0.0.1:8002`：26/26 PASS（tick、合约、日历、1d/1m/5m K 线、长区间、新股、批量、除权、板块、下载）。
- `query_stress.py`：10/10 PASS（沪深300×10年日线 716,096 行 bad=0；12 线程 240 次混合查询全 200；1m 长区间 5.8 万根；错误提示 5 项）。
- `query_integrity.py`：300 只、717,288 行，仅 600837.SH、601989.SH 被标出——均已合并退市，与 3.6 下 10-19/10-21 基线相同。
- QMT 进程线程数测前 274 → 测后 276（无连接堆积）；`/health` 正常。
- 结论：8002 在 3.12 + QMT 2.1.33.0 下查询功能正常，与 3.6 基线一致。未覆盖：交易时段的实时行情推送。

## 3.12 下 8001 只读核对（10-25 周日）
- `/api/v1/assets|positions|orders|trades` 全 200（<0.1s）；资产 cash/market_value/total_asset 正常；委托/成交 0 条（周日柜台只报当日，正常）。
- 持仓 12 只与共享账本 `instruments` 逐只一致（含 002236 3700、600660 200 UNASSIGNED）；`control.blocked=0`；数量字段为 `int`，满足账本 `type(qty) is int` 严格校验。

## `Forbidden fileIO` 的实际影响（读 0.3.71 源码）
- 被拒的是核心的"订单身份小账"（`order_identity_journal.py`：委托备注 → 策略名，7 天过期），只用于 QMT 重启后给委托/成交回报填 `strategy_name`。
- 写入接口 `append` 约定"失败返回 False、绝不抛异常"，`PermissionError` 属 `OSError` 被捕获并限频告警——**不会挡住下单**。
- 网关只把 `strategy_name` 原样透传，**归属判断全靠网关自己的共享账本**（`shared_account.sqlite3` 的 intents/children 按备注和委托号），Policy 也不用它。所以这条报错对我们的归属和账务预计没有影响；周一首笔模拟单看是否出现写入告警、重启带在途单测试时确认归属正常即可。不必改核心。

## 四、未决
1. `Forbidden fileIO`：分析见上，预计无影响、不改核心；交易日用"重启带在途单"测试确认。
2. 8002：已实测通过（见上）；交易时段再看一次实时行情推送。
3. 8001：账户/持仓/委托/成交只读核对；交易日盘中模拟买、卖、撤、部分成交、T+1 拒绝、Policy 全套、QMT 重启带在途单。
4. 回退：系统设置选 py36 → 重启 QMT。

## 五、上游 0.3.73 备份（10-25 决定暂不升级）
上游已停止更新（最后提交 10-24 "公开传输方案与自动登录功能已被券商禁止、项目不再更新"）。完整历史已存入 `D:\src\xtquant_big_convert` 并推送到 GitHub fork `wujiancheng622/xtquant_big_convert`：分支 `upstream-final-0.3.73`（= 上游 main `06e7f35`），标签 `v0.3.54`…`v0.3.73`（`v0.3.71` = `07642cd` 为当前部署，`v0.3.73` = `a4a9c2a`）；另有 bundle `data/upstream_mirror_20261025/xtquant_big_convert_full_20261025.bundle`。0.3.72 的改动只在客户端（网关侧）管道连接管理，QMT 内服务端代码不变；我们的线程池线程不退出，触发不到它修的泄漏。以后若因其他原因重建核心，可顺带升到 0.3.73。

## 2026-10-26 交易日实测（3.12 + QMT 2.1.33）
- **沪市市价单失效（已修）**：QMT 2.1.33 的消息日志 `证券 [SH…] 对手方最优价格委托 无效, 无法下单!`——沪市拒绝 xtquant 价格类型 42/43/44/45 与 12（涨跌停价），委托不产生，网关表现为 UNKNOWN。独立 `passorder` 探针（`QMT_PRTYPE_DEMO`，不经桥）：沪市股票/ETF/科创板接受 5(最新价)、11(限价)、14(对手价)、15(自动盘口)；深市 44 正常。与 Python 版本无关。修复：沪市价格 0 → 价格类型 14，深市保持 44（提交 6e17a96）；网关实测 601288/510310 市价买成交、手续费按规则。
- 通过：卖出 T+1 残留 4 笔（手续费与规则一致）、跨策略/重复/T+1/撤单竞争、事件流隔离（`CORE_EXEC_HINT`，错 token 拒绝）、两策略并发 working/fill/sell_t1、实时快照随盘更新（8001/8002）、沪市 ETF/科创板/深市 14 号类型。
- 事故：探针买了 Policy 已登记的 688981（账本 0 股），账本自锁；经批准备份后把该标的改 UNASSIGNED 并清锁（`transfers` 有审计行，备份 `data/py312_20261026/`）。教训：探针标的必须先对照 `instruments` 全表。
- 压力测试 15 分钟中途停止：10:55:59 一笔撤单柜台约 3.2 秒才确认，网关等待窗口内未确认 → 按设计停写（`write_ready=false`），之后撤单全 503；重启 8001 恢复。遗留 159919 的 2800 号单柜台仍挂着（网关未发出撤单），需在 QMT 手动撤或收盘后自然失效。压力脚本的标的清单里有 sim_rot 不拥有的代码（512880/588000），会产生"unowned"409，属脚本问题。
- 未测：QMT 重启带在途单（需你重启 QMT）、部分成交（柜台一次成交完，造不出）、压力测试完整 15 分钟、Policy 沪市买卖在真实触发下的表现。
- **QMT 重启带在途单（11:13 重启）通过**：重启前 sim_grid(3122)/sim_rot(3123) 各一笔远价买单在柜台挂着；重启后两笔备注和归属正确、账本 refresh 为 ACTIVE（BROKER_ORDER_STILL_WORKING）、撤单成功变 DONE，预留 0、无 UNKNOWN、账本无锁。
- `Forbidden fileIO` 实际影响：3.12 下 QMT 禁止核心读写 `python\state\order_identity`，10-25 起没有新增 journal 文件（最新 10-23），FormulaOutput 日志有 14 次拒绝记录；但今天约 30 笔委托、重启恢复、归属均正常——网关归属靠共享账本，不依赖该 journal。结论：无功能影响，仅回报里 `strategy_name` 在 QMT 重启后可能为空（网关不使用）。
- 重启后 QMT 右侧弹出"超出最大起始时间:20251026 … 数据类型:3001 请检查权限"：3001=1 分钟 K 线，账户行情权限只允许回溯约 1 年，QMT 界面或某个查询请求了更早的 1 分钟数据；属行情权限提示，与交易无关。
- **柜台撤单偶发变慢 → 网关停写（待决策）**：今天 24 次撤单中位数 0.09 秒，但 10:55:56 / 11:21:50 / 11:32:49 三次分别 3.1 / 6.1 / 9.9 秒才被柜台确认（QMT 日志 `[cancel][REQ]`→`[RESP]`），核心默认撤单确认窗口 `order_settle_timeout_seconds=3.0`（上游 redis_rpc.py 默认值，嵌在核心里），超时即抛"cancel was not confirmed … still status 50"，网关 provider 按设计 `_armed=False`（任何金融调用异常都停写），之后下单/撤单 409/503，需重启 8001 重新 arm。三次都在压力测试/清理撤单时出现。可选方案：重建核心把窗口放宽到约 15 秒（需用户粘贴并重启 QMT）；或维持 fail-closed、出事重启 8001。**未改动。**
- 11:30 午休后下单被 `broker order outside verified weekday trading session` 拒绝（会话保护正常）；部分成交测试与压力测试重跑延到 13:00。
- **核心撤单/下单确认窗口放宽到 15 秒（已上线，13:55 起）**：`data/qmt_core_settle15/`（基线 `QMT_FIXED_FILL_DEMO_071` 在 `BIGQMT_REDIS_CONFIG` 多一项 `'order_settle_timeout_seconds': 15.0`；同一基线原样重建与已部署核心逐字节一致，新旧核心仅此一行差异）。部署后核心自报 `python_version=3.12.10`、`order_settle_timeout_seconds=15.0`、`settle_orders_inline=False`（`get_deployment_info`/`probe_capabilities` 可直接读回）。网关侧 `FINANCIAL_RPC_TIMEOUT_SECONDS=20`（submit/cancel 回复等待，查询仍 4 秒，`PipeControl(financial_timeout_seconds=…)`）。提交 7a5f685。
- **备注当委托号的占位孩子单（已修）**：上游 SDK 在柜台未给委托号时用备注代替 `order_id`（`xtquant_compat.py` 查询结果 `order_sysid or user_order_id`）；柜台应答慢（8 秒）时 `refresh` 把它绑成孩子单，真实单号出现后报 `broker child total exceeds intended volume`，意图卡住。网关 `refresh` 现忽略 `order_id == order_remark` 的行；已存在的 2 个占位行经备份后删除并写审计（`transfers`），随后正常刷新结清（300205 买 6000 股成交入账）。
- **压力测试（新核心，14:05–14:20）**：新增 114 笔远价单、114 次撤单成功、6 笔成交，无 5xx/503、无停写、无跨策略泄漏；审计：`sim_grid/DONE 465、sim_rot/DONE 467、DONE 但成交不符 0、卡住/UNKNOWN 0`；仅 6 次账户读取 409（`pending snapshot quantity requires execution reconciliation before valuation`，成交对账期间的设计性估值保护，脚本已改为容忍）。
- 部分成交：模拟柜台对 6000 股（超过卖一量）一次性全部成交，无法造出；视为模拟柜台不可测项。
- 待明日：沪市市价卖出（价格类型 14）需要 T+1 的持仓。
