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

## 升级执行记录（2026-10-21 盘中）

**构建流程（可重复，全部离线）**：
1. 上游 0.3.71 源码解压到 `data/upstream_0.3.71/`（提交 `07642cd6…`）。
2. 把 `data/demo_pipe_20261014/` 里的构建链脚本复制到临时目录，提交号/版本改成 0.3.71，依次运行 `build_readonly_demo.py` → `core-parity/build_core_demo.py`（其中 2 处替换点对不上：正是上游 #421 已自带的修复，替换函数改成"只记录、不中断"）→ `build_fixed_trade_demo.py` → `build_fill_trade_demo.py`（需要 `root-trade-manifest.json`、`root-fill-manifest.json`、`owned_fixed_transition.py`、`core-build.json` 在同目录），得到 `QMT_FIXED_FILL_DEMO.py`。
3. 删掉其中两行未使用的 `import threading/ctypes as _fixed_transition_*`，保存为 `data/demo_pipe_20261021/QMT_FIXED_FILL_DEMO_071.py`。
4. `PYTHONPATH=scripts python scripts/build_qmt_core.py --base <上一步文件> --tools-dir data/upstream_0.3.71/tools --account-id <账号> --pipe-name qmt_gate_core --controller-key-file data/qmt_core/controller-key.txt --output data/qmt_core_071/QMT_CORE.py`。
5. 同一流程在 0.3.65 基线上重建出的核心与已部署的 `data/qmt_core/QMT_CORE.py` **逐字节一致**（GBK 文件与 UTF-8 复制文件都一致），所以第 3、4 步的"去两行 import"和构建器本身没有引入差异。
6. 网关：`core_provider.SOURCE_COMMIT/SDK_VERSION`、`scripts/build_qmt_core.py`、`scripts/qmt_core_readonly.py` 改为 0.3.71 / `07642cd6…`；`runtime/service/{backend,market}.env` 的 `QMT_CORE_SDK_PATH` 指向 `data/upstream_0.3.71/src`；测试里的 SDK/基线路径同步（`test_qmt_core_builder` 用 0.3.71 基线实际构建并离线初始化新核心）。完整测试通过。
7. 部署：用户把 `data/qmt_core_071/QMT_CORE_COPY_UTF8.txt` 粘贴替换策略 `QMT_RO_PIPE_DEMO`、重启 QMT 并运行。

**回退**：`data/qmt_core/QMT_CORE_COPY_UTF8.txt`（0.3.65）粘贴回策略，`git revert` 这次提交（或把 `SDK_VERSION/SOURCE_COMMIT` 改回 0.3.65/`0aca9d5a…`），两个 env 的 `QMT_CORE_SDK_PATH` 改回 `data/demo_pipe_20261014/upstream/src`，重启 QMT、8001、8002。

**验证（0.3.71 核心，模拟盘）**：
- 8001/8002 重启后 `bridge_version_match=True`，客户端/服务端均 0.3.71，8001 `write_ready=True`（事件管道第一次就连上，没有再出现 wintypes 崩溃）。
- 4 个策略账户读取正常，Policy 重连后心跳正常。
- **QMT 重启带在途单**（`scripts/step2_restart_inflight.py`）：sim_grid、sim_rot 各一笔远价买单，完整重启 QMT（13:54:20 启动、13:54:29 登录成功，核心约 30 秒内恢复）后：柜台订单 2621/2622 仍为已报状态，**备注原样保留**；账本两笔仍 ACTIVE；撤单干净、预留回 0。

### 升级后 8002 复测（0.3.71 核心）

- `query_smoke.py`：26/26（两次）。
- `query_stress.py`：**预热后 10/10**，300 只×10 年日线 716,096 行、0 坏批次（与升级前完全一致），66 秒；240 次混合查询 12 线程全 200；分钟线、错误提示全部通过。
- **冷启动瞬时失败（如实记录）**：QMT 刚重启后（13:54）立刻同时跑三项测试，压测有 2 批失败（一次 500 `native overlapping bars disagree`、一次 504 `QMT operation timeout`），完整性检查出现 503；这些发生在核心重启的那十几秒和之后第一次冷读取期间。同样两批单独重复 6 次全部 200（各约 4.7 秒），预热后整套压测 10/10。**QMT 重启后的前几分钟，大批量历史查询客户端应当重试。**
- `query_integrity.py` 沪深 300：原始行数 716,692 与基线完全一致；盘中跑出 7 只"最后一根前复权收盘 ≠ 原始收盘"（差 0.02 到 0.03 元）：其中 5 只是盘中最后一根实时 K 线在两次请求之间价格变动造成（基线是午休时跑的，价格静止；事后同一只股票原始/前复权最后一根完全相等），另 2 只是已知的合并退市。**收盘后用静态数据再跑一次确认**（待做）。

