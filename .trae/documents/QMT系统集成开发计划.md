# QMT系统集成开发计划（含现有实现审计）

## 一、概述
- 目标：在本地主机以统一、稳定的方式访问虚拟机中的国金 QMT 能力，完成行情采集、交易操作与扩展数据的全流程联通与规范化。
- 依据：已存在的方案文件 `docs/guides/qmt_integration_plan.md` 与当前代码实现。
- 原则：审计现有实现，避免重复开发；仅补齐缺口，优化规范与可靠性。

## 二、现有实现审计（不要重复开发）
### 2.1 服务与运行环境
- FastAPI 应用与路由加载：`src/qmt_bridge/main.py:18-21`
- 路由文件：`src/qmt_bridge/app/routers/api.py:1-172`
- QMT 封装（Service 层）：`src/qmt_bridge/app/services/qmt_handler.py:1-410`
- 配置加载：`src/qmt_bridge/app/core/config.py:4-12`

### 2.2 已实现的 HTTP API（VM 与本地一致）
- 交易（Trading）：
  - `POST /api/v1/orders` 下单：`api.py:8-18` → `qmt_handler.submit_order`（`qmt_handler.py:80-95`）
  - `POST /api/v1/orders/cancel` 撤单：`api.py:68-74` → `qmt_handler.cancel_order`（`qmt_handler.py:248-252`）
  - `GET /api/v1/orders` 委托查询：`api.py:76-82` → `qmt_handler.query_orders`（`qmt_handler.py:253-272`）
  - `GET /api/v1/trades` 成交查询：`api.py:84-90` → `qmt_handler.query_trades`（`qmt_handler.py:274-291`）
- 账户（Account）：
  - `GET /api/v1/assets` 资产：`api.py:19-31` → `qmt_handler.get_assets`（`qmt_handler.py:96-107`）
  - `GET /api/v1/positions` 持仓：`api.py:32-39` → `qmt_handler.get_positions`（`qmt_handler.py:109-143`）
- 行情与基础数据（Market Data）：
  - `GET /api/v1/market_data` 历史K线：`api.py:43-47` → `qmt_handler.get_market_data`（`qmt_handler.py:145-203`）
  - `GET /api/v1/tick` 实时Tick：`api.py:48-51` → `qmt_handler.get_tick_data`（`qmt_handler.py:205-230`）
  - `GET /api/v1/sectors` 板块：`api.py:53-57` → `qmt_handler.get_sector_list`（`qmt_handler.py:232-236`）
  - `GET /api/v1/sector_stocks` 成分股：`api.py:58-61` → `qmt_handler.get_stock_list_in_sector`（`qmt_handler.py:237-240`）
  - `GET /api/v1/instrument` 标的详情：`api.py:63-66` → `qmt_handler.get_instrument_detail`（`qmt_handler.py:242-247`）
- 扩展数据（Extended）：
  - `GET /api/v1/credit_detail` 信用详情：`api.py:95-102` → `qmt_handler.get_credit_detail`（`qmt_handler.py:293-310`）
  - `GET /api/v1/purchase_limit` 新股额度：`api.py:104-111` → `qmt_handler.get_new_purchase_limit`（`qmt_handler.py:311-319`）
  - `GET /api/v1/ipo_data` IPO：`api.py:113-120` → `qmt_handler.get_ipo_data`（`qmt_handler.py:321-334`）
  - `GET /api/v1/financial` 财务数据：`api.py:122-129` → `qmt_handler.get_financial_data`（`qmt_handler.py:335-348`）
  - `GET /api/v1/dividends` 分红因子：`api.py:140-147` → `qmt_handler.get_divid_factors`（`qmt_handler.py:357-364`）
  - `GET /api/v1/calendar` 交易日历：`api.py:131-138` → `qmt_handler.get_trading_calendar`（`qmt_handler.py:350-355`）[当前QMT客户端不支持该功能]
  - `POST /api/v1/subscribe/whole_quote` 全市场订阅：`api.py:149-156` → `qmt_handler.subscribe_whole_quote`（`qmt_handler.py:366-370`）[底层可用，HTTP入参需统一]
- WebSocket 实时推送：`ws://<VM_IP>:8001/api/v1/ws/events`（`api.py:159-171`）

### 2.3 已有测试与文档
- 集成验证脚本：`verify_suite.py:1-382`（覆盖资产、持仓、Tick、K线、订单、扩展数据等）
- 文档：`FULL_API_DOC.md:1-118`、`docs/api/reference.md:1-116`、方案：`docs/guides/qmt_integration_plan.md`

## 三、缺口与待实现项（仅新增或优化，不重复）
### 3.1 数据采集与导出
- 一次性全量回灌（使用 `xtdata.download_history_data` 已有调用能力）：新增导出/镜像接口或离线脚本，将历史数据统一导出到本地（JSON/Parquet），附带批次日志与完成度标记。
- 完整性与准确性验证：在导出流程附加校验模块（时间覆盖、条数校验、字段域校验、重复/乱序检查）。

