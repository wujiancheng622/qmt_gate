# QMT 财务数据通道：生产级评审与施工方案（2026-11-03）

> 读者：负责施工的模型。本文自成一体，按顺序读：第 0 节结论、第 5 节施工约束，然后按编号逐项做（M = 修改，U = 单元测试，T = 真实数据离线测试，I = 线上测试）。
> 代码基线：主仓 `D:\src\qmt_gate`，分支 `upgrade/xtquant-big-convert-0.3.53-final`，提交 `2e16c89`（功能提交 `68720e5`）。8002 已在 2026-11-03 10:18 用这份代码上线。
> 评审方式：逐行读 `financial_dat.py`、`api.py` 财务部分、`sdk.py`、`config.py`、`main.py`、测试、`financial_layout_check.py`、`query_smoke.py`、字段表生成脚本，并结合当天的全量对账数据做了离线统计。没有改代码，没有对 8002 发大查询（用户正在 QMT 里下载新数据）。

## 0 结论

- **功能和数据正确性基本达标**：2007–2026 全量对官方 Tushare 的结论成立（见 `docs/guides/financial_data.md` 的“验证结果”一节）。
- **但还不能算生产级**。有 5 个 P0 缺口：
  - 有的会让接口在生产中返回 500；
  - 有的会在 QMT 升级后**静默返回错位数据**；
  - 有的会让回归检查失效。
- 另有一批 P1 完善项，本轮应一起补上。
- 最大的三类风险：
  1. **读文件的异常路径没兜住**：QMT 下载时如果独占打开文件，读文件会抛 `PermissionError`，现在没有捕获，接口返回 500，而不是可以重试的 503。今天 10:41 起 QMT 正在逐表重写文件，这种情况是现实的。
  2. **QMT 换文件布局时会静默解析错**：读取器完全相信字段表里的记录长度和位置，布局变了只会出“尾部多余字节”或“日期无效”的警告，其余数据照样返回。现成的布局指纹没有用上，见 M3。
  3. **测试是循环自证**：单元测试的样本记录是按同一份字段表构造的，字段表错了测试照样通过。没有一条“真实文件 + 独立真值”的回归测试。
- 另外三处问题：
  - 超时后并发名额提前释放，压力下线程和内存可能失控。
  - `query_smoke` 在财务目录坏掉时会跳过财务检查，仍然“全部通过”。
  - 字段表生成脚本和对账脚本都在 git 忽略的 `data/` 里，无法复现。

## 1 现状

| 项 | 内容 |
|---|---|
| 读取器 | `src/qmt_bridge/financial_dat.py`：`FinancialStore.describe/status/list_codes/query`、`encode_result` |
| 字段表 | `src/qmt_bridge/financial_schema.json`：8 张表的字段名、位置、核对状态、证据、说明。由 `data/financial_schema_work/build_schema.py` 生成，该目录被 git 忽略 |
| 接口 | `api.py`：`GET /financial/tables`、`GET /financial/status`、`POST /financial/query`。`main.py` 的 `_MARKET_PATHS` 已包含这三个接口 |
| SDK | `sdk.py`：`QMTClient.get_financial(...)` |
| 配置 | `config.py`：`QMT_FINANCIAL_ROOT`、`QMT_FINANCIAL_CACHE_MB`。8002 的 `runtime\service\market.env` 指向目录联接 `runtime\qmt_finance`，它连到 `D:\国金QMT交易端模拟\datadir\Finance` |
| 工具 | `scripts/financial_layout_check.py`；`scripts/query_smoke.py` 末尾 3 项财务检查 |
| 测试 | `tests/test_financial_dat.py`，15 个，全部是合成数据 |
| 已做验证 | 全量对账：首版公告日 99.6% 一致；早于 Tushare 公开的约 2470 条，其中约 2100 条落在公司报告日；字段按年代比对。另外：负载测试、半截读取测试、8002 上 smoke 29/29、stress 10/10 |
| 对账材料 | `data/financial_schema_work/`：`ts_all/`、`ts_other/` 是 Tushare 原始数据；`ts_all_*.pkl`、`qmt_all_*.pkl` 是 11-03 上午的缓存；`recon_all.py`、`recon_pit.py`、`recon_deep.py`、`recon_other.py` 是对账脚本；`ts_pull_*.py` 是拉取脚本，在 WSL 里跑 |
| 快照 | `data/financial_snapshot_20261103`：11-03 09:43 的完整 Finance 目录，3.3GB，用来检验每日更新会不会丢版本 |
| 当天观察 | 10:41 起 QMT 逐表重写文件：7004 在 10:41，7005 在 10:43，7006 在 10:45 仍在写，10 分钟内改了 282 个文件，文件总数从 42152 变成 42153。7001–7003 到 10:45 还没被动过 |

## 2 评审发现

