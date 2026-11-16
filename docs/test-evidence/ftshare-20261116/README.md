# FtShare 免费版三源验收记录（2026-11-16）

- [168 项三源对照表](FtShare_Tushare_QMT_168项核验.html) 和 [机器可读矩阵](三源168项核验矩阵.json) 记录接口对应、权限、请求及字段结论。
- [逐接口内容检查](FtShare逐接口最终验收记录.json) 记录 167 项返回内容的检查及 1 项权限拒绝。其后补做的基准请求和差值以三源矩阵为准。
- [三路日线对照](price_comparison.json)、[当轮外部对照](paired_checks.json)、[复权和财务](other_comparisons.json)、[宏观及两融](extra_comparisons.json)、[专项比较](final_external_checks.json) 保存各阶段的样本数、容差和差异。
- [QMT 8002 OpenAPI](qmt_8002_openapi.json) 保存本机对照入口的接口范围。

168 个免费项全部逐一核对。167 项取得内容，1 项返回 403。99 项至少有一条对照源的可比样本，其中 19 项同时有 Tushare 和 QMT 样本。源间一致性适用于对齐的标的、时间和字段。API Key、供应商批量原始行情与本机账号配置保留在本地，完整研究工作目录为 `D:/src/new_policy_test/ftshare_quality_20261116`。

新增取数入口以免费 Key 对 A 股、ETF、指数、转债各取到 5 根日线，ETF 两页累计因子共 693 条，内地日历 5 日。用已知 2016-12 ETF 缺口确认覆盖校验退出码为 2。
