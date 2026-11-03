# 财务报表查询（QMT 本地文件，只读）

网关直接读 QMT 下载到本地的财务文件（`datadir\Finance\SH|SZ\86400\<代码>_700x.DAT`），**不经过桥、不调用 QMT 接口、不能下单**。8002（研发行情）和 8001 同一份代码，都有这三个接口；研发/回测连 8002。

## 为什么不用 QMT 自己的财务接口
`get_raw_financial_data` 对同一报告期只给最新（重述后）的一个值，`announce_time` 模式同日公告的年报和一季报还会互相覆盖，**不能还原“当时知道什么”**（2026-11-02 实测）。本地文件里同一报告期的每一次公告（原始、重述）都各存一条记录，网关把它们连同公告日一起返回，所以能做不含未来数据的研究。

## 接口
| 接口 | 作用 |
|---|---|
| `GET /api/v1/financial/tables` | 8 张表、全部字段、每个字段的核对状态（见下） |
| `GET /api/v1/financial/status` | 每张表的文件数、最新/最旧文件时间（看 QMT 最近一次下载有多新） |
| `POST /api/v1/financial/query` | 查数据 |

表：`ASHAREBALANCESHEET` 资产负债表（141 字段）、`ASHAREINCOME` 利润表（66）、`ASHARECASHFLOW` 现金流量表（105）、`PERSHAREINDEX` 主要指标（32）、`CAPITALSTRUCTURE` 股本（4）、`SHAREHOLDER` 股东户数（6）、`TOP10HOLDER` 十大股东、`TOP10FLOWHOLDER` 十大流通股东。

`/financial/query` 请求体：
```json
{"codes": ["600519.SH", "000001.SZ"],      // 或 "all"（QMT 里有该表文件的全部股票）
 "tables": ["ASHAREINCOME"],               // 或 "all"
 "fields": ["revenue_inc", "net_profit_excl_min_int_inc"],   // 省略=该表全部字段；可写 "表名.字段"
 "start_period": "20200101", "end_period": "20261231",       // 按报告期过滤，可省略
 "as_of": "20240430",                      // 只看当日及之前已公告的版本，可省略
 "versions": "latest"}                     // "latest" 每个报告期取可见的最新版；"all" 返回全部版本
```
返回 `tables.<表>.columns / rows`（按列名对应），前五列固定：`code, period(报告期), announce(公告日), version(第几版), n_versions(可见版本数)`，之后是字段。`files` 给出每只股票文件的修改时间、记录数、最新公告日；`warnings` 说明缺文件、文件正在写入、日期无效被跳过的记录。QMT 的“无值”返回 `null`。金额单位元，股本单位股，比率照 QMT 原值。

Python：`await client.get_financial(["600519.SH"], ["ASHAREINCOME"], ["revenue_inc"], as_of="20240430", versions="all")`（`QMTClient`）。

## 使用要点
- **回测取数**：用 `as_of=信号日` + `versions="latest"`。`as_of` 要求公告日和报告期都不晚于当天，所以看不到“已公告、未生效”的股本变动，也看不到日期在后的股东名单。公告日当天算可见，而公告常在收盘后发布，**回测要 T+1 才能成交**。不要用 `as_of` 为空的结果做历史回测。
- **上市前的记录**：IPO 招股书里的历史报表，公告日是 QMT 给的早于上市的日期，不是真实公开日。回测股票池按上市日过滤后不受影响。
- **版本**：同一报告期的“版本”可能数值完全相同（次年报告里的比较数重新出现），这是冗余，不影响结果。同一报告期同一公告日有两条记录时取文件里靠后的一条（全库 17 处数值不同）。
- **十大股东**：公告日是逐行的，一份名单常常只有第 1 名是新日期，其余沿用旧日期，所以 `latest` 按**每个名次**取最新。`period` 可以是非季末日（临时披露），`rank` 可以大于 10（股改等长名单），`as_of` 下一份名单可能只见到部分名次。
- **请求大小**：一次最多返回 500 万个单元格，超了 422。全市场全部字段的资产负债表约 1.5 年一批，十大股东约 1–2 年一批；指定字段可以一次取全历史（三大报表各约 30–37 万行、15–19MB、约 3.5 秒）。财务查询同时最多跑 2 个，其余排队，最多等 120 秒后返回 429。
- **QMT 下载期间**：刚改过的文件要稳定 0.5 秒才读，一直在变就返回 503，不会返回半截数据。60 秒内有文件变过时 `warnings` 会提示，此时结果可能还没更新全，生产取数放在下载结束后。