| ID | 级别 | 位置 | 问题 | 后果 | 对策 |
|---|---|---|---|---|---|
| R1 | P0 | `financial_dat.py` `_read_raw` | 只捕获第一次 `stat` 的 `FileNotFoundError`。`path.read_bytes()` 抛出的 `PermissionError`（WinError 32，文件被独占）、`FileNotFoundError`（替换文件的空窗）或其他 `OSError` 都没有处理 | QMT 下载期间接口返回 500，SDK 会重试，但研究脚本拿到的是含义不清的服务器错误 | M1 |
| R2 | P0 | `api.py` `_financial_call` | `asyncio.wait_for(to_thread(...), 300)` 超时后，`finally` 释放 `_FINANCIAL_SLOTS`，但工作线程还在跑。客户端断开也一样，FastAPI 不会取消线程。SDK 默认超时 60 秒且会重试 3 次，所以服务端排队里被放弃的请求照样执行，重试又叠加新的 | 并发大查询或客户端超时多时，执行中的大查询会超过 2 个，每个约 1GB，机器总内存 15GB | M2、M7 |
| R3 | P0 | 读取器整体 | 只按字段表里的 `record_bytes` 和 `slot` 解析。QMT 升级后如果改了记录长度或字段顺序，只会出现“trailing bytes”或“invalid dates”警告，其余记录照样按错位返回 | 静默返回错数，这是“不能有偏差”最怕的情况 | M3 |
| R4 | P0 | `tests/test_financial_dat.py` | 样本记录由同一份字段表构造，比如 `tot_assets` 写在 slot 75，读取器也读 slot 75 | 字段表位置错了测试照样通过，回归测试对布局没有约束力 | U1 |
| R5 | P0 | `scripts/query_smoke.py` | `if get("/api/v1/financial/status")[0] != 503:` 才跑财务检查。8002 上目录联接断了或目录丢了，也是 503 | 财务能力坏掉时 smoke 仍然全部 PASS，回归门失效 | M4 |
| R6 | P1 | `_resolve_fields` / `query` | 字段名写错会被静默丢弃。多表请求时，某张表一个字段都没匹配上，仍返回该表每个报告期一行“只有键、没有字段”的数据，还占单元格预算 | 研究脚本缺列，或白白多出大量无用行 | M5 |
| R7 | P1 | `_rows` | 没有“首次公告日”。`latest` 返回的 `announce` 是最新可见版本的日期，而次年报告里重新出现的比较数（数值没变）也算一个版本，announce 会变成次年的日期 | 按 PIT 取值没错，但做公告事件、距公告天数、业绩漂移这类研究时，会把旧数当新事件 | M6 |
| R8 | P1 | `sdk.py` `get_financial` | 超时 60 秒对大查询偏短；429 不重试直接抛 `RuntimeError`；客户端超时也重试，造成服务端重复执行；`codes`、`tables` 只接受列表 | 并行取数时研究脚本崩溃，或服务端白干 | M7 |
| R9 | P1 | `query` 的 `fresh` 警告 | 只检查本次读到的文件 60 秒内是否改过。QMT 是逐表重写（今天实测），跨表查询可能拿到“新股本表 + 旧利润表”，却不报警 | 下载中取数结果不完整或新旧混合，而且没有提示 | M8 |
| R10 | P1 | 生成和对账脚本 | `financial_schema.json` 由 git 忽略目录里的 `build_schema.py` 生成，依赖 `slot_assign.json` 等中间文件和 QMT 的 `config/*.ini`。对账脚本路径写死，还依赖 pkl 缓存 | 目录被误删就失去证据链和重新生成的能力。用户要长期用 Tushare 交叉验证，需要能重复运行的工具 | M9 |
| R11 | P1 | `config.py` | `int(os.getenv("QMT_FINANCIAL_CACHE_MB", "512"))` 值写错会抛 `ValueError`，所有角色都启动失败，包括 8001 和 8003 | 一个研究用配置能把交易服务拖垮 | M13 |
| R12 | P1 | 文档 | `HANDOFF.md` 第 26 行还写着“8002 … 无财务数据”；`research_query.md` 写的是“26 项”；HANDOFF 顶部和 `docs/verification-log.md` 都没有这次上线的条目；`financial_data.md` 缺少几项说明，见 M12 | 其他模型或窗口按旧结论工作 | M12 |
| R13 | P1 | `scripts/query_stress.py` | 没有财务负载项。AGENTS.md 要求改查询代码后跑 stress | 财务的性能回归发现不了 | M10 |
| R14 | P1 | 路由 | 每次查询都没有日志（表、股票数、行数、字节、耗时） | 线上出问题无从排查 | M11 |
| R15 | P1 | `query` | `codes` 重复不去重；单个字符串的 `codes` 或 `tables` 直接 422 | 结果行重复；不好用 | M5 |
| R16 | P2 | `_holder_rows` | `latest` 按名次合并。如果新披露只给了部分名次又换了人，同一股东可能出现两次（全市场还没核过） | 十大股东名单可能重复 | 先做 T6，确有问题再做 M14 |
| R17 | P2 | 8001/8003 | 下次重启会带上新代码。财务路由在 full 角色也会注册，没配置目录时返回 503 | 风险低，但还没在交易服务上实测过启动 | I4 |

