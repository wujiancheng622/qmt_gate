# 财务报表查询（QMT 本地文件，只读）

网关直接读 QMT 下载到本地的财务文件（`datadir\Finance\SH|SZ\86400\<代码>_700x.DAT`）：

- **不经过桥、不调用 QMT 接口、不能下单**。
- 8002（研发行情）和 8001 用同一份代码，都有这三个接口。研发和回测连 8002。

## 为什么不用 QMT 自己的财务接口
- `get_raw_financial_data` 对同一报告期只给最新（重述后）的一个值。
- `announce_time` 模式下，同一天公告的年报和一季报会互相覆盖。
- 所以它**不能还原“当时知道什么”**（2026-11-02 实测）。
- 本地文件里，同一报告期的每一次公告（原始数、重述数）各存一条记录。网关把它们连同公告日一起返回，所以能做不含未来数据的研究。

## 接口
| 接口 | 作用 |
|---|---|
| `GET /api/v1/financial/tables` | 8 张表、全部字段、每个字段的核对状态和说明（见下） |
| `GET /api/v1/financial/status` | 每张表的文件数、最新和最旧文件时间；`possibly_downloading`：10 分钟内有文件变过，说明 QMT 可能正在下载 |
| `POST /api/v1/financial/query` | 查数据 |

8 张表：

| 表 | 内容 | 字段数 |
|---|---|---|
| `ASHAREBALANCESHEET` | 资产负债表 | 141 |
| `ASHAREINCOME` | 利润表 | 66 |
| `ASHARECASHFLOW` | 现金流量表 | 105 |
| `PERSHAREINDEX` | 主要指标 | 32 |
| `CAPITALSTRUCTURE` | 股本 | 4 |
| `SHAREHOLDER` | 股东户数 | 6 |
| `TOP10HOLDER` | 十大股东 | — |
| `TOP10FLOWHOLDER` | 十大流通股东 | — |

`/financial/query` 请求体：
```json
{"codes": ["600519.SH", "000001.SZ"],      // 也可以是单个代码，或 "all"（第一张请求表有文件的全部股票）
 "tables": ["ASHAREINCOME"],               // 也可以是单个表名，或 "all"
 "fields": ["revenue_inc", "net_profit_excl_min_int_inc"],   // 省略=该表全部字段；可写 "表名.字段"；写错名字返回 422
 "start_period": "20200101", "end_period": "20261231",       // 按报告期过滤，可省略
 "as_of": "20240430",                      // 只看当日及之前已公告、且报告期不晚于当日的版本，可省略
 "versions": "latest"}                     // "latest" 每个报告期取可见的最新版；"all" 返回全部版本
```

**返回结构**：
- 数据在 `tables.<表>.columns / rows`，按列名对应。
- **前六列固定**：
  - `code`、`period`（报告期）、`announce`（这一版的公告日）；
  - `version`：第几版，是在 `as_of` 可见范围内数的序号，所以会随 `as_of` 变化；
  - `n_versions`：可见版本数；
  - `first_announce`：这个报告期最早可见的公告日，做“首次披露”类研究用这一列。
- 第七列起是字段。
- `files`：每只股票文件的修改时间、记录数、最新公告日。
- `warnings`：缺文件、可能正在下载、日期无效被跳过的记录、点名了永远为空的字段等。

**数值约定**：
- QMT 的“无值”返回 `null`。QMT 不把缺值存成 0：2019–2026 年三大报表里，Tushare 有非零值的格子没有一个被 QMT 存成 0。
- 金额单位元，股本单位股，比率照 QMT 原值（与 Tushare 一样是百分数）。
- 利润表和现金流量表是**年初至今累计**口径。

Python（`QMTClient`，连 8002）：
```python
res = await client.get_financial("600519.SH", "ASHAREINCOME", ["revenue_inc"], as_of="20240430", versions="all")
```
- SDK 遇到 429（排队满）或 503（QMT 正在写文件）会退避重试。
- 超时和 504 不重试，因为那个查询还在服务端执行。
- 单次超时默认 300 秒。

## 使用要点
- **回测取数**：
  - 用 `as_of=信号日` + `versions="latest"`。`as_of` 要求公告日和报告期都不晚于当天，所以看不到“已公告、未生效”的股本变动，也看不到日期在后的股东名单。
  - 公告日当天算可见，而公告常在收盘后发布，**回测要 T+1 才能成交**。
  - 不要用 `as_of` 为空的结果做历史回测。
  - 算单季或 TTM 时，各季度要用同一个 `as_of` 下的版本。
- **上市前的记录**：IPO 招股书里的历史报表，公告日是 QMT 给的早于上市的日期，不是真实公开日。回测股票池按上市日过滤后不受影响。
- **版本**：
  - 同一报告期的“版本”可能数值完全相同（次年报告里的比较数重新出现），这是冗余，不影响取值；看“首次披露”用 `first_announce`。
  - 同一报告期、同一公告日有两条记录时取文件里靠后的一条。全库只有 1 处核心数值不同，两条都对不上 Tushare。
