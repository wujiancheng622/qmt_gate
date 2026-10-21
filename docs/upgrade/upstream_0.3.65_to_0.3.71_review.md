# 上游 xtquant_big_convert 0.3.65 → 0.3.71 评审（2026-10-21，升级前，尚未升级）

上游：github.com/litaolemo/xtquant_big_convert，v0.3.65…v0.3.71，20 个提交、33 个文件（源码约 12 个、1400 行；其余是测试和文档）。我们在 QMT 里跑的是 0.3.65 的单文件构建（`data/demo_pipe_20261014/`，一串 `build_*.py` 在上游源码上做精确替换）。

## 上游改了什么，和我们的关系

| 版本 | 改动 | 对我们 |
|---|---|---|
| 0.3.69 #419 | `ctypes.wintypes` 缺 `HANDLE/BOOL` 时用 `c_void_p/c_int32` 兜底（`transports/pipe_transport.py`，`getattr(wintypes,"HANDLE",c_void_p)`） | **直接对应 10-20 事件线程崩溃**（`no attribute 'HANDLE'`）。比我们诊断的"两线程首次导入竞态"更彻底，不再依赖导入时序 |
| 0.3.66–0.3.68 | QMT 重启后委托备注恢复：回调先记录"委托号↔备注"；纯管道（无 Redis）部署新增本地身份日志（`order_identity_journal.py`，默认 QMT `python/state/order_identity`） | 我们的账本靠备注认领柜台订单；0.3.65 重启后备注可能变空 → UNKNOWN。**QMT 每天 09:15 自动重启**，这条对我们最实用 |
| 0.3.69 #421 | RPC handlers 的行情提供者没按 pipe 关闭 native xtdata，`get_instrument_detail` 会拨 `127.0.0.1:58610`，QMT 弹"非法IP"并冻结策略线程 | 我们自己在 `build_core_demo.py` 里早就打了同样的补丁；上游现在自带（`_native_xtdata_enabled(rpc_config)`，pipe 默认关）。我们的日志里没出现"非法IP" |
| 0.3.69 #423 | QMT 内 Redis 响应检查的回溯变慢 | 我们不用 Redis，无关 |
| 0.3.70/0.3.71 | 按 sub_ids 批量退订全推订阅及其两个修复 | 基本用不到 |
| 0.3.65 注意事项 | `download_history_data2` 追加盲区计入 `skipped`，不再报 `finished==total` | 已含在 0.3.65，我们的 `prepare_history` 是自己的实现 |

## 兼容性试验（临时目录，只读，未碰部署）

把 0.3.71 放进临时目录，把构建脚本里的提交号/版本改成 0.3.71，依次运行：

- `build_readonly_demo.py`：全部替换点匹配，编译通过。
- `build_core_demo.py`：**只有 2 处替换点对不上**，正是上面 #421 对应的两处（上游已自带同样的修复，我们的补丁应删除）；其余补丁点全部匹配，生成 `QMT_RO_PIPE_CORE.py`。
- `build_fixed_trade_demo.py`、`build_fill_trade_demo.py`：无不匹配。
- `build_history_read_*`：**没能跑通**——这几步依赖真实运行产生的证据文件（输出 `WAITING_ROOT_COMPLETION_AND_TRANSITION`），不是脚本冲突，但意味着**最终部署的那一版（10-15 16:55，经 QMT 加密）不能靠这串脚本原样复现**，还需要对照当初的做法补齐 `prepare_history`、控制密钥、交易方法等本地部分。

## 升级要做的事（建议顺序）

1. 在临时目录完整重建 0.3.71 版核心（含我们的 `prepare_history`、控制密钥、写入保护等本地补丁），逐处对照 0.3.65 版的差异，做离线测试。
2. 网关侧：`SDK_VERSION`（`core_provider.py`）和 `create_core_provider` 里写死的 `reviewed .65 SDK required`、`bridge_version`/`source_commit` 校验改成 0.3.71，并重跑全部离线测试。
3. 部署：把新单文件粘贴进 QMT 重新生成加密文件，**完整重启 QMT**（核心不允许同会话热替换），再启动策略。
4. 验证：只读查询、事件管道、模拟下单撤单；然后**QMT 重启带在途单**（新版备注日志的主要收益）；Policy 和第 2 步的关键测试重跑。
5. 保留 0.3.65 的 `QMT_RO_PIPE_DEMO.py` 和加密文件备份，出问题可整体回退。

## 风险

- 核心是交易路径的一部分，升级要在收盘后做，且必须有可回退的 0.3.65 备份。
- 本地补丁（`prepare_history` 等）基于 0.3.65 的内部结构；上游改过 `exec_events.py`、`order_remarks.py`、`redis_rpc.py`、`local_cache.py`、`quote_subscription_manager.py`、`whole_quote_session.py`、策略文件，需要逐个确认没有改变我们依赖的行为。
- 备注日志会往 QMT 的 `python/state/order_identity` 写文件（设置 `BIGQMT_ORDER_IDENTITY_DIR` 可固定目录）。

## 对 8002 研发行情服务的影响

8002（`QMT_ROLE=market`）和 8001 共用同一个核心和同一份网关代码，所以：

- 升级要完整重启 QMT，8002 会中断再自动重连（10-19 实测约 9 秒）。
- `core_provider.SDK_VERSION` 的 0.3.65 检查对 8001、8002 都生效：升级时**两个服务都要换成 0.3.71 的 SDK 目录并一起重启**。
- 上游改动里和行情查询有关的只有两处：`xtquant_compat.get_market_data_ex` 把 `subscribe` 参数一路传下去（K 线主路径）；`local_cache.py` 加跨进程锁（我们 `local_cache_enabled: False`，无影响）。备注恢复、wintypes、批量退订、Redis 都不在 8002 的路径上。
- 升级后重测：`scripts/query_smoke.py`（26 项）、`scripts/query_stress.py`、`scripts/query_integrity.py`（沪深300子集），再让 8002 连续跑一晚观察报错和句柄；不重做全市场完整性检查和 12 小时浸泡。

### 升级前基线（2026-10-21 午休，0.3.65 核心，8002）

- `query_smoke.py`：26/26。
- `query_stress.py`：10/10（300 只×10 年日线 716,096 行无坏数据，237 秒；12 线程 240 次混合查询全 200，28 秒；600519 分钟线 4.5 万/5.8 万根；错误提示 5 项均 422 且信息清楚）。
- `query_integrity.py` 沪深300：300 只、716,692 行，仅 600837.SH（2025-02 起无数据）、601989.SH（2025-08 起无数据）被标出，均为已合并/退市，与 10-19 一致。
- 原始输出：`data/upgrade_baseline_20261021/`（本地，不进 git）。升级后用同样三条命令复测，对照上面三项。