数据层面的残余项。它们不是代码缺陷，但要用测试收紧，或在文档里说明：

| ID | 内容 | 对策 |
|---|---|---|
| D1 | 约 370 条（0.04%）QMT 版本的数值早于 Tushare 首次公开，且不在公司报告日，原因未解释 | T3 |
| D2 | 资产负债表约 3915 条第 2 版及以后的版本 Tushare 里没有，日期无法核对 | T3 |
| D3 | 股东户数有 2.7% 的记录 QMT 公告日早于 Tushare（308 只样本）。方向上可能是前视，而小盘研究常用“股东户数变化”因子 | T2（P1，优先做） |
| D4 | 十大流通股东 2010–14 年只有 68.1% 一致。原比对方法有缺陷：先按持股数排序再逐位比较，Tushare 里同一股东重复两行就会错位 | T6 |
| D5 | 有 17 处同一报告期、同一公告日的两条记录数值不同，现在取文件里靠后的一条，对错没验证 | T7 |
| D6 | 首期从 2007-09-30 开始；QMT 没有退市股和北交所；B 股只有部分表 | 文档已写 |
| D7 | 2016 年以前十大股东持股数只有约 6 位有效数字 | 文档和字段说明已写 |

**已排除的疑点**：用当天缓存做离线统计，2019–2026 年三大报表最新版里：

- Tushare 有非零值、而 QMT 存 0 的格子是 **0 个**。QMT 缺值一律存 DBL_MAX，读出来是 null，不会把缺值写成 0。
- QMT 为 null 而 Tushare 有值的比例很低：利润表约 0.3%，资产负债表约 0.2%，现金流量表 0.07%。
- 统计里看起来很高的两项（`net_profit_excl_merged_int_inc`、`public_welfare_biological_assets`）是“自动找最像的 Tushare 列”找错了列，不是数据缺失。这两个字段本来也没有标成 `verified`。

## 3 修改方案

每项都按“改哪里 → 怎么改 → 验收”写。代码风格跟随周边：注释少而准，英文代码注释，不加新的通用机制。

### M1（P0）读文件异常一律可重试
- **改哪里**：`financial_dat.py` 的 `_read_raw`。
- **怎么改**：
  - 把 `path.read_bytes()` 和第二次 `path.stat()` 放进 `try`。
  - 捕获 `FileNotFoundError`（第一次 stat 已经成功，说明文件正在被替换）和 `PermissionError`/`OSError`，按“文件不稳定”处理：`time.sleep(_SETTLE_SECONDS)` 后继续下一轮。
  - 4 轮都失败，抛 `FinancialUnavailable(f"{path.name} unreadable while QMT writes it ({exc}); retry shortly")`。
  - 第一次 stat 就 `FileNotFoundError` 的，仍然返回 `None`，表示没有这只股票的文件。
- **兜底**：`api.py` 的 `_financial_call` 增加 `except OSError → 503`，并 `logger.exception`。
- **验收**：U2 通过。

### M2（P0）财务查询用专用线程池，名额随线程结束才释放
- **改哪里**：`api.py` 财务部分。
- **怎么改**：
  - 新建 `_FINANCIAL_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="financial")`，同时最多执行 2 个，不受超时影响。
  - 准入信号量 `_FINANCIAL_ADMISSION = asyncio.Semaphore(6)`，即 2 个在跑、4 个排队。拿不到准入立即返回 429：`financial queries busy; retry shortly`。
  - 执行用 `loop.run_in_executor(_FINANCIAL_EXECUTOR, fn)` 得到 future。准入名额在 **future 完成时**释放：`future.add_done_callback(lambda _: loop.call_soon_threadsafe(_FINANCIAL_ADMISSION.release))`，不能在等待方超时的时候释放。
  - 等待仍用 `asyncio.wait_for(asyncio.shield(future), 300)`，超时返回 504，此时线程继续跑完，但被线程池上限约束住。
  - 去掉原来的 `_FINANCIAL_SLOTS`。是否还套 `_limit_concurrency()` 保持原样（它是全局快速失败保护）。
  - 好处是财务查询不再占用 QMT 调用共用的默认线程池。
- **验收**：U3、I2、I3 通过。

