# FtShare 回测数据源

FtShare 与 Tushare、QMT 一同用于正式回测取数与交叉核对。先按标的、交易日、字段口径和覆盖窗口验收，再显式选择该来源。研究快照记录数据源、请求窗口、复权方式和缺失日期。

| 输入 | 入口 | 采用范围 |
|---|---|---|
| A 股、ETF、指数、转债日线 | `daily` | 不复权 OHLC；指数固定交易所或指数公司后缀 |
| 股票及 ETF 累计复权因子 | `factors` | `ex_adj_factor`；按共同交易日归一后比较 |
| 内地交易日历 | `calendar` | 开市日期；证券停牌和可交易性另按证券核实 |

由本机运行环境提供 `FTSHARE_API_KEY`。API Key 和供应商原始批量行情均保存在本机。下面示例中的 `reference-days.json` 是 QMT 或 Tushare 同标的、同窗口的预期成交日期数组。做股票或转债对账时用该标的的实际交易记录构建数组，避免把停牌和退市误计为缺失。

```powershell
python scripts/ftshare_research.py daily --kind etf --symbol 510300.SH --start 20261109 --end 20261113 --expect-dates reference-days.json
python scripts/ftshare_research.py factors --kind etf --symbol 510300.SH --start 20240101 --end 20261113
python scripts/ftshare_research.py calendar --start 20261109 --end 20261113
```

脚本输出 JSON。日期覆盖不同或证券查询返回空时退出码为 2，可查看 `missing_dates` 和 `extra_dates`。省略参考日期时覆盖标记为 `unchecked`。保存结果时先检查退出状态和覆盖，随后以 `symbol + trade_date` 与原回测输入对齐。价格保留十进制字符串，交易日按北京时间解释。

8 只样本 ETF 在 2016 年 12 月均有缺档。沪深 300 的 `000300.SH` 与 `000300.CSI` 在早期窗口覆盖不同。长回测逐标的确认起点和断档。复权价格、指数成交量与成交额、港股前复权、历史可交易名单及财报时点采用各自的验收结论。

详见 [168 项验收记录](../test-evidence/ftshare-20261116/README.md)。
