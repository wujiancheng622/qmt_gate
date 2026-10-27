# 实盘 QMT 的写入网关（8003）：搭建与 2026-10-27 测试记录

范围：实盘客户端（QMT 2.1.33、Python 3.12），只做小额受限测试。账号、token、控制密钥都只在本地文件里，不进仓库。

## 搭建（全部本地文件，gitignored）
- **核心**：同一份基线 `core/QMT_CORE_BASE_071_settle15.py`，用实盘账号和**新生成的控制密钥**构建，管道名 `qmt_gate_real_rw`（`scripts/build_qmt_core.py --controller-key-file`）。粘贴进实盘 QMT 的策略（运行模式"实盘"）。QMT 进程里已有旧核心时不能热替换（报 `Core update requires a clean QMT session`）：删旧策略、完整重启 QMT，再只运行新策略。
- **账本**：独立文件 `data/real_rw/shared_account.sqlite3`，只有一个策略 `policy`（STOCK），现金上限 30,000 元；只登记要测的股票。纳指 ETF 513300 登记为 `UNASSIGNED`，网关永远不会卖它。创建后要做 `reconcile_positions`、`broker_observation(reconciled=True)`、`set_trading(True)`，否则下单被拒 `account not ready for new orders`。
- **网关**：`QMT_BACKEND=core`、`SHARED_ACCOUNT_MODE=enforced`、端口 8003、`QMT_CLIENT_LOG_DIR` 指向实盘 QMT 的 `userdata\log`（junction）。启动脚本分"写入关"和"写入开"两档（本地，不入库）。
- 手续费：账本按固定规则（`services/fees.py`）入账，与 QMT 回报的估算不同；真实费用以交割单为准。

## 2026-10-27 测试结果
| 项 | 结果 |
|---|---|
| 读：资产、持仓、委托、成交、行情新鲜度 | ✅ 1–2 秒内；账户状态 0 |
| 保护：未登记标的下单被拒；513300 同时因停牌也被拒 | ✅ |
| 限价买卖（卖 601398×300、002563×500；买 4 只） | ✅ 全部成交；账本手续费 = 规则；一笔因价格移动未成交，60 秒后撤单零成交 |
| 实盘撤单 + 有在途单时只重启网关 | ✅ 重启后意图仍 ACTIVE、备注在；撤单 3.1 秒内完成；预留 0；未自锁 |
| 价格 0 对手价买入：沪主板（14）、深主板（44）、创业板、科创板（14） | ✅ 全部按卖一价成交 |
| 断线保护的日志检查 | ✅ 对实盘日志目录判断为"已登录"；柜台断线时的拒单路径无法在实盘人为触发，沿用模拟盘与单测证据 |
| 实盘 QMT 完整重启时有在途单 | ✅ 重启后柜台委托、备注、意图 ACTIVE 都在；撤单 3.2 秒内完成；预留 0；未自锁；持仓与账本一致 |
| 未测 | 实盘 T+1 卖出（含价格 0 卖出、科创板卖出）→ 10-28；实盘部分成交（造不出）；实盘收盘窗口 E11（风险较大，暂不做）；手续费与交割单核对 |