### M3（P0）布局守卫：QMT 改格式时大声失败，不静默返回错数
1. **先在快照上核实指纹**（`data/financial_snapshot_20261103`，一次性脚本）。以 int64 读，统计所有记录在下面这些位置的值是否 100% 等于给定常量，任何一个例外都先报告、不往下做：
   - 资产负债表 7001：slot126 = `0x7FFFFFFF00000000`（9223372032559808512），slot127 = `0x7FFFFFFF`（2147483647）。
   - 利润表 7002：slot65、slot66，两个常量同上。
   - 现金流量表 7003：slot97、slot98，两个常量同上。
   - 第三个填充位（slot128 / 67 / 99）的值会变，像指针，**不能**当指纹。
   - 11-03 已看到每个文件前几条记录都是这两个常量，但还没有逐条核过全部记录。
2. **字段表**：在 `build_schema.py` 里给这三张表加 `"fingerprint": [{"slot": 126, "int64": 9223372032559808512}, {"slot": 127, "int64": 2147483647}]`（各表用各自的位置），并重新生成 `financial_schema.json`。
3. **读取器**：
   - 读到一个**已稳定**的文件后、写入缓存之前做检查。有指纹的表，所有记录的指纹位必须等于常量（numpy 一次比较即可）。
   - 所有表：文件大小必须是记录长度的整数倍。
   - 所有表：日期无效的记录不能超过 1%。
   - 任何一项不满足，抛 `FinancialUnavailable(f"{path.name}: file layout check failed ({reason}); QMT may have changed its format, run scripts/financial_layout_check.py")`，接口返回 503。
4. **删掉“尾部不完整但照样返回”的路径**：稳定后仍不整除就按上一条 503 处理。现有测试 `test_partial_tail_invalid_dates_and_file_replaced_between_queries` 相应改成：文件尾部持续不完整时 503；个别日期无效的记录照旧跳过并给出警告。
5. **`scripts/financial_layout_check.py`**：在现有“有值没字段”检查之外，增加：
   - 文件大小必须是记录长度的整数倍；
   - 指纹检查；
   - 日期有效率检查；
   - **QMT 字段列表 ini 的哈希比对**：`build_schema.py` 在生成时把用到的 ini 文件（`sharebalance_new_1.ini`、`shareincome_new_1.ini`、`cashflow_new_1.ini`、`pershare_new.ini`，目录 `D:/国金QMT交易端模拟/config/`）的 sha256 写进字段表的 `source_ini`；检查脚本对比当前文件，不一致就报“QMT 字段列表变了，先重新核对”。
   - 任何一项失败，退出码为 1。
- **验收**：U5 通过；在快照和下载结束后的现网目录上跑检查脚本，退出码都是 0。

### M4（P0）未配置和目录坏了要分开
- **读取器**：`_require_root` 分两种消息：
  - `root` 为空：`financial data not configured (QMT_FINANCIAL_ROOT is empty)`；
  - 配置了但目录不存在或不是目录：`QMT_FINANCIAL_ROOT does not exist or is not a directory: <path>`。
- **`query_smoke.py`**：只有 503 且 detail 含 `not configured` 时才跳过，并打印 `SKIP financial (not configured on this port)`。其他 503 照常跑财务检查，自然就是 FAIL。
- **验收**：U11 通过；手工起一个 `QMT_FINANCIAL_ROOT` 指向不存在目录的测试实例（端口 8012，见第 5 节），smoke 的财务项显示 FAIL。

### M5（P1）请求校验
- **未知字段**：请求里的字段名在所有请求的表里都解析不到，返回 422 `unknown field(s): a, b; see /api/v1/financial/tables`。`表名.字段` 写了没请求的表，同样 422。
- **一张表一个字段都没匹配上**（其他表匹配上了）：该表返回空 `rows`，加一条警告，不再返回只有键的行。
- **明确点名 `no_data` 或 `constant` 字段**：允许，返回 null 列或常量列，并加警告（`always null` / `constant, not data`）。
- **输入**：`codes` 保序去重；`codes` 或 `tables` 是单个字符串且不是 `"all"` 时，包成单元素列表。可以在 `FinancialQueryRequest` 或 `query()` 开头做，两处择一，不要两处都做。
- **验收**：U4、U7 通过。

### M6（P1）增加 `first_announce` 固定列
- **报表类**：`first_announce` = 该报告期在当前可见范围（受 `as_of` 约束）里最早的公告日，放在 `n_versions` 之后，固定列变成 6 列：`code, period, announce, version, n_versions, first_announce`。
- **股东类**：取该名单（同一个 period）可见行里最早的公告日。
- **同步修改**：`docs/guides/financial_data.md`（写“前六列固定”）、`scripts/query_smoke.py`、`tests/test_financial_dat.py` 里按下标取值的地方（`rows[0][5]`），一律改成按列名取；`describe()` 补一句列说明。
- **验收**：U6 通过。

### M7（P1）SDK
- **`get_financial`**：
  - 单独的超时，默认 300 秒（`aiohttp.ClientTimeout(total=timeout)`，只作用于这次请求）。
  - 只对 429 和 503 重试，退避约 2、4、8 秒，最多 4 次。
  - **客户端超时和 504 不重试**，直接抛出，避免服务端重复执行。
  - `codes`、`tables` 接受字符串。
