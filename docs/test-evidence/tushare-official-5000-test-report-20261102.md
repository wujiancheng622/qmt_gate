# 官方 Tushare 5000 积分订阅完整测试报告

**报告日期：** 2026-11-02

**实际取数窗口：** 2026-11-01 23:18:53 至 2026-11-02 10:24:32（北京时间，UTC+8）

**对象：** 官方 Tushare Pro 5000 积分账号的只读接口能力与样本行为

**报告用途：** 保存测试范围、实测结果、已知差异及复核边界，供以后审核

## 执行摘要

官方订阅的本轮计划内测试执行已经结束，覆盖官网接口清单筛选、固定条件查询、字段投影、分页边界、15 年以上历史样本、真实 Python SDK `pro_bar` 组合、重复性、响应速度和 4 小时稳定性。最终能确认的是**记录范围内的接口与参数可用性**，不能据此认证所有证券、日期、财报版本和字段都完整准确。

163 个候选接口中，160 个属于文档门槛不高于 5000 积分或官网未注明门槛的正式候选；这些接口的已测读取最终均取到样本。另有 2 个接口只观察到有限试用权限，不能算 5000 积分正式权限；旧接口名 `stk_account_old` 返回错误，未通过。另 88 项因高积分门槛、独立权限、写操作或账户操作未纳入本轮。

160 个固定查询范围各重复 3 轮，三轮均与基准的完整记录多重集合一致。4 小时稳定性有 24 轮、120 次首试，全部成功且没有记录到同参回包变化。稳定性期间有新代理对比请求并行，故成功计数有效，但该时段的延迟不能解释为完全无并行网络负载下的官方单独性能。

审核时应优先关注几个明确边界：ETF 复权因子无 `limit` 请求只返回 2600 行且仍有后续页；期货 `fut_settle` 的 2018-11-14 SHFE 精确查询为空；一个 ETF 日线记录的涨跌额不自洽；股票周线输出 `end_date` 晚于 `trade_date` 28 天；期货仓单到期字段名与文档不一致。它们不推翻其他接口样本，但需要使用方按本报告约束字段解释和完整性判断。

## 测试状态与结论口径

测试采集和计划的稳定性进程均已结束。运行状态文件在 2026-11-02 01:46:13 UTC 留为 `OFFICIAL_FINAL_REVIEW_REQUIRED`，含义是原流程没有写入机器完成门；本报告整理了已留存证据和实际限制，不把旧状态改写为“全部数据正确”或“全量验收通过”。

本报告中的“可用”指本次官方通道针对表内参数拿到结构可解释的回包；“字段通过”指所测输出列名和请求投影符合记录中的文档字段；“重复一致”指相同固定请求得到相同完整记录多重集合。它们不等于全市场覆盖、历史无缺口、实时更新 SLA 或经济含义绝对正确。空表、HTTP 200、列存在或脚本结束本身都不算完整通过。

本轮只读查询没有执行下单、撤单、账户写入、Dataset 发布或账本更新。官方接口的结论与另行进行的新旧代理对比保持分开；代理差异不混入下文官方接口通过数。

## 1. 范围、权限与频次

### 1.1 接口范围

官网目录和接口文档合并后纳入 163 个候选，另 88 项排除。候选按测试属性分为：

| 分类 | 数量 | 处理方式 |
|---|---:|---|
| 官网文档门槛不高于 5000 积分的正式候选 | 156 | 纳入样本、过滤/字段检查；表格逐接口列出官网门槛 |
| 官网文档未注明最低积分的补充候选 | 4 | `namechange`、`hsgt_top10`、`index_weight`、`fut_weekly_monthly`；只记实测样本，不推断正式门槛 |
| 只观察到有限试用的接口 | 2 | `report_rc`、`moneyflow_mkt_dc`；不算 5000 积分正式权限 |
| 旧接口名不可用 | 1 | `stk_account_old`，官方返回 40101“请指定正确的接口名” |
| **候选合计** | **163** | 以上分类互斥 |

88 项排除由 86 项“门槛超过范围、独立权限或写接口”的混合类别和 2 项账户操作组成。分钟数据、实时数据、港美股专属数据、新闻公告、因子库、自选组合及任何写操作等独立权限/操作不因账户有 5000 积分而自动视为已包含。

### 1.2 官方积分与频次文档