- **十大股东**：
  - 公告日是逐行的，`latest` 按**每个名次**取最新。
  - `period` 可以是非季末日。这类名单是 QMT 记的**临时变动**：常见是第 1 名换成事件后的新持股，第 2–10 名沿用上一份名单的旧行。所以同一股东可能出现两次（约 1480 份名单，几乎全在非季末日）。
  - 做十大股东分析时优先用季末（0331/0630/0930/1231）的名单。
  - `rank` 可以大于 10（股改等长名单）；`as_of` 下一份名单可能只见到部分名次。
  - 2016 年以前持股数只有约 6 位有效数字。
- **近期数据会被 QMT 就地修订**（2026-11-03 实测）：
  - 下载更新时，几周内的股本记录和股东户数记录会被直接改写，而不是新增一个版本。例如 7 只股票 2026 年三季度股东户数的公告日从 10-24~10-28 被改到 10-08/10-10，数值不变。
  - 用最近一个月的股本和股东数据做“当时知道什么”的判断时要留余量。
  - 三大报表和主要指标的旧记录逐字节没变。
- **请求大小**：
  - 一次最多返回 500 万个单元格，超了返回 422。
  - 全市场全部字段的资产负债表约 1.5 年一批，十大股东约 1–2 年一批。
  - 指定字段可以一次取全历史：三大报表各约 30–37 万行、15–19MB、约 3.5 秒。
- **并发**：财务查询同时执行 2 个、排队 4 个，再多立即返回 429（SDK 会自动重试）。客户端超时或断开不会让服务端多跑查询。
- **QMT 下载期间**：
  - QMT 是一张表接一张表地重写文件，下载中跨表查询可能拿到新旧混合的数据，此时 `warnings` 和 `/financial/status` 都会提示。
  - 刚改过的文件要稳定 0.5 秒才读；文件被占用或一直在变就返回 503，不会返回半截数据。
  - 生产取数放在下载结束后。
- **QMT 换了文件格式时**：读取器会校验每个文件的布局指纹、文件大小是否为整条记录的倍数、日期是否有效，不符就返回 503（`file layout check failed`），不会返回错位的数字。遇到时跑下面“部署与更新”里的检查脚本。

## 字段核对状态（`/financial/tables` 里每个字段都有 `status`）
- `verified`：用 QMT 自己的接口和/或官方 Tushare 比对过，`evidence` 写明比了多少点。
- `order`：位置取自 QMT 字段表的顺序，但 Tushare 没有对应列，或者对不上（`net_incr_fund_borr_ofi`）。这类字段别单独依赖。
- `constant`：十大股东的“变动原因”每行都是“不变”，不是真实数据，要写明字段名才返回。
- `no_data`：2007–2026 全部记录里都没有值，永远是 `null`。包括现金流量表的间接法补充项、十大股东的“股东类型”。
- 字段的 `note` 记录了**名字和实际含义不同**的字段，用之前要看：
  - `revenue_inc` 是营业收入（Tushare 的 `revenue`），不是营业总收入；
  - `int_inc` 是利息**净**收入；
  - `other_compreh_inc` 是其他收益；
  - `il_net_loss_disp_noncur_asset` 是资产处置收益；
  - `long_term_liabilities` 等于非流动负债合计减长期借款；
  - `fix_assets`、`constru_in_process` 2018 年起是分别含固定资产清理、工程物资的合计；
  - `total_operating_cost` 2018 年起与 Tushare 的 `total_cogs` 口径不同，这里是报表原行。

## 验证结果（QMT 2007–2026 全量 vs 官方 Tushare 全部季度、全部报告类型）
可以重复运行：`scripts/financial_tushare_recon.py`，见下文。

- **位置**：每一个有值的位置都有字段，`scripts/financial_layout_check.py` 逐文件核过（11-03 下载前后都通过）。结构体内部的填充位不返回，而是作为布局指纹（约 100 万条记录全部一致）。
- **字段**：三大报表和主要指标共 200 多个有值字段，按 2007–12、2013–18、2019–26 三个年代在版本匹配的记录上比对，两边都有值时一致率 ≥90%（多数 ≥97%），没有发现错位。例外写在 `note` 里。
- **真实记录回归测试**：`tests/test_financial_dat.py` 用从 QMT 文件里截出的 600519、601398 真实记录，对照 Tushare 的数值和公告日。其中包括 600519 2022 年资产负债表的原始数和调整数。
- **防未来数据（三大报表）**：
  - 上市后的首个版本，公告日与 Tushare 最早公开日一致：利润表 99.56%、资产负债表 99.71%、现金流 99.58%。
  - QMT 某个版本的数值早于 Tushare 首次公开的，上市后三表合计约 2470 条（约 100 万个版本里的 0.25%）。
  - 其中约 2100 条落在公司自己的报告日：QMT 记下了中报里披露的期初调整数，而 Tushare 要到下一年报才记。
  - 其余约 370 条（0.04%）未能解释，属于已知残余。清单见对账工具输出的 `*_earlier_than_tushare.csv`。高度敏感的研究用 Tushare 交叉核对。