- 实现可以复用 `_request_json_with_retry` 的结构，但要另写一个小函数，不要改动下单路径用的重试逻辑。
- **验收**：U9 通过。

### M8（P1）下载进行中的信号
- **`status()`**：增加 `newest_file_mtime`（所有表中最新的）和 `possibly_downloading`（最新文件修改时间距今不到 10 分钟即为 true）。
- **`query()`**：通过 `status()` 的 30 秒缓存拿这个标志。为 true 时加一条警告：`QMT finance download seems to be running (files changed within 10 min); results may mix old and new files`。保留原来按文件判断的 `fresh` 警告。
- **文档**：生产取数前先看 `/financial/status` 的 `possibly_downloading`。
- **验收**：U8 通过。

### M9（P1）字段表生成和对账能复现
- **生成链路进仓库**：新建 `tools/financial_schema/`，放入：
  - `build_schema.py`：改成用命令行参数或环境变量指定输入、输出路径，不再依赖当前目录；
  - 小体积输入：`slot_assign.json`、`fill_all.json`、`ts_field_match.json`、`ts_slot_match.json`、`probe_fields.json`；
  - 生成 `slot_assign.json` 的 `QMT_FIELD_PROBE.py`、`parse_fm.py`、`slot_assign.py`、`fill_all.py`；
  - `README.md`：说明什么时候要重新生成（QMT 升级、ini 变了、检查脚本报警）、步骤、每个输入是怎么来的。
  - `fm_good.json`（1.3MB 原始探针日志）不进仓库，README 里写明它在哪。
- **对账工具**：新建 `scripts/financial_tushare_recon.py`，两个子命令：
  - `pull`：在 WSL 里跑，用 ETF 仓库的官方客户端，不打印 token。逻辑合并自 `ts_pull_all.py`、`ts_pull_other.py`、`ts_basic.py`、`ts_pull_extra.py`；可断点续拉；输出目录作为参数。
  - `compare`：在 Windows venv 里跑，读 Tushare 原始数据，再通过 `FinancialStore` 读本地目录，或通过 HTTP 读 8002。逻辑合并自 `recon_all.py`、`recon_pit.py`、`recon_deep.py`、`recon_other.py`。输出一个汇总 JSON 加若干关键数字：首版公告日一致率、早于公开的分类计数、各年代字段一致率、覆盖缺口、其他表一致率。
  - 不写死路径，不把 pkl 缓存放进仓库。
- **验收**：用现有原始数据跑 `compare`，复现 11-03 的主要数字，误差 ±1% 以内：
  - 上市后首版公告日一致 99.6%；
  - 早于公开约 2470 条，其中报告日约 2100 条、无法解释约 370 条；
  - 覆盖缺口 117 / 330 / 569。

### M10（P1）`query_stress.py` 增加财务项
- 是否跳过，按 M4 的规则判断。
- **(a) 并发与延迟**：3 个全市场查询并发，再排队 2 个，全部 200，或在 M7 的重试后成功。期间 tick 的 p95 < 500ms，`/health` 最大 < 2 秒。
- **(b) 超限**：一个超过 500 万单元格的请求要快速返回 422（< 5 秒）。

### M11（P1）查询日志
- 每次 `/financial/query` 记一行 INFO：表、股票数、字段数、versions、as_of、行数、字节数、耗时、警告数。
- 503、504、429 记 WARNING。
- 用 `logging.getLogger(__name__)`，和 api.py 现有日志保持一致。

### M12（P1）文档
- **`HANDOFF.md`**：顶部加一条 11-03 上线和加固结论。第 26 行“无财务数据”后面补“（2026-11-03 起已有，见 `docs/guides/financial_data.md`）”，不要改写历史条目。
- **`docs/verification-log.md`**：加一条，写明验证范围、数字、已知残余。
- **`docs/guides/research_query.md`**：“26 项”改成实际项数。
- **`docs/guides/financial_data.md`** 补充：
  - `version` 是**可见版本内**的序号，会随 `as_of` 变化；
  - `codes="all"` 取的是**第一张请求表**的股票列表；
  - 利润表和现金流量表是年初至今累计口径，算单季或 TTM 时，各季度要用同一个 `as_of` 下的版本；
  - QMT 缺值存 null、不存 0（有核对数字）；
  - M5 的校验行为、M6 的 `first_announce`、M8 的下载信号；
  - 拆批取全历史的方法；
  - 对账工具用法（M9）。

### M13（P1）配置不能拖垮交易服务
- `QMT_FINANCIAL_CACHE_MB` 解析失败或 < 16 时，回退到 512 并 `logging.warning`，不抛异常。
- 这里刻意和同文件对 `MAX_CONCURRENT_REQUESTS` 的“非法即抛错”风格不同，因为这个值只影响研究功能。代码里写一句注释说明原因。

