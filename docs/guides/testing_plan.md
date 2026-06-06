# QMT Bridge 测试方案与质量标准

## 1. 范围与目标
- 覆盖 VM 侧 QMT Bridge 的所有核心接口（账户、交易、行情、扩展数据），确保在本地调用链路稳定、性能达标。
- 建立一次性数据回灌与导出工具的完整性与准确性校验标准。
- 增强 WebSocket 事件流验证与持续健康监控。

## 2. 测试类型
- 单元测试（Service/路由/SDK）
- 集成测试（端到端：本地 → VM → QMT → 返回）
- 性能测试（延迟与并发）
- 稳定性测试（断线重连、长跑）

## 3. 单元测试范围
- Service 层（`qmt_handler.py`）：
  - 数据映射正确性：`get_market_data` 字段归一化与空场景。
  - 异常分支：`get_trading_calendar` 功能未实现时的降级返回。
  - 交易接口：入参校验与返回结构。
- 路由层（`api.py`）：
  - 参数校验：必填/选填、类型、不合法参数返回 400/422。
  - 错误码映射：501/500 等。
- SDK 层（`qmt_bridge.sdk`）：
  - 基本调用与错误容错。

## 4. 集成测试方案
- 基准脚本：`verify_suite.py`
  - 账户：`/assets`、`/positions`
  - 行情：`/tick`、`/market_data`（1m/1d）
  - 交易：`/orders` → 下单（深度价外）→ `/orders/cancel`；`/trades`
  - 其他：`/sectors`、`/sector_stocks`、`/instrument`、`/financial`、`/dividends`
  - 交易日历：若返回 500/未实现标记，记录为 SKIP 并采集说明
  - 全市场订阅：规范入参后返回 PASS；入参错误返回 422 并记录
- 兼容性矩阵：
  - `market_data`：`period ∈ {1m,5m,1d}`；`dividend_type ∈ {front,back,none}`；`count/start_time/end_time` 组合
  - 错误参数：空/越界/不支持市场代码

## 5. 性能测试标准
- 延迟基线：
  - 普通查询：P50 ≤ 50ms、P90 ≤ 100ms
  - K线历史：P50 ≤ 300ms、P90 ≤ 600ms
  - WebSocket 事件：到达 P50 ≤ 200ms
- 并发与稳定性：
  - 并发 50：错误率 ≤ 0.1%，超时率 ≤ 0.5%
  - 长跑 7 天：无崩溃、资源使用稳定（CPU、内存、句柄）

## 6. 数据回灌与导出校验
- 完整性：
  - 时间覆盖与条数校验；缺口重试
  - 批次日志与完成度标记
- 准确性：
  - 字段类型与范围检查；跨周期一致性抽查
  - 重复与乱序处理
- 失败重试与告警：
  - 网络/权限/未实现明确记录；关键失败触发告警

## 7. WebSocket 事件测试
- 事件类型：
  - `ORDER_UPDATE`、`TRADE_REPORT`
- 验证方法：
  - 本地起订阅 → 在收盘期间触发深度价外订单（不成交）→ 验证 `ORDER_UPDATE` 到达
  - 模拟成交/或在开盘后进行真实成交验证 → 验证 `TRADE_REPORT`

## 8. 测试交付
- 测试用例与脚本（扩展 `verify_suite.py` 与 `tests/`）
- 测试报告（功能覆盖、性能曲线、错误统计、稳定性结论）
- 改进建议与缺陷跟踪清单

