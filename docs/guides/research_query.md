# 研发/回测查行情：连 8002，不是 8001

| | 8002（研发行情） | 8001（实盘账户交易） |
|---|---|---|
| 用途 | 研发、回测、选股查通用行情数据 | Policy、ETF 实盘：账户、持仓、成交、下单撤单 |
| 接口 | 只有行情：`market_data`、`market_data/batch`、`tick`、`instrument`、`trading_calendar`、`trading_dates`、`dividends`、`sectors`、`sector_stocks`、`data/download` | 全部，另含账户/委托/策略账户/下单；行情接口也保留（Policy 要用分钟线） |
| 令牌 | 不需要 | 策略接口需要策略令牌 |
| 能否下单 | 不能（没有这些接口，写开关永远关） | 受写开关和账本控制 |
| 会被交易测试打断吗 | 不会 | 会（重启、开关写） |

- Python 里：`QMTClientConfig(host="127.0.0.1", port=8002)`；WSL 同样 `127.0.0.1:8002`。
- 同一份代码，不同启动参数：`QMT_ROLE=market`（配置在 `runtime/service/market.env`，不进 git），由计划任务 `QmtMarketSupervisor` 守护，挂了约 45 秒内拉起。手动：`.\run_market.ps1 start|stop|health`。
- 控制密钥只用来让 QMT 下载历史窗口（`download=true` 或首次查分钟线时自动准备），**不能下单**。
- 自检：`python scripts/query_smoke.py 127.0.0.1:8002`（26 项，只读）。
- 用法提示：分钟线任何标的首次查询可能慢几秒（在准备数据）；回测取历史请传 `fill_data=false`；大批量分钟线请错开交易时段并一次一只，因为背后是同一个 QMT 核心，下载会占用它的主线程。