### M14（P2，看 T6 结果再决定）十大股东去重
- 如果 T6 发现合并后的 `latest` 名单里有同一股东重复：同一 period 内，同一股东名只保留公告日最新的那一行。
- 先报告数量和例子，用户同意后再改。

## 4 测试方案

### 4.1 单元测试（离线，`tests/test_financial_dat.py`）
- **U1 真实记录回归**（解决 R4）：
  - **样本**：从**快照** `data/financial_snapshot_20261103` 抽少量真实记录。快照不会被 QMT 改动，现网目录会。
  - **股票**：600519.SH（7001、7002、7003、7004、7005、7006、7008），601398.SH（7002，用来测利息净收入），000001.SZ（7001、7002）。
  - **期次**：报告期 20231231，抽它的全部版本。
  - **存放**：写到 `tests/fixtures/financial/{SH,SZ}/86400/<code>_<file>.DAT`，只含抽出的记录，总共几 KB。
  - **期望值**：取自官方 Tushare 原始数据（`data/financial_schema_work/ts_all_*.pkl`、`ts_other/`），**不能用读取器的输出**，否则又是自证。比如 600519 2023 年报的 `total_revenue`、`n_income_attr_p`、`total_assets`、`n_cashflow_act`、`f_ann_date`；601398 的 `int_income - int_exp`；600519 2023-12-31 的十大股东第 1 名名称和持股比例。期望值写死在测试里，并注明来源。
  - **断言**：读取器返回的值在 0.51 元或相对 1e-6 以内，公告日完全一致，指纹检查通过（M3）。
- **U2 读文件异常**：
  - monkeypatch `Path.read_bytes`：先抛两次 `PermissionError` 再成功，应返回数据；
  - 一直抛，应 `FinancialUnavailable`，路由返回 503；
  - 第一次 stat 成功后 `read_bytes` 抛 `FileNotFoundError`，应重试。
- **U3 线程池上限**：
  - 把 store 的 query 换成 sleep 1 秒、带计数器（加锁）的慢函数，把等待超时临时改成 0.1 秒；
  - 并发发 8 个请求；
  - 断言任意时刻执行数不超过 2（504 之后也一样），超过准入的立即 429，全部完成后名额回到 6。
- **U4 字段校验**：
  - 未知字段 422；`表名.字段` 写了没请求的表 422；
  - 两表请求、其中一张表没有匹配字段：该表 `rows == []` 并有警告；
  - 点名 `no_data` 字段：返回 null 列并有警告。
- **U5 布局守卫**：
  - 指纹位被改坏的样本：503，消息含 `layout`；
  - 文件尾部持续多出半条记录：503；
  - 超过 1% 的记录日期无效：503；
  - 个别日期无效：跳过并警告（保留现有断言）。
- **U6 `first_announce`**：
  - 三个版本时，所有行的 `first_announce` 都等于第 1 版；
  - `as_of` 在第 1、2 版之间时，`announce` 和 `first_announce` 都是第 1 版；
  - 股东表同样验证。
- **U7 输入形态**：
  - `codes="all"`（样本里放 2 只股票）、`tables="all"`；
  - 单个字符串的 code 或 table；
  - 重复 code 去重；
  - 多表合计超过单元格上限返回 422。
- **U8 下载信号**：用 `os.utime` 把某个文件改成刚修改，`status()["possibly_downloading"]` 为 true，查询有警告；改成 1 小时前，就为 false。
- **U9 SDK**：
  - 用 `aiohttp.test_utils.TestServer` 起一个假服务（先确认 venv 里有 aiohttp 的测试工具；没有就 monkeypatch `aiohttp.ClientSession`）；
  - 断言请求体字段齐全；
  - 先 429 再 200，最终成功；
  - 504 不重试；客户端超时不重试；字符串参数被包成列表。
- **U10 编码**：`encode_result` 在以下情况下与 `json.dumps` 的结果一致：中文、None、整数、空表、超过 `_ROW_BATCH` 的行数（例如 4500 行）。
- **U11 未配置和目录坏了**：`FinancialStore("")` 的消息含 `not configured`；`FinancialStore("D:/no/such/dir")` 的消息不含它。如果把 smoke 的判断抽成小函数，一并测。
- **运行**：`.venv\Scripts\python.exe -m pytest tests/test_financial_dat.py -q`。合并到主仓后再跑全套，以退出码 0 为准；这个环境的 pytest 汇总行有时不打印。

