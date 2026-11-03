# 财务字段表的生成（`src/qmt_bridge/financial_schema.json`）

字段表告诉读取器：QMT 财务文件每条记录里，哪个 8 字节位置是哪个字段、这个位置是怎么核对出来的。平时不用动它。

## 什么时候要重新生成
- `python scripts/financial_layout_check.py <Finance 目录> <QMT config 目录>` 报出以下任何一项：
  - 有值但没有字段的位置；
  - 指纹位置变了（fingerprint moved）；
  - 文件大小不是整条记录的倍数；
  - 记录没有有效日期；
  - QMT 字段列表 ini 变了。
- QMT 升级之后。

读取器遇到布局不符的文件会直接返回 503，不会把错位的数字返回出去，所以出现上面的情况时先查原因，不要绕过检查。

## 文件
| 文件 | 内容 | 怎么来的 |
|---|---|---|
| `build_schema.py` | 生成字段表 | 读下面的输入和 QMT 的 `config/*.ini`（`QMT_CONFIG_DIR`，默认 `D:/国金QMT交易端模拟/config/`） |
| `slot_assign.json` | QMT 自己的 `get_raw_financial_data` 答案与文件位置的对应（10 只股票，2023 年以来） | 在模拟 QMT 里跑 `QMT_FIELD_PROBE.py`（由 `make_field_probe.py` 生成），然后用 `parse_fm.py` 解析 `userdata/log/XtClient_FormulaOutput_<日期>.log`，再跑 `slot_assign.py` |
| `fill_all.json` | 每个位置在全部文件里有多少条非零记录 | `fill_all.py`（读全部 Finance 文件） |
| `ts_slot_match.json` | 官方 Tushare 列与文件位置的对应（早期核对用） | 2026-11-02 的一次性核对 |
| `ts_field_match.json` | 每个字段在三个年代、版本匹配记录上和 Tushare 的一致情况 | `scripts/financial_tushare_recon.py compare` 输出里的 `*_field_agreement`，以及 2026-11-03 的全量核对 |
| `probe_fields.json` | 探针策略要问 QMT 的字段清单 | `make_field_probe.py` |

原始探针日志 `fm_good.json`（1.3MB）没有放进仓库，存档位置是 `D:\src\qmt_gate\data\financial_schema_work\`。

## 步骤
1. 先确认 QMT 的财务下载已经结束（`/api/v1/financial/status` 里的 `possibly_downloading` 为 false）。
2. 位置可能变了的话，按上表重新生成 `slot_assign.json` 和 `fill_all.json`。只是新增数据的话，只重跑 `fill_all.py`。
3. 生成字段表：`python tools/financial_schema/build_schema.py`。默认写到 `src/qmt_bridge/financial_schema.json`，也可以把输出路径作为第一个参数。
4. 依次跑下面三项，全部通过才能部署：
   - `python scripts/financial_layout_check.py`（退出码 0）；
   - `pytest tests/test_financial_dat.py`，其中真实记录测试 `test_real_records_*` 的期望值来自 Tushare，位置错了它会失败；
   - `scripts/financial_tushare_recon.py compare`，检查主要数字没有明显变化。

`build_schema.py` 里的 `NOTES` 记录了“名字和实际含义不同”的字段（例如 `int_inc` 实际是利息净收入），`FINGERPRINT` 记录了布局指纹。两者都是人工核对的结论，重新生成时会原样带上。