- **防未来数据（其他表，308 只样本，上市后）**：比较 QMT 每期最早公告日与 Tushare 最早 `ann_date`：
  - 主要指标：一致 99.7%，早于 Tushare 且无法解释的 0.03%。
  - 股东户数：一致 95.1%。早于 Tushare 超过 1 天、又不在公司报告日的有 0.84%，中位早 5 天。但其中 273/290 条是**非季末**的户数（如 2022-02-28 这种临时披露的口径）：QMT 的日期在截止日后 1–12 天，像真实的披露日；Tushare 对这类记录的日期有时晚两年，像入库日。季末户数早于 Tushare 的只有 17 条（约 0.07%）。用股东户数做因子时**优先用季末户数**；非季末户数的公告日没有第三方能证实。
  - 十大股东第 1 名：一致 97.9%，早于 Tushare 且无法解释的 0.73%，中位早 3 天，没有再细分。
  - 清单见对账工具输出的 `holder_number_earlier_than_tushare.csv`。
- **覆盖**：上市期内 Tushare 有而 QMT 没有的股票·报告期，利润表 117、现金流 330、资产负债表 569（约 27 万个里）。QMT 从 2007-09-30 报告期开始，2007 年上半年没有。
- **其他表的数值**：
  - 总股本 99.8%–100%；流通股 97%–100%。
  - 股东户数 99.6%。
  - 十大股东按持股数多重集合比较：2019 年起 99.9%，2013–18 年 89%，2007–12 年 81%。2016 年前 QMT 的持股数只有约 6 位有效数字。
  - 十大流通股东：2019 年起 99.9%，2007–12 年 90%，2013–18 年 85%。
  - 自由流通股 78%–87%，是各家算法不同。
- **每日更新**：2026-11-03 的下载没有删除任何文件或报告期，也没有把最早版本推后。三大报表和主要指标的旧记录逐字节不变；近期的股本、股东户数记录有就地修订（见上文）。快照在 `data/financial_snapshot_20261103`。

## 覆盖范围（和 Tushare 的差别）
- QMT **只有当前仍上市的沪深股票**：5230 只；338 只退市股一只都没有；没有北交所；B 股只有部分表。
- 所以做历史回测必须用 Tushare 补退市股，否则有幸存者偏差。
- 两边不一致时只标出，不自动取舍。

## 交叉验证（Tushare）
```
# 1) 在 WSL 里拉取（官方 Tushare，可断点续拉）
wsl -d Ubuntu-24.04 -u wjc -- bash -lc 'cd /home/wjc/src/github/etf/etf_data_fetcher && .venv/bin/python /mnt/d/src/qmt_gate/scripts/financial_tushare_recon.py pull --out /mnt/d/src/qmt_gate/data/financial_recon/tushare'
# 2) 在 Windows 上对账
.venv\Scripts\python.exe scripts/financial_tushare_recon.py compare --ts data/financial_recon/tushare --out data/financial_recon/summary.json
```
输出：

- `summary.json`：各项比例和计数。
- 若干 CSV：早于 Tushare 的记录清单等。

QMT 有大更新或升级后跑一次，和上面的数字比一比。

## 部署与更新
- **配置**：启动器读 `market.env` 时不能保证中文路径正确，所以用 ASCII 目录联接：
  1. `New-Item -ItemType Junction -Path runtime\qmt_finance -Target "D:\国金QMT交易端模拟\datadir\Finance"`；
  2. 在 `runtime\service\market.env` 里加 `QMT_FINANCIAL_ROOT=D:\src\qmt_gate\runtime\qmt_finance`；
  3. 重启 8002（`run_market.ps1`）。
  - 没配置时三个接口返回 503，消息里写着 `not configured`。配置了但目录不存在，消息不同，`query_smoke` 会判为失败。
- **数据更新**：靠 QMT 里每天的财务数据下载，网关自己不下载。每次大批量下载或升级 QMT 后跑：
  ```
  python scripts/financial_layout_check.py "D:/国金QMT交易端模拟/datadir/Finance" "D:/国金QMT交易端模拟/config"
  ```
  退出码非 0 就先处理再用。
- **字段表**：`src/qmt_bridge/financial_schema.json` 由 `tools/financial_schema/` 生成，什么时候、怎么重新生成见那里的 README。
- **不要改 `pyproject.toml`**：一改，三个网关下次启动都可能因为 `uv` 重装失败而起不来。要随包分发的文件写进 `MANIFEST.in`。
