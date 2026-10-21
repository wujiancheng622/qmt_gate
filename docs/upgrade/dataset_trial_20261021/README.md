# 8002 重建 R5 Dataset 的隔离试验（2026-10-21）

目的：验证 8002 研究行情服务（0.3.71 核心）能不能重现已发布的 R5 Dataset `ed07c467…`。全部在隔离目录（`data/dataset_replica_20261021/`，本地）里做，没有改动已发布 Dataset、衍生快照、provenance 或仓库数据目录。

## 结果

| 阶段 | 结果 |
|---|---|
| 通过 8002 重抓 QMT 日线（R5 采集函数，原快照参数） | 36 只、76,836 根，对原快照与 Dataset 本体逐位一致 |
| `r5_dataset_workflow update` BASELINE / CHECK | 通过，阻塞项 0 |
| REVIEW | 8 项 QMT↔Tushare 交叉校验待审（2020-02-25 的 159915/159928/159995）；对照组（原始快照 QMT 数据）同样 8 项、事实哈希逐项相同 |
| 审核决定 | 8 项均 `PRIMARY_CORRECT`：东方财富原始日K（价格、成交量、成交额）与腾讯原始日K（价格、成交量）两个独立来源都支持 QMT，Tushare 在这三只 ETF 当天读数偏低（成交量/额低约 2.4%–4.2%，收盘价差 0.001–0.002）。证据与决定见 `evidence/`、`review_decision.json` |
| 构建 | `PASS stage=DONE`，交叉校验状态 `CLEAN`，`pending_review_count=0`，64,920 行 `COMPLETE` |

## 新旧 Dataset 对比（新 `0245b81a…` vs 已发布 `ed07c467…`）

- `calendar`、`corporate_actions`、`instruments`、`market_states`、`trade_rules`：逐值完全相同。
- `raw_bars`、`factor_bars`：全部行情列完全相同，只有 `source_ref` 列不同（它记录来源快照名，本来就不同）。
- Dataset ID 不同是预期的：ID 包含来源快照标识和验收材料指纹，数据相同也不会得到相同 ID。**内容层面一致。**

## 注意

- 审核决定由 AI 依据外部原始行情材料给出；`evidence/` 里是两个公开行情源的原始响应。建议交给另一个模型做独立复核再用于正式准入。
- 2020-02-25 这 8 项是 10-12 实现交叉校验时记录下来、一直没有闭合的真实案件（`ETF 仓库 docs/research/qmt_tushare_crosscheck_20261012/IMPLEMENTATION_AND_VERIFICATION.md` 第 9 节）；发布版 Dataset 构建于该校验加入之前。
- 腾讯接口没有成交额，三项成交额只有东方财富一个独立来源。