### 4.2 真实数据离线测试（**用户确认 QMT 下载结束后**做，只读）
- **前提**：用户说下载完了，且 `/financial/status` 里最新文件修改时间已超过 10 分钟。
- **T1 布局**：M3 升级后的 `financial_layout_check.py` 分别跑现网目录和快照，退出码都是 0。如果 ini 哈希变了，说明 QMT 升级了字段列表，**停下来报告**，不要继续。
- **T2 非报表类的公告日方向**（D3，优先）：
  - 用 308 只样本（`data/financial_schema_work/ts_other/sample.csv`）比对：
    - 股东户数：QMT `SHAREHOLDER` 对 Tushare `stk_holdernumber`（`ts_other/holdnum_*.csv.gz`）的 `ann_date`；
    - 十大股东：对 `top10_holders` 的 `ann_date`；
    - 主要指标：对 `fina_indicator`（`ts_all/indicator_*.csv.gz`）的 `ann_date`。
  - 对 QMT 公告日早于 Tushare 的记录：统计相差天数的分布；判断是否落在该公司的报告日上（用 `ts_all` 三大报表的 `f_ann_date` 集合）；判断数值是否一致。
  - **通过标准**：无法解释、且早于 Tushare 超过 1 天的不超过 0.5%。否则列出清单报告用户，**不要改数据**。
- **T3 残余清单**（D1、D2）：导出两份 CSV 到 `data/financial_schema_work/`：
  - 约 370 条“早于公开、又不在公司报告日”的版本；
  - 资产负债表约 3915 条 Tushare 里没有的第 2 版及以后的版本，并标出是否落在公司报告日。
  - 统计比例，写进 `financial_data.md`。
- **T4 新数据复跑对账**：用 M9 的 `compare` 跑下载后的数据。主要数字和 11-03 相比变化不超过 ±1%；报告新出现的版本数（按公告日统计）。
- **T5 文本完整性**：扫描两张股东表全部行的 `name` 和 `nature` 里有没有 U+FFFD（解码失败的替换字符），期望为 0，有就列出。
- **T6 十大股东**：
  - (a) 全市场 `latest` 名单里，同一 (code, period) 内股东名重复的组数；
  - (b) 重做十大流通股东 2010–14 年的比对：Tushare 按 `holder_name + hold_amount` 去重，用多重集合匹配，相对误差 1e-4。
  - **通过标准**：(a) 约等于 0，或给出清单；(b) ≥ 95%，否则继续查原因。
- **T7 同日双记录**（D5）：17 处两条候选分别和 Tushare 任意 report_type 比对，看哪条对。如果“取前一条”更常对，就报告并建议改规则。
- **T8 证据合理性表**：导出 CSV，列出全部 `verified` 字段的 `label` 和证据里的 Tushare 列名，交给用户或高阶模型人工签字，标出语义明显不一致的项。

### 4.3 线上测试（8002；**收盘后**；重新部署前用一句话征得用户同意）
- **部署步骤**：
  1. 工作树测试通过后，主仓 `git merge --ff-only <分支>`；
  2. `uv sync --dry-run --inexact` 必须显示 `Would make no changes`；
  3. `.\run_market.ps1 stop`，等守护进程约 45–70 秒内拉起；
  4. `/health` 正常。
- **I1**：`query_smoke.py 127.0.0.1:8002` 全部 PASS（含新增项）；`query_stress.py 127.0.0.1:8002` 全部 PASS（含 M10）。
- **I2 负载**：
  - 4 个全市场查询并发，再加 4 个排队；
  - 期间 `/health` 最大 < 1 秒、tick 的 p95 < 500ms；进程内存峰值 < 2GB；
  - 没有 500；只有超过准入的才返回 429；
  - `logs/market/supervisor.log` 没有新的重启记录。
- **I3 客户端放弃**：
  - 发 3 个大查询，客户端超时设 1 秒，让它们中途放弃；
  - 60 秒内服务端线程池应空闲（一个小查询能在 1 秒内返回）；
  - 内存回到基线附近，进程线程数（`Get-Process -Id <pid> | Select Threads`）不持续增长。
- **I4 8001/8003**（**只有用户明确批准**，而且是收盘后它们本来就要重启时）：
  - 先跑 `uv sync --dry-run --inexact`，再重启；
  - 看 `/health`；
  - 8001 跑 smoke，财务项应显示 `SKIP … not configured`；
  - 8003 只看 `/health`。
  - 本轮默认不做。
- **I5 下载期间观察 QMT 怎么写文件**（用户下次下载时告诉施工方再做）：
  - 写一个只读观察脚本，每 0.2 秒对正在被写的那张表抽样若干文件：做 `stat`，并尝试打开读取；
  - 记录文件变短（截断）、`PermissionError`、文件被替换（文件 ID 变化）三类事件；
  - 目的是验证 M1、M3 的前提。
  - 今天 10:41–10:45 已看到的是“逐表、逐文件重写”，但 QMT 打开文件的方式还没观察到。