测试时保存的 Tushare 官方《积分与频次权限对应表》说明：120 分档为每分钟 50 次、每日 8000 次，且只开放非复权日线；2000 分以上表格档为每分钟 200 次、每个 API 每日 100000 次；5000 分以上为每分钟 500 次，常规数据无每日总量上限。文档同时把分钟、实时、新闻、公告等列为单独权限，积分表不能替代逐项权限确认。权限页会调整，审核时应以当前官方页面及具体接口文档为准。[官方积分与频次表](https://tushare.pro/document/2?doc_id=290)；[官方接口权限说明](https://tushare.pro/document/1?doc_id=108)。

本轮没有对 500 次/分钟做压测或逼近额度的饱和测试；因此 500 次/分钟是官网规则记录，不是本轮实测达到的吞吐。实测中 `report_rc` 的试用通道明确限为 1 次/分钟，3 次过快请求返回 API code 40203；冷却后重查成功，另一次冷却后字段投影返回 11 行且与请求字段相符。`report_rc` 正式权限标为 8000 积分、试用每日 10 次；`moneyflow_mkt_dc` 正式门槛标为 6000 积分，试用每日次数在保存的权限材料中未注明。两者均不得计入 5000 积分正式可用范围。

## 2. 测试方法与工作项结果

| 工作项 | 实际覆盖 | 结果与边界 |
|---|---|---|
| 官方接口清单/基本可调用性 | 163 个候选；按官网文档核对接口名、最低积分和独立权限 | 162 个候选最终取得样本；`stk_account_old` 两次返回 40101，不支持此旧名称 |
| 指定实体/日期过滤 | 对正式候选及补充项使用记录的代码、日期、交易所或报告期参数 | 表内过滤结果通过；只代表实际输入，不代表每个字段组合 |
| 文档输出字段投影 | 160 个正式/补充候选；149 个由文档表自动识别后执行，11 个补读官方“输出参数”后执行 | 11 项补测均成功。57 个 API 的所选样本至少有一个输出字段全空；保留列存在与字段值非空的区别。`fut_rcpt_mat` 的 `fut_code` 文档名与回包 `ts_code` 不一致，详见第 4 节 |
| 固定范围重复 | 160 个查询范围 × 3 轮 | 每轮 160/160 与该范围基准记录多重集合相同；38 个范围触及请求 `limit`，仍属有界采样 |
| 低默认字段接口身份补测 | `cb_rate`、`bc_otcqt`、`bc_bestotcqt`、`fut_mapping` 各 3 轮 | 12/12 次成功并与基准记录集合一致，不与 160 个固定范围重复数相加 |
| 多行分页对照 | 146 个接口窗口，用 3+3 行页与 6 行单页比较 | 142 项记录集合相同；3 项出现排序/limit 选行差异，已保留并逐项审查；1 项受接口可用状态限制 |
| 扩大范围/深分页 | 38 个范围扩大查询；6 个接口最多 10 页 | 38 个扩大范围请求均执行成功。6 项中 5 项观察到后端耗尽标记；`bc_bestotcqt` 到本次测试上限 10000 行仍有更多数据，因此没有证明它已取全 |
| 长历史日线/ETF/因子 | `daily` 000001.SZ、`fund_daily` 159915.SZ、`fund_adj` 159915.SZ；2011-01-01 至 2026-10-30 | 股票日线 3822 行、ETF 日线 3613 行，分页/逐年/无 `limit` 数量一致且无重复日期键。复权因子分页 3614 行；无 `limit` 仅 2600 行且 `has_more=true`，逐年查询在重查 2018 传输失败后为 3614 行。不能依赖该接口无 `limit` 完整取回 |
| 真实 Python SDK / `pro_bar` | 8 种组合：股票日线、前复权、后复权、周线、月线、MA/换手率因子、ETF 原始日线、指数原始日线 | 8/8 有数据；逐项检查复权/MA/原始行情连接和核心值。SDK 对首根前收、涨跌幅和周/月量额有自己的重算/单位语义，不能将 SDK 展示值和 REST 原始字段未经换算直接逐列比较 |
| 响应速度 | 160 个同参请求 × 3 轮；另做默认新连接、进程内 IPv4、Session 复用诊断，各 15 次 | 3 轮混合样本中位数为 12.160/12.169/12.169 秒。连接建立成本占明显比例，数值不是 Tushare 后端处理时间，也不是峰值能力 |
| 默认网络稳定性 | 4 小时计划、每 10 分钟一轮、每轮 5 个闭合历史查询 | 24 轮、120 次首试全部成功；无同参重试、无记录到内容变化。实测覆盖和并行网络负载见第 6 节 |

### 2.1 官方请求错误与重试分类

`requests.jsonl` 共保存 2596 条官方测试请求记录，包含覆盖、重查、重复、速度、分页和传输失败后的补查；该总数不是独立 API 数，也不是成功率分母。日志中没有 HTTP 非 2xx 记录；API 层记录到 3 次 `report_rc` code 40203（1 次/分钟试用限制）和 2 次 `stk_account_old` code 40101。另有 14 条传输层错误记录（TLS/SSL 连接类）；它们与 API 权限错误分开处理，相关接口的后续样本在对应工作项中重新取得。空页记录主要来自偏移到末页、限定日期无成交或历史空数据；其中 `fut_settle` 2018-11-14 的空回包保留为未解决历史覆盖问题，未伪装成通过。

## 3. 历史、分页与字段结果

### 3.1 15 年以上数据样本

- `daily(000001.SZ)`：2011-01-04 至 2026-10-30，共 3822 行。offset 分页、逐年和无 `limit` 三种取法相等，分页中无重复日期键。
- `fund_daily(159915.SZ)`：2011-12-09 至 2026-10-30，共 3613 行。三种取法相等，无重复日期键。
- `fund_adj(159915.SZ)`：offset 分页 3614 行；逐年查询在定向重查后也为 3614 行。无 `limit` 请求只回 2600 行且返回 `has_more=true`。第一次逐年查询的 2018 年窗口遇到 SSL 传输错误，补查成功后才可比较；这不是权限失败。

因此日线两项的所测长历史读取方式互相吻合；因子接口必须显式分页或分年查询。这个样本不证明所有证券的全历史无缺失。

### 3.2 字段投影和分页

160 个接口的输出字段按官方文档投影测试，自动解析的 149 项加上人工依据输出字段表补测的 11 项全部执行。全空列可能是该公司、日期或报告期没有值，不作为权限拒绝。已明确发现 `fut_rcpt_mat` 文档列 `fut_code` 与返回列 `ts_code` 命名不一致；调用方应根据当前官方回包使用实际列名，并将文档差异单独跟踪。

分页测试同时比较了行数和完整记录，不只比较总数。146 个多行窗口有 142 个相同记录集合；3 个差异已归为排序/默认选行或 limit 语义并按扩大窗口复核，不是据此判定数据值错误。六个深分页接口中五个达到响应元数据的耗尽条件，`bc_bestotcqt` 只跑到本轮 10 页/10000 行边界，且 `has_more=true`。这 10 页是本轮停止边界，不是对 Tushare 后端极限的测量。

### 3.3 SDK 语义

八组 `pro_bar` 样本覆盖原始行情、前/后复权、周/月频率及移动平均/换手率字段。前后复权价格与复权因子在 SDK 输出精度下吻合；移动平均、成交量均线及换手率/量比合并字段按预期生成；ETF 和指数原始日线与对应 REST 行情核心字段一致。SDK 会重算首根 `pre_close` 和 `pct_chg`；周/月线与日线比较时，成交量出现约 100 倍、成交额约 1000 倍的单位关系（排除首个不完整周/月后比较）。应用需按周期/接口约定转换单位，不能把原始字段数值直接当同一单位。

## 4. 数据质量与第三方核对

### 4.1 ETF 2021-02-08 停牌日

`fund_adj(159915.SZ)` 有 2021-02-08 的复权因子，而 `fund_daily`、QMT8002 无填充查询和腾讯日线都没有该日成交 bar。易方达公告说明该 ETF 自 2021-02-08 开市起停牌，直至持有人大会决议公告后复牌。因子可以在停牌日存在，不应为了日期集合相等而伪造该日行情。此项结论是“日期差异由停牌解释”，不是数据缺失。

### 4.2 159915 2020-02-25 行内算术

官方 ETF 日线记录为 `close=2.195`、`pre_close=2.178`、`change=0.016`、`pct_chg=0.7346`、`vol=7141842`。按显示价格计算 `close-pre_close=0.017`，不等于 `change`；`pct_chg` 按 `change` 计算。所测核心 close/volume 与既有 QMT8002、腾讯记录一致，但涨跌额与涨跌幅存在内部不一致。3822 行股票日线在本轮选定算术检查中没有被标记；3613 行 ETF 日线有这一条。该审计是有限样本计算检查，不是逐字段、逐日的价格正确性证明。

### 4.3 `fut_settle` 历史空值

官方 `fut_settle` 在 2018-11-14 的 SHFE 查询为空；进一步指定 `AG1902.SHF` 仍为空。2026-10-30 的 SHFE 近期窗口能返回数据，证明近期查询路径可用，但不能证明旧年份完整。已有交易所原始结算资料与该历史窗口存在待裁决差异，故此项登记为历史覆盖未解决，不把空表计作“接口不支持”或“历史完整通过”。

### 4.4 股票周线 `end_date` 时点字段异常

`stk_weekly_monthly` 查询 `000001.SZ`、`trade_date=20251024`，省略或显式指定 `end_date=20251024` 均返回 `end_date=20251121`，晚于 `trade_date` 28 天；区间查询 2025-10-17 至 2025-10-24 也返回 `20251114`、`20251121` 两个标签。官方文档把该字段说明为“计算截至日期”。

2025-10-20 至 2025-10-24 的五日日线聚合与周线 OHLC 完全相同，成交量仅差 0.21；成交额按日线千元/周线元的单位关系换算后只差舍入量。因此现有证据支持“周线 `end_date` 元数据与文档语义不符”，但未证明 OHLC 使用了随后月份的价格。时点研究不能直接把该列当作可靠的数据可用时间。

## 5. 响应速度

默认网络新建连接、每轮 160 个不同 API/响应规模的混合查询：

| 轮次 | 请求数 | 中位响应时间 | P95 |
|---|---:|---:|---:|
| speed1 | 160 | 12.160 秒 | 12.194 秒 |
| speed2 | 160 | 12.169 秒 | 12.244 秒 |
| speed3 | 160 | 12.169 秒 | 12.218 秒 |

另以 3 个 API 做每条件 15 次的网络路径诊断：默认冷连接中位 12.162 秒/P95 12.222 秒；单进程 IPv4 诊断中位 0.147 秒/P95 0.165 秒；默认 Session 复用中位 0.040 秒，但 P95 仍约 12.152 秒，显示尾部仍有连接重建。测试机的官方域名 IPv6 TCP 连接探测超时、IPv4 可连接，说明本机连接路径对观测耗时有显著影响；本轮没有更改系统网络设置，也没有据此认定官方后端慢或异常。

代理比较请求与稳定性阶段共享了主机/网络：代理日志显示 313 条标记为 `new` 的请求落在官方稳定性窗口内。该并发不改变官方稳定性记录的 120 次成功，但意味着稳定性窗口的延迟受到共同资源负载影响。三轮主要速度测试和连接路径诊断在稳定性开始前完成；本节数值只描述本机测试配置。

## 6. 四小时稳定性实测

| 指标 | 实际结果 |
|---|---|
| worker 运行时间 | 4 小时，2026-11-02 05:38:38.996 至 09:46:13.754（北京时间） |
| 采样方式 | 默认网络；每 600 秒一轮；每轮依次请求 5 个接口 |
| 接口 | `trade_cal`、`daily`、`fund_daily`、`fund_adj`、`fund_div` |
| 完成轮数 | 24/24；无未完成轮 |
| 首试请求 | 120 次，120 次 `OK` |
| 相同请求重试 | 0 |
| 样本内容变化 | 0 条 |
| 实际首末请求开始时间 | 2026-11-02 05:38:38.997 至 09:36:45.519（北京时间），跨度 3 小时 58 分 06.5 秒 |

worker 结束时间比最后一轮请求晚约 9 分半，这是 10 分钟采样周期的尾部等待，不是额外请求覆盖。五个接口都是已闭合的历史窗口；这次测试不能证明全天/24 小时稳定、下一个收盘后的更新时效、峰值频次下稳定性或全接口在线率。

## 7. 已知限制及审核建议

1. 5000 积分权限可覆盖本报告列出的积分门槛内接口样本；不能替代单独权限，也不包括两项仅试用的接口。使用前按当前官方权限页和具体 API 文档复核门槛。
2. 数据测试按表中固定实体、日期和参数进行。财报修订、多资产全历史缺口、退市/停牌日期、最新数据时效及每个字段的经济含义没有逐个独立认证。
3. 读取大数据必须检查分页结束标记。`fund_adj` 已证明无 `limit` 可能不完整；`bc_bestotcqt` 本轮十页测试未取尽。
4. ETF 2020-02-25 `change` 行内不一致、周线 `end_date` 时点异常、`fut_rcpt_mat` 字段名差异和 `fut_settle` 历史空值均应在研究/采集代码中按字段使用，不应通过修饰报告或补造数据消除。
5. 本轮没有验证 500 次/分钟吞吐，也没有进行市场收盘后新数据发布延迟测试。稳定性成功率只针对所列 5 个历史查询与 24 轮。
6. 原始请求与响应、账号凭据及完整测试 JSON/JSONL 保留在原测试机私有目录，没有放进 Git。Git 中保存的是本报告和逐接口结果矩阵；账号 token 未写入本文。

## 8. 证据位置与资料来源

完整原始证据保留在测试机 WSL 路径：`/home/wjc/src/github/etf/etf_data_fetcher/data/tushare_official_5000_20261101/`。核心索引包括 `plan.md`、`scope.json`、`official_summary.json`、`functional_review.json`、`all_documented_fields_results.json`、`all_documented_fields_recheck.json`、`repeat_rounds_summary.json`、`identity_repeat_results.json`、`long_history_results.json`、`pagination_wide_results.json`、`larger_scope_boundary_results.json`、`capped_scope_pagination_results.json`、`sdk_results.json`、`sdk_semantic_checks.json`、`speed_summary.json`、`network_connection_review.json`、`stability_review.json`、`requests.jsonl` 和 `responses/` 原始回包目录。该路径被 Git 忽略；本报告不包含或代替原始回包。

接口逐项门槛和字段说明链接在下表。权限频次以官方[积分与频次权限对应表](https://tushare.pro/document/2?doc_id=290)为准；与历史行情日线边界相关的接口说明见 [Tushare `stk_weekly_monthly` 文档](https://tushare.pro/document/2?doc_id=336)。2021-02-08 停牌判断使用易方达公告 PDF（测试证据副本保存在上述本机目录）：[公告原文](https://pdf.dfcfw.com/pdf/H2_AN202102081459963456_1.pdf)。QMT8002/Tencent 仅用于报告中注明的个别样本交叉核对，不作为全部接口的真值来源。

## 9. 逐接口实测索引

“样本/过滤/字段”列中的三个 `OK` 分别表示基础样本、所记录的精确过滤、指定字段投影拿到可解释结果。字段投影列按官方文档输出列审阅，遇到全空列或字段别名时要同时读第 1、3、4 节。重复列指 160 个固定范围之一的三轮完整记录集合比较；速度列是三次不同轮次样本，不代表该 API 的专属 SLA。未纳入的 88 项不在本表，见第 1 节。

|接口|功能|官网门槛/属性|样本/过滤/字段读取|完整文档字段投影|原3轮默认范围|速度样本|
|---|---|---|---|---|---|---|
|`stock_basic`|[股票列表](https://tushare.pro/document/2?doc_id=25)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`trade_cal`|[交易日历](https://tushare.pro/document/2?doc_id=26)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`stock_st`|[ST股票列表](https://tushare.pro/document/2?doc_id=397)|3000积分候选|OK/OK/OK|OK|3/3|3次|
|`stock_hsgt`|[沪深港通股票列表](https://tushare.pro/document/2?doc_id=398)|3000积分候选|OK/OK/OK|OK|3/3|3次|
|`namechange`|[股票曾用名](https://tushare.pro/document/2?doc_id=100)|门槛未明示（补测）|OK/OK/OK|OK|3/3|3次|
|`stock_company`|[上市公司基本信息](https://tushare.pro/document/2?doc_id=112)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_managers`|[上市公司管理层](https://tushare.pro/document/2?doc_id=193)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_rewards`|[管理层薪酬和持股](https://tushare.pro/document/2?doc_id=194)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`bse_mapping`|[北交所新旧代码对照](https://tushare.pro/document/2?doc_id=375)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`new_share`|[IPO新股上市](https://tushare.pro/document/2?doc_id=123)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`bak_basic`|[股票历史列表](https://tushare.pro/document/2?doc_id=262)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`daily`|[历史日线](https://tushare.pro/document/2?doc_id=27)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`weekly`|[周线行情](https://tushare.pro/document/2?doc_id=144)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`monthly`|[月线行情](https://tushare.pro/document/2?doc_id=145)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_weekly_monthly`|[周/月线行情(每日更新)](https://tushare.pro/document/2?doc_id=336)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_week_month_adj`|[周/月线复权行情(每日更新)](https://tushare.pro/document/2?doc_id=365)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`adj_factor`|[复权因子](https://tushare.pro/document/2?doc_id=28)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`daily_basic`|[每日指标](https://tushare.pro/document/2?doc_id=32)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_limit`|[每日涨跌停价格](https://tushare.pro/document/2?doc_id=183)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`suspend_d`|[每日停复牌信息](https://tushare.pro/document/2?doc_id=214)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`hsgt_top10`|[沪深股通十大成交股](https://tushare.pro/document/2?doc_id=48)|门槛未明示（补测）|OK/OK/OK|OK|3/3|3次|
|`bak_daily`|[备用行情](https://tushare.pro/document/2?doc_id=255)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`income`|[利润表](https://tushare.pro/document/2?doc_id=33)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`balancesheet`|[资产负债表](https://tushare.pro/document/2?doc_id=36)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`cashflow`|[现金流量表](https://tushare.pro/document/2?doc_id=44)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`forecast`|[业绩预告](https://tushare.pro/document/2?doc_id=45)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`express`|[业绩快报](https://tushare.pro/document/2?doc_id=46)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`dividend`|[分红送股数据](https://tushare.pro/document/2?doc_id=103)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fina_indicator`|[财务指标数据](https://tushare.pro/document/2?doc_id=79)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fina_audit`|[财务审计意见](https://tushare.pro/document/2?doc_id=80)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fina_mainbz`|[主营业务构成](https://tushare.pro/document/2?doc_id=81)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`disclosure_date`|[财报披露日期表](https://tushare.pro/document/2?doc_id=162)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`top10_holders`|[前十大股东](https://tushare.pro/document/2?doc_id=61)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`top10_floatholders`|[前十大流通股东](https://tushare.pro/document/2?doc_id=62)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`pledge_stat`|[股权质押统计数据](https://tushare.pro/document/2?doc_id=110)|1000积分候选|OK/OK/OK|OK|3/3|3次|
|`pledge_detail`|[股权质押明细数据](https://tushare.pro/document/2?doc_id=111)|1000积分候选|OK/OK/OK|OK|3/3|3次|
|`repurchase`|[股票回购](https://tushare.pro/document/2?doc_id=124)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`share_float`|[限售股解禁](https://tushare.pro/document/2?doc_id=160)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`block_trade`|[大宗交易](https://tushare.pro/document/2?doc_id=161)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_account`|[股票开户数据（停）](https://tushare.pro/document/2?doc_id=164)|600积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_account_old`|[股票开户数据（旧）](https://tushare.pro/document/2?doc_id=165)|600积分候选|API_ERROR/NOT_RUN/NOT_RUN|未测|不在此轮范围|0次|
|`stk_holdernumber`|[股东人数](https://tushare.pro/document/2?doc_id=166)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_holdertrade`|[股东增减持](https://tushare.pro/document/2?doc_id=175)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_seasoned`|[股票增发](https://tushare.pro/document/2?doc_id=494)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`report_rc`|[券商盈利预测数据](https://tushare.pro/document/2?doc_id=292)|有限试用|OK/OK/OK|试用补测：11行/投影匹配|不在此轮范围|0次|
|`cyq_perf`|[每日筹码及胜率](https://tushare.pro/document/2?doc_id=293)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`cyq_chips`|[每日筹码分布](https://tushare.pro/document/2?doc_id=294)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_factor`|[股票技术面因子](https://tushare.pro/document/2?doc_id=296)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_factor_pro`|[股票技术面因子(专业版）](https://tushare.pro/document/2?doc_id=328)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_ah_comparison`|[AH股比价](https://tushare.pro/document/2?doc_id=399)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`stk_surv`|[机构调研数据](https://tushare.pro/document/2?doc_id=275)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`margin`|[融资融券交易汇总](https://tushare.pro/document/2?doc_id=58)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`margin_detail`|[融资融券交易明细](https://tushare.pro/document/2?doc_id=59)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`margin_secs`|[融资融券标的（盘前）](https://tushare.pro/document/2?doc_id=326)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`slb_sec`|[转融券交易汇总(停）](https://tushare.pro/document/2?doc_id=332)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`slb_len`|[转融资交易汇总](https://tushare.pro/document/2?doc_id=331)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`slb_sec_detail`|[转融券交易明细(停）](https://tushare.pro/document/2?doc_id=333)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`slb_len_mm`|[做市借券交易汇总(停）](https://tushare.pro/document/2?doc_id=334)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`moneyflow`|[个股资金流向](https://tushare.pro/document/2?doc_id=170)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`moneyflow_dc`|[个股资金流向（DC）](https://tushare.pro/document/2?doc_id=349)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`moneyflow_mkt_dc`|[大盘资金流向（DC）](https://tushare.pro/document/2?doc_id=345)|有限试用|OK/OK/OK|未测|不在此轮范围|0次|
|`top_list`|[龙虎榜每日统计单](https://tushare.pro/document/2?doc_id=106)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`top_inst`|[龙虎榜机构交易单](https://tushare.pro/document/2?doc_id=107)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`limit_list_d`|[涨跌停和炸板数据](https://tushare.pro/document/2?doc_id=298)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`hm_list`|[市场游资最全名录](https://tushare.pro/document/2?doc_id=311)|500积分候选|OK/OK/OK|OK|3/3|3次|
|`kpl_list`|[榜单数据（KP）](https://tushare.pro/document/2?doc_id=347)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`kpl_concept_cons`|[题材成分（KP）](https://tushare.pro/document/2?doc_id=351)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`etf_basic`|[ETF基本信息](https://tushare.pro/document/2?doc_id=385)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fund_daily`|[ETF日线行情](https://tushare.pro/document/2?doc_id=127)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fund_adj`|[ETF复权因子](https://tushare.pro/document/2?doc_id=199)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`etf_limit`|[ETF每日涨跌停价格](https://tushare.pro/document/2?doc_id=491)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fund_factor_pro`|[技术面因子(专业版)](https://tushare.pro/document/2?doc_id=359)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`index_basic`|[指数基本信息](https://tushare.pro/document/2?doc_id=94)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`index_daily`|[指数日线行情](https://tushare.pro/document/2?doc_id=95)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`index_weekly`|[指数周线行情](https://tushare.pro/document/2?doc_id=171)|600积分候选|OK/OK/OK|OK|3/3|3次|
|`index_monthly`|[指数月线行情](https://tushare.pro/document/2?doc_id=172)|600积分候选|OK/OK/OK|OK|3/3|3次|
|`index_weight`|[指数成分和权重](https://tushare.pro/document/2?doc_id=96)|门槛未明示（补测）|OK/OK/OK|OK|3/3|3次|
|`index_dailybasic`|[大盘指数每日指标](https://tushare.pro/document/2?doc_id=128)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`index_classify`|[申万行业分类](https://tushare.pro/document/2?doc_id=181)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`index_member_all`|[申万行业成分（分级）](https://tushare.pro/document/2?doc_id=335)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`sw_daily`|[申万日线行情](https://tushare.pro/document/2?doc_id=327)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`ci_index_member`|[中信行业成分](https://tushare.pro/document/2?doc_id=373)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`ci_daily`|[中信行业指数日行情](https://tushare.pro/document/2?doc_id=308)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`idx_factor_pro`|[指数技术面因子(专业版)](https://tushare.pro/document/2?doc_id=358)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`daily_info`|[沪深市场每日交易统计](https://tushare.pro/document/2?doc_id=215)|600积分候选|OK/OK/OK|OK|3/3|3次|
|`sz_daily_info`|[深圳市场每日交易情况](https://tushare.pro/document/2?doc_id=268)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`vix_index`|[美股恐慌指数行情](https://tushare.pro/document/2?doc_id=498)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fund_basic`|[基金列表](https://tushare.pro/document/2?doc_id=19)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fund_company`|[基金管理人](https://tushare.pro/document/2?doc_id=118)|1500积分候选|OK/OK/OK|OK|3/3|3次|
|`fund_manager`|[基金经理](https://tushare.pro/document/2?doc_id=208)|500积分候选|OK/OK/OK|OK|3/3|3次|
|`mkt_idx_bmk`|[基金业绩基准](https://tushare.pro/document/2?doc_id=462)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fund_share`|[基金规模](https://tushare.pro/document/2?doc_id=207)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fund_nav`|[基金净值](https://tushare.pro/document/2?doc_id=119)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fund_div`|[基金分红](https://tushare.pro/document/2?doc_id=120)|400积分候选|OK/OK/OK|OK|3/3|3次|
|`fund_portfolio`|[基金持仓](https://tushare.pro/document/2?doc_id=121)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_basic`|[合约信息](https://tushare.pro/document/2?doc_id=135)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_trade_cal`|[期货交易日历](https://tushare.pro/document/2?doc_id=467)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_daily`|[期货日线行情](https://tushare.pro/document/2?doc_id=138)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_daily_adj`|[期货复权行情](https://tushare.pro/document/2?doc_id=492)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_adjfactor`|[期货复权因子](https://tushare.pro/document/2?doc_id=499)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_weekly_monthly`|[期货周/月线行情(每日更新)](https://tushare.pro/document/2?doc_id=337)|门槛未明示（补测）|OK/OK/OK|OK|3/3|3次|
|`fut_wsr`|[仓单日报](https://tushare.pro/document/2?doc_id=140)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_settle`|[每日结算参数](https://tushare.pro/document/2?doc_id=141)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_holding`|[每日持仓排名](https://tushare.pro/document/2?doc_id=139)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_index_daily`|[南华期货指数日线行情](https://tushare.pro/document/2?doc_id=468)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_inv_weekly`|[期货交易所库存周报](https://tushare.pro/document/2?doc_id=495)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_rcpt_mat`|[标准仓单到期数量](https://tushare.pro/document/2?doc_id=496)|5000积分候选|OK/OK/OK|缺字段：fut_code|3/3|3次|
|`fut_trade_param`|[郑商所期货交易参数](https://tushare.pro/document/2?doc_id=497)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_trade_param_cfx`|[中金期货交易参数](https://tushare.pro/document/2?doc_id=500)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_trade_param_gfe`|[广州期货交易参数](https://tushare.pro/document/2?doc_id=501)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_trade_param_dce`|[大连商品交易所交易参数](https://tushare.pro/document/2?doc_id=502)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fut_mapping`|[期货主力与连续合约](https://tushare.pro/document/2?doc_id=189)|2000积分候选|OK/OK/OK|OK|3/3（另补闭合日）|3次|
|`fut_weekly_detail`|[期货主要品种交易周报](https://tushare.pro/document/2?doc_id=216)|600积分候选|OK/OK/OK|OK|3/3|3次|
|`ft_limit`|[期货合约涨跌停价格](https://tushare.pro/document/2?doc_id=368)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`sge_basic`|[上海黄金基础信息](https://tushare.pro/document/2?doc_id=284)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`sge_daily`|[上海黄金现货日行情](https://tushare.pro/document/2?doc_id=285)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`opt_basic`|[期权合约信息](https://tushare.pro/document/2?doc_id=158)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`opt_daily`|[期权日线行情](https://tushare.pro/document/2?doc_id=159)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`cb_basic`|[可转债基础信息](https://tushare.pro/document/2?doc_id=185)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`cb_issue`|[可转债发行](https://tushare.pro/document/2?doc_id=186)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`cb_call`|[可转债赎回信息](https://tushare.pro/document/2?doc_id=269)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`cb_rate`|[可转债票面利率](https://tushare.pro/document/2?doc_id=305)|5000积分候选|OK/OK/OK|OK|3/3（默认字段少，另补）|3次|
|`cb_daily`|[可转债行情](https://tushare.pro/document/2?doc_id=187)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`top10_cb_holders`|[可转债十大持有人](https://tushare.pro/document/2?doc_id=459)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`cb_share`|[可转债转股结果](https://tushare.pro/document/2?doc_id=247)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`cb_rating`|[可转债债券评级](https://tushare.pro/document/2?doc_id=458)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`repo_daily`|[债券回购日行情](https://tushare.pro/document/2?doc_id=256)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`bc_otcqt`|[柜台流通式债券报价](https://tushare.pro/document/2?doc_id=322)|500积分候选|OK/OK/OK|OK|3/3（默认字段少，另补）|3次|
|`bc_bestotcqt`|[柜台流通式债券最优报价](https://tushare.pro/document/2?doc_id=323)|500积分候选|OK/OK/OK|OK|3/3（默认字段少，另补）|3次|
|`bond_blk`|[大宗交易](https://tushare.pro/document/2?doc_id=271)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`eco_cal`|[全球财经事件](https://tushare.pro/document/2?doc_id=233)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fx_obasic`|[外汇基础信息（海外）](https://tushare.pro/document/2?doc_id=178)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`fx_daily`|[外汇日线行情](https://tushare.pro/document/2?doc_id=179)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`hk_basic`|[港股基础信息](https://tushare.pro/document/2?doc_id=191)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`hk_tradecal`|[港股交易日历](https://tushare.pro/document/2?doc_id=250)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`us_basic`|[美股基础信息](https://tushare.pro/document/2?doc_id=252)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`us_tradecal`|[美股交易日历](https://tushare.pro/document/2?doc_id=253)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`cn_schedule`|[中国经济数据发布日程](https://tushare.pro/document/2?doc_id=461)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`shibor`|[Shibor利率](https://tushare.pro/document/2?doc_id=149)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`shibor_quote`|[Shibor报价数据](https://tushare.pro/document/2?doc_id=150)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`shibor_lpr`|[LPR贷款基础利率](https://tushare.pro/document/2?doc_id=151)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`libor`|[Libor利率](https://tushare.pro/document/2?doc_id=152)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`hibor`|[Hibor利率](https://tushare.pro/document/2?doc_id=153)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`wz_index`|[温州民间借贷利率](https://tushare.pro/document/2?doc_id=173)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`gz_index`|[广州民间借贷利率](https://tushare.pro/document/2?doc_id=174)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`cn_gdp`|[国内生产总值（GDP）](https://tushare.pro/document/2?doc_id=227)|600积分候选|OK/OK/OK|OK|3/3|3次|
|`cn_cpi`|[居民消费价格指数（CPI）](https://tushare.pro/document/2?doc_id=228)|600积分候选|OK/OK/OK|OK|3/3|3次|
|`cn_ppi`|[工业生产者出厂价格指数（PPI）](https://tushare.pro/document/2?doc_id=245)|600积分候选|OK/OK/OK|OK|3/3|3次|
|`cn_m`|[货币供应量（月）](https://tushare.pro/document/2?doc_id=242)|600积分候选|OK/OK/OK|OK|3/3|3次|
|`sf_month`|[社融增量（月度）](https://tushare.pro/document/2?doc_id=310)|2000积分候选|OK/OK/OK|OK|3/3|3次|
|`cn_pmi`|[采购经理指数（PMI）](https://tushare.pro/document/2?doc_id=325)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`us_tycr`|[国债收益率曲线利率](https://tushare.pro/document/2?doc_id=219)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`us_trycr`|[国债实际收益率曲线利率](https://tushare.pro/document/2?doc_id=220)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`us_tbr`|[短期国债利率](https://tushare.pro/document/2?doc_id=221)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`us_tltr`|[国债长期利率](https://tushare.pro/document/2?doc_id=222)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`us_trltr`|[国债长期利率平均值](https://tushare.pro/document/2?doc_id=223)|120积分候选|OK/OK/OK|OK|3/3|3次|
|`fina_indicator_vip`|[财务指标数据](https://tushare.pro/document/2?doc_id=79)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`income_vip`|[利润表](https://tushare.pro/document/2?doc_id=33)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`balancesheet_vip`|[资产负债表](https://tushare.pro/document/2?doc_id=36)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`cashflow_vip`|[现金流量表](https://tushare.pro/document/2?doc_id=44)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`forecast_vip`|[业绩预告](https://tushare.pro/document/2?doc_id=45)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`express_vip`|[业绩快报](https://tushare.pro/document/2?doc_id=46)|5000积分候选|OK/OK/OK|OK|3/3|3次|
|`fina_mainbz_vip`|[主营业务构成](https://tushare.pro/document/2?doc_id=81)|5000积分候选|OK/OK/OK|OK|3/3|3次|