**收盘后静态复核（15:05）**：`query_integrity.py` 沪深 300 在静态数据上与升级前基线完全一致——300 只、716,692 行，仅 600837.SH、601989.SH（已合并）被标出；盘中那 5 只"前复权≠原始"确认是实时 K 线噪声。至此 8002 升级后复测：自检 26/26、压测 10/10（预热后）、完整性与基线一致。

**升级后新核心的盘中实盘验证（模拟盘）**：事件流隔离（真实成交，sim_grid 5 条/sim_rot 5 条/etf_probe 0 条）、19 分钟压力测试（178 笔委托含 6 笔真实成交，账本审计干净，预留回 0，仅"未对账成交先对账"的设计内 409）、三个策略并行真实卖出（601288 费 5.37、510050 费 5.00、510300 费 5.00，均与规则一致）。
发现并修复：三个策略同一秒提交时，其中一笔的现金观察 3 次重试全撞上账本变动被干净拒绝（NOT_SUBMITTED）；`_retry_observation` 改为 6 次带抖动退避，修复后 4 轮×3 策略同时提交 12/12 全部接受。

## 8002 对照已发布 R5 Dataset（2026-10-21，0.3.71 核心）

方法：用 R5 自己的采集函数（`etf_data_fetcher.update_daily_from_qmt_bridge.collect_qmt`）通过 8002 重新抓取，参数取自原源快照 `r5_data_20260924_final_v2` 的 `fetch_manifest.json`：同样 36 个标的、截止 20260924、不复权 `none` + `back_ratio`、`fill_data=false`、`count=-1`、上市日期用原快照里的 Tushare `fund_basic`（Tushare 本身不重抓）。脚本在 `data/dataset_replica_20261021/`（本地）。

结果（第二次、数据已预热）：
- 对原快照 `qmt/daily_raw`、`qmt/daily_back_ratio`：36 只、76,836 根日线，日期无缺无多，开高低收/昨收/成交量/成交额/复权因子价最大绝对差全部为 0（`cells differing > 1e-9 = 0`）。
- 直接对比 8002 原始接口与原快照：同样 0 差异。
- 对已发布 Dataset `ed07c467…` 本体（31 只）：`raw_bars` 64,920 行逐行匹配、无单边日期，开高低收最大差 1.78e-15（浮点噪声），昨收/成交量/成交额/复权因子价差 0。
- 交易日历：8002 的 SH、SZ 各 5250 天，与 Dataset 日历完全一致。
- 第一次（QMT 刚重启后立刻抓）出现过 3,175 个 `amount` 单元格比原快照少不到 1 元（被取整），第二次消失；这是冷数据的瞬时现象，R5 采集代码对这种"整数截断"本来就有容忍分支。**QMT 重启后的第一次拉取应当复跑一遍再入库。**
- 未做：用 R5 `tools/r5_dataset_workflow.py update` 重新构建 Dataset 并比较 Dataset ID——该工作流在基线阶段需要 `r5_equity_20260924_derived_20261005/r5_inputs.json`，当前检出里没有这份文件，已停止，没有伪造；Dataset ID 本身还包含来源引用和时间元数据，哪怕数据相同也不一定得到相同的 ID，应比较表内容（上面已做）。

### 完整 Dataset 工作流在隔离目录的试验（2026-10-21 晚）

`tools/r5_dataset_workflow.py update`，隔离配置（基线 Dataset `ed07c467…` 与衍生快照 `r5_equity_20260924_derived_20261005` 复制到 `data/dataset_replica_20261021/iso*/`，不碰仓库数据目录）；衍生快照在另一个 worktree 的 `artifacts/e3795_live_verification/baseline_repair/` 里找到。源快照 = 原快照的 Tushare 与日历 + 通过 8002 重新抓取的 QMT 日线，剔除 5 只非股票 ETF 后 31 只（工作流要求清单恰为 R5 股票池）。
- BASELINE：通过（基线 Dataset 与验收材料绑定一致）。
- CHECK：通过，`blocking: []`；
- REVIEW：停在设计好的人工审核关口，8 项 QMT↔Tushare 交叉校验待审事实（159915/159928/159995 在 2020-02-25 的价格/成交量/成交额读数不一致）。**对照实验**：把原始快照的 QMT 数据（不经 8002）走同一工作流，得到**同样 8 项、事实哈希逐项相同、阻塞 0**。这些事项来自数据本身，以及基线之后新增的交叉校验功能，与 8002 无关。
- 因此 **Dataset ID 一致性尚未能验证**：继续需要对这 8 项给出带官方证据的审核决定（`resume --review-decision`），这是数据治理决定，不由我代填。