- **I6 每日更新会不会丢版本**（用户这次下载结束后马上做，高阶模型或施工方都可以）：
  - 对快照和现网目录逐个文件比较：
    1. 快照里有、现网没有的文件，可能是退市后被删；
    2. 快照里每条记录（按 416 / 1264 等字节整条比较）在新文件里是否还在，用多重集合比较，不要求位置相同；
    3. (period, announce) 还在、但字节变了的记录数，也就是“静默改值”；
    4. 新增记录按公告日统计；
    5. 每个报告期的最早版本是否还在。
  - **通过标准**：旧记录 0 丢失、0 静默改值。
  - 否则**停下来报告用户**，由用户决定是否做本地版本归档。归档不在本轮范围。

## 5 施工约束

- **红线**：
  - 不下单、不撤单；
  - 不碰经济账本（`shared_account.sqlite3` 等）；
  - 不读、不打印 `.env`、token、账号、密钥；
  - 不 push，不 `git add -A`，不 `reset --hard`，不 `clean -fd`；
  - 保留用户未提交的文件（`docs/step3/…`、`pelican-*.html`、`scripts/step2-*.json` 等）；
  - 8001/8003 只有用户批准才能重启；8002 重新部署前先问用户一句。
- **不要改 `pyproject.toml`**：一改，`uv run` 就会重装项目，而三个网关共用 `.venv\Scripts\qmt-bridge.exe`，被占用时会装不上、服务起不来。11-03 8002 因此宕了约 5 分钟。要随包分发的新运行时文件写进 `MANIFEST.in`。**每次部署前**都要用 `uv sync --dry-run --inexact` 确认 `Would make no changes`。
- **QMT 下载中不做全市场读取测试**：先看 `/financial/status`（M8 做完后看 `possibly_downloading`）。
- **在独立工作树里施工**：`git worktree add C:/Users/Administrator/.devspace/worktrees/qmt_gate-finhard -b codex/financial-hardening-20261103 2e16c89`。
  - 工作树里跑测试要设 `ACCOUNT_ID=TEST_ONLY`、`PYTHONPATH=src`。
  - `tests/test_backend_selection.py` 有 4 个用例在工作树里本来就失败（缺受控目录），全套测试要在主仓合并后跑。
- **环境上的坑**：
  - 用 `D:\src\qmt_gate\.venv\Scripts\python.exe`，并设 `PYTHONIOENCODING=utf-8`；
  - Git Bash 会把 `/health` 这类参数改写成 Windows 路径，传参时设 `MSYS_NO_PATHCONV=1`；
  - Bash 的 heredoc 里同时有中文和引号时容易失败，脚本用 Write 工具写成文件再执行；
  - 独立测试实例：仿照 `scripts` 外的临时脚本，只挂 `/financial/*` 路由，端口 8012，设占位 `ACCOUNT_ID`，测完停掉，不要占用 8001/8002/8003；
  - Tushare 只在 WSL 里拉：`wsl -d Ubuntu-24.04 -u wjc -- bash -lc 'cd /home/wjc/src/github/etf/etf_data_fetcher && .venv/bin/python <脚本>'`，用 `tushare_official.OfficialTushareClient` 和 `tushare_runtime.load_tushare_runtime_settings`，不打印 token，每秒 1–2 次没问题；
  - 已有的原始数据先用，不要重复拉。
- **最小改动**：不新增服务、不加通用平台、不加证据包机制。

## 6 施工顺序

1. M1、M2、M4、M13，以及 U2、U3、U11。这几项小而独立，先做。
2. M3：先在快照上逐条核实指纹，再改字段表、读取器和检查脚本；跑 U5。
3. M5、M6、M8、M11，以及 U4、U6、U7、U8、U10。
4. M7，以及 U9。
5. U1：从快照抽真实记录。
6. M9：迁移生成和对账工具。等用户确认下载结束后做 T1–T8，同时由高阶模型或施工方做 I6。
7. M10、M12。
8. 征得用户同意后重新部署 8002，做 I1–I3。
9. 汇报：每项是否完成及数字；没做的写明原因；不能把“写好了”说成“验证过”。

## 7 完成标准

- [ ] P0 的 M1–M4 全部合入，并有对应测试：U1、U2、U3、U5、U11。
- [ ] `tests/test_financial_dat.py` 和主仓全套测试的退出码都是 0。
- [ ] `financial_layout_check.py` 在现网目录和快照上退出码都是 0。
- [ ] 8002 上 smoke 和 stress 全部通过；I2、I3 的指标达标。
- [ ] T2 达标，或已把清单报告给用户。
- [ ] I6：旧记录 0 丢失，或已报告用户。
- [ ] HANDOFF.md、verification-log.md、financial_data.md、research_query.md 已更新。
- [ ] 本地提交完成，未推送。

## 8 不在本轮范围

- 退市股和北交所的补全：属于研究侧，用 Tushare 补。
- 本地版本归档：等 I6 结果再由用户决定。
- 读实盘 QMT 的 Finance 目录。
- 把财务路由从 8001/8003 摘掉：没有配置目录时只返回 503，暂不需要。