### 3.2 接口规范与错误处理
- 统一错误返回结构与错误码映射（维持现有路径不变，增强响应结构）。
- 交易日历：服务端降级为 `501 Not Implemented`，返回结构化说明；更新文档与客户端指引。
- 全市场订阅：统一入参为“纯数组”或“对象包裹”之一，并更新文档与客户端示例，避免 422。
- 列表接口分页与筛选规范（必要时为 `/orders`、`/trades` 等新增分页参数）。

### 3.3 测试完善
- WebSocket 集成测试：下单触发 `ORDER_UPDATE`、模拟成交触发 `TRADE_REPORT` 的事件流验证（收盘期间仅验证事件机制，不依赖实际成交）。
- 数据采集导出测试：针对批量导出工具的完整性与性能测试。

### 3.4 可观测性与运维
- 统一 `trace_id` 与日志结构；增加接口耗时、错误率监控指标；断线重连与健康检查端点。

## 四、数据采集方案（详细）
- 数据源与类型：K线（1m/5m/1d）、Tick、板块/成分、标的详情、财务、分红。
- 全量获取机制：按标的集合与时间范围分批调用 `xtdata.download_history_data`（`qmt_handler.py:153-163`）后，通过新导出接口将 QMT 数据目录的历史数据序列化到本地统一目录；维护批次日志与完成度标记。
- 完整性与准确性验证：
  - 时间覆盖 + 条数校验；字段类型与范围；跨周期一致性抽查；重复与乱序处理。
  - 失败重试与告警机制。

## 五、接口开发规范（详细）
- 统一标准：路径 `/api/v1`，REST + JSON，字段小写下划线，时间戳或 `YYYYMMDDHHMMSS`。
- 完整封装：
  - 数据请求：延续现有接口，新增导出/镜像接口（例如 `/export/market_data`）。
  - 数据处理：Service 层继续做归一化映射；新增聚合/衍生指标接口按需规划。
  - 错误处理：
    - 未实现能力返回 `501`；参数错误 `400/422`；业务冲突 `409`；服务器错误 `500`；
    - 所有错误统一结构 `{error:{code,message},trace_id}` 并记录日志。
- 文档编写：在 `docs/api/reference.md` 扩充每个接口的调用方式、参数与返回字段、错误码对照；保留 `FULL_API_DOC.md` 为汇总。

## 六、分阶段开发计划
- 需求分析（1 周）：接口矩阵与数据字典确认；交付《需求说明》《接口列表》。
- 设计（1 周）：错误码与响应结构；数据导出与目录规划；交付《接口设计》《架构设计》《采集方案设计》。
- 开发（2–3 周）：
  - 实现数据导出工具/接口；
  - 接口错误处理与订阅参数规范统一；
  - SDK 示例与文档更新。
- 测试（1–2 周）：
  - 单元测试（Service/路由/SDK）；集成测试（`verify_suite.py` 扩展）；性能测试（延迟/并发）。
- 上线（1 周）：
  - VM 与本地统一部署；监控与告警；交付《上线清单》《回滚方案》《验收报告》。

## 七、质量保证
- 单元测试覆盖率：行覆盖 ≥ 80%，关键路径 ≥ 95%。
- 集成测试：参数矩阵与边界、事件流（WS）、导出校验。
- 性能标准：
  - 普通查询 P50 ≤ 50ms；K线历史 P50 ≤ 300ms；
  - 并发 50 下错误率 ≤ 0.1%；WS 事件到达 P50 ≤ 200ms。

## 八、可维护性与扩展架构
- 代码规范：类型标注、格式化、静态检查；集中配置；统一日志与 trace。
- 文档与注释：架构、数据字典、接口规范、Runbook；关键代码简洁注释与示例。
- 可扩展设计：模块化（行情/交易/扩展）；版本演进（/api/v2）；插件式采集器。

## 九、最终交付物
- 开发计划文档（本计划）。
- 接口规范文档（更新 `docs/api/reference.md` 与 `FULL_API_DOC.md`）。
- 测试方案与报告（扩展 `verify_suite.py` 并出报告）。
- 实现代码：
  - 新增导出/镜像接口或脚本；
  - 错误处理与订阅参数规范调整；
  - 客户端 SDK 示例。
- 部署与运维：启动脚本、配置、Runbook、监控指标与告警。

## 十、备注
- 交易日历：当前 QMT 客户端未实现该能力，需服务端返回 501 并在文档注明不可用场景。
- 全市场订阅：底层 QMT 正常；接口层需统一 JSON 约定（数组或对象），确保本地与 VM 一致调用。
- 后续扩展均以 VM 上 `xtquant` 直测为先，再封装到 Bridge，并由本地集成测试保证一致性。