## 字段核对状态（`/financial/tables` 里每个字段都有 `status`）
- `verified`：用 QMT 自己的接口和/或官方 Tushare 比对过，`evidence` 写明比了多少点。
- `order`：位置取自 QMT 字段表的顺序，Tushare 没有对应列，或（`net_incr_fund_borr_ofi`）对不上。这个字段别单独依赖。
- `constant`：十大股东的“变动原因”每行都是“不变”，不是真实数据；要写明字段名才返回。
- `no_data`：2007–2026 全部记录里都没有值，永远是 `null`，包括现金流量表的间接法补充项、十大股东的“股东类型”。
- 字段的 `note` 记录了**名字和实际含义不同**的字段，用之前要看：`int_inc` 是利息**净**收入；`other_compreh_inc` 是其他收益；`il_net_loss_disp_noncur_asset` 是资产处置收益；`long_term_liabilities` 等于非流动负债合计减长期借款；`fix_assets`、`constru_in_process` 2018 年起是含清理、工程物资的合计；`total_operating_cost` 2018 年起与 Tushare `total_cogs` 口径不同（报表原行）。

## 验证结果（2026-11-03，QMT 2007–2026 全量 vs 官方 Tushare 全部季度、全部报告类型）
- **位置**：每一个有值的位置都有字段，`scripts/financial_layout_check.py` 逐文件核过。结构体内部的填充位不再返回。
- **字段**：三大报表和主要指标共 200 多个有值字段，按 2007–12、2013–18、2019–26 三个年代在版本匹配的记录上比对，两边都有值时一致率 ≥90%（多数 ≥97%），没有发现错位；例外都写在 `note` 里。
- **防未来数据**：上市后的首个版本，公告日与 Tushare 最早公开日一致 99.6%。QMT 版本的数值早于 Tushare 公开的，上市后三表合计约 2470 条（约 100 万版本里的 0.25%），其中约 2100 条落在公司自己的报告日，是 QMT 记下了中报里的期初调整数、Tushare 要到下一年报才记；其余约 370 条（0.04%）未能解释；这些早于 Tushare 的记录里，首个版本约 300 条。这部分是已知残余，高度敏感的研究用 Tushare 交叉核对。
- **覆盖**：上市期内 Tushare 有而 QMT 没有的股票·报告期：利润表 117、现金流 330、资产负债表 569（约 27 万里）。QMT 从 2007-09-30 报告期开始，2007 上半年没有。
- **其他表**：总股本 99.9%；流通股 97–100%；股东户数 99.6%；十大股东 2017 年起 99.9%，2016 年前持股数只保留约 6 位有效数字（万分之一容差下 2010–14 年十大股东 97.6%；十大流通股东同口径 68.1%，原因未查，用时看 `note`）；自由流通股 78–87%（各家算法不同）。
- **未验证**：QMT 每日更新是否保留旧版本。2026-11-03 的快照在 `data/financial_snapshot_20261103`，更新后逐文件比较。

## 覆盖范围（和 Tushare 的差别）
QMT **只有当前仍上市的沪深股票**（5230 只；退市 0/338，没有北交所；B 股只有部分表），所以做历史回测必须用 Tushare 补退市股，否则有幸存者偏差。两边不一致时只标出，不自动取舍。

## 部署与更新
- 启动器读 `market.env` 时不能保证中文路径正确，所以用 ASCII 目录联接：`New-Item -ItemType Junction -Path runtime\qmt_finance -Target "D:\国金QMT交易端模拟\datadir\Finance"`，在 `runtime\service\market.env` 加 `QMT_FINANCIAL_ROOT=D:\src\qmt_gate\runtime\qmt_finance`，重启 8002（`run_market.ps1`）。未配置时三个接口返回 503。
- 数据更新靠 QMT 里每天的财务数据下载，网关不下载。每次大批量下载或升级 QMT 后跑 `python scripts/financial_layout_check.py "D:/国金QMT交易端模拟/datadir/Finance"`：报出“有值但没有字段的位置”说明 QMT 开始存新数据或布局变了，处理完再用。
- 字段表 `src/qmt_bridge/financial_schema.json` 由 QMT 的 ini 字段列表加上述核对生成。
