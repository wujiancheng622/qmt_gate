# QMT Bridge 接口扩展与本地主机开发规划

> 面向：后续在本地主机上进行量化开发与策略接入  
> 范围：国金 QMT 客户端（Windows 虚拟机）相关的所有可用 API，通过当前 HTTP Bridge 暴露给 Linux 主机

---

## 1. 背景与总体目标

- 当前架构：
  - QMT 客户端与 `xtquant` SDK 仅能运行在 Windows 虚拟机中。
  - HTTP Bridge 服务运行在虚拟机中，通过 FastAPI 暴露统一的 `HTTP/WebSocket` 接口。
  - 本地主机（Linux）作为调用方，负责策略、服务及测试开发。
- 现状：
  - 已在 VM 上部署 `QMT-bridge` 项目，主服务为 FastAPI 应用 `src/qmt_bridge/main.py:1-24`。
  - 本地通过 `verify_suite.py:1-382` 对 VM 上的接口进行了全流程验证（本地 → HTTP → QMT → 返回）。
- 总体目标：
  1. 确保本地到虚拟机的所有核心接口“链路通畅且行为一致”。
  2. 最大化挖掘国金 QMT（`xtquant`）中可用的行情与交易能力，并封装到当前 Bridge 项目。
  3. 为后续本地策略开发提供一套稳定、一致、文档完善的 HTTP/WS API 层。

---

## 2. 环境与连接方式

### 2.1 虚拟机环境（Windows / QMT 端）

- 系统：Windows（通过 `ssh zhang@192.168.122.132` 连接）。
- QMT 安装目录（数据）：  
  - `C:\国金证券QMT交易端\userdata_mini`  
  - 在 Bridge 中由配置 `MINI_QMT_PATH` 控制（`src/qmt_bridge/app/core/config.py:4-12`）。
- Python 运行环境：
  - `C:\Users\zhang\miniconda3\python.exe`
- Bridge 项目目录：
  - `C:\Users\zhang\Desktop\QMT-bridge\src\qmt_bridge`
  - 入口文件：`main.py`（`src/qmt_bridge/main.py:1-24`）
- 服务启动（典型命令）：
  - `ssh zhang@192.168.122.132 "set PYTHONPATH=C:\Users\zhang\Desktop\QMT-bridge\src && cd C:\Users\zhang\Desktop\QMT-bridge\src\qmt_bridge && C:\Users\zhang\miniconda3\python.exe main.py"`

### 2.2 本地主机环境（Linux / 调用端）

- 仓库根目录：
  - `/home/sensen/dev/projects/QMT-bridge`
- 重要文件：
  - HTTP 客户端 SDK：`src/qmt_bridge/sdk.py`
  - SDK 对外导出：`src/qmt_bridge/__init__.py`
  - 集成验证脚本：`tests/integration/verify_suite.py`
  - 接口文档：
    - API 参考：`docs/api/reference.md`
- 对外访问虚拟机服务：
  - Base URL：`http://192.168.122.132:8001`
  - API 前缀：`/api/v1`
  - WebSocket：
    - `ws://192.168.122.132:8001/api/v1/ws/events`

---

## 3. 现有 Bridge 服务结构概览

### 3.1 FastAPI 应用与路由

- 入口应用：`src/qmt_bridge/main.py:1-24`
  - 创建 FastAPI 应用，并在 `lifespan` 钩子中启动和停止 `qmt_service`。
  - 挂载路由：`app.include_router(api.router, prefix="/api/v1")`。
- 业务路由定义：`src/qmt_bridge/app/routers/api.py:1-172`
  - 订单：`/orders`、`/orders/cancel`、`/orders`（查询）、`/trades`
  - 账户：`/assets`、`/positions`
  - 行情：`/market_data`、`/tick`
  - 板块与标的信息：`/sectors`、`/sector_stocks`、`/instrument`
  - 扩展数据：`/credit_detail`、`/purchase_limit`、`/ipo_data`、`/financial`、`/calendar`、`/dividends`
  - 行情订阅：`/subscribe/whole_quote`
  - WebSocket：`/ws/events`

### 3.2 QMT Service 与 xtquant 封装

- Service 实现：`src/qmt_bridge/app/services/qmt_handler.py:1-410`
  - 初始化与连接：
    - 使用 `XtQuantTrader` / `StockAccount` 连接到 QMT 客户端（`QMTService.__init__` 和 `start`）。
  - 交易接口（`xttrader`）：
    - `submit_order` → 下单
    - `cancel_order` → 撤单
    - `query_orders` → 委托查询
    - `query_trades` → 成交查询
    - `get_assets` → 资产查询
    - `get_positions` → 持仓查询
    - 信用相关：`get_credit_detail`、`get_new_purchase_limit`、`get_ipo_data`
  - 行情与基础数据（`xtdata`）：
    - `get_market_data` → 历史 K 线
    - `get_tick_data` → 实时 Tick（含盘口）
    - `get_sector_list`、`get_stock_list_in_sector`、`get_instrument_detail`
    - `get_financial_data`、`get_divid_factors`、`get_trading_calendar`
    - `subscribe_whole_quote`
  - 回调推送（通过 WebSocket 发送）：
    - `on_stock_order` → `ORDER_UPDATE`
    - `on_stock_trade` → `TRADE_REPORT`
    - `on_disconnected` → 错误事件

---

## 4. 已有 API 分组与状态

### 4.1 订单与交易相关（Trading）

- 已封装 HTTP 接口（`api.py:8-18,68-90`）：
  - `POST /api/v1/orders` → 下单（限价、市价类型由内部逻辑决定）
  - `POST /api/v1/orders/cancel` → 撤单
  - `GET /api/v1/orders` → 委托查询（可筛选可撤单）
  - `GET /api/v1/trades` → 成交查询
- 状态：
  - 已在 `verify_suite.py:159-197,227-239` 中通过真实账户进行全流程验证（深度价外测试单 + 撤单）。
  - WebSocket 回报通道 `/ws/events` 已实现，但尚缺自动化测试用例。

### 4.2 账户信息（Account）

- HTTP 接口（`api.py:19-40,95-121`）：
  - `GET /assets` → 资金、总资产、冻结资金等
  - `GET /positions` → 持仓列表
  - `GET /credit_detail` → 融资融券账户详情
  - `GET /purchase_limit` → 新股申购额度
  - `GET /ipo_data` → IPO 新股列表
- 状态：
  - 已通过 `verify_suite.py:39-81,286-314` 中的用例验证。

### 4.3 行情与基础数据（Market Data）

- HTTP 接口（`api.py:43-66`）：
  - `GET /market_data` → 历史 K 线（1m、5m、1d 等）
  - `GET /tick` → 实时 Tick（含盘口深度）
  - `GET /sectors` → 板块列表
  - `GET /sector_stocks` → 板块成分股
  - `GET /instrument` → 标的合约详细信息
- 状态：
  - 已通过 `verify_suite.py:83-113,115-157,198-279` 验证。
  - 当前 K 线部分已支持：周期、数量、起止时间、复权方式等参数。

### 4.4 扩展数据（Extended Data）

- HTTP 接口（`api.py:122-147,149-156`）：
  - `GET /financial` → 财务数据
  - `GET /calendar` → 交易日历
  - `GET /dividends` → 分红因子
  - `POST /subscribe/whole_quote` → 全市场 Tick 订阅
- 状态：
  - 财务、分红：已通过 `verify_suite.py:316-344` 验证。
  - 交易日历 `/calendar`：
    - 当前 QMT 客户端对 `xtdata.get_trading_calendar` 返回函数未实现错误（`function not realize`），从根源上不支持。
    - 服务端需改为优雅降级（返回明确的“不支持”说明），而非 500。
  - 全市场订阅 `/subscribe/whole_quote`：
    - QMT 底层支持良好（在 VM 上直接调用 `xtdata.subscribe_whole_quote(['SH','SZ'])` 返回成功）。
    - 当前 HTTP 层 422 为入参 JSON 结构不匹配（服务端期望数组，调用方传对象），需要统一规范。

---

## 5. 与 QMT SDK 的差距与扩展方向

### 5.1 潜在可接入能力（按功能块）

1. 行情维度扩展（`xtdata`）：
   - 更细粒度的历史数据：分时、分笔。
   - Level-2 深度行情（若账户开通）。
   - 指数、板块指数专用接口。
2. 账户与风险管理：
   - 历史委托、历史成交按日期段查询。
   - 融资融券负债明细、担保品明细。
   - 实时风控状态、保证金占用情况。
3. 多品种支持：
   - 期货、期权、债券、基金等的下单与行情 API。
4. 系统状态与监控：
   - QMT 网关连接状态。
   - 系统时间、心跳检测。

### 5.2 扩展封装原则

1. 统一风格：
   - 所有新接口均通过 `qmt_handler.py` 封装，再在 `api.py` 暴露 HTTP。
   - 命名风格与现有接口对齐（REST + 小写路径）。
2. 本地主机优先：
   - 每新增一个功能块，必须同时提供：
     - VM 侧 QMT 封装。
     - 本地侧测试用例（添加到 `verify_suite.py` 或新测试文件）。
3. 明确“不支持”的能力：
   - 像交易日历这种根源不支持的功能，在 HTTP 层返回可机器识别的状态（例如 501 和结构化错误详情）。

---

## 6. 存储与部署约定

### 6.1 虚拟机中的存储位置

1. QMT 官方数据：
   - 保持使用 QMT 默认的 `userdata_mini` 目录，不做修改：
     - `C:\国金证券QMT交易端\userdata_mini`
2. Bridge 项目：
   - 代码：
     - `C:\Users\zhang\Desktop\QMT-bridge\src\qmt_bridge`
   - （建议规划）后续可以增加：
     - `logs\`：存放服务端日志（启动、错误、关键调用）。
     - `config\`：如有额外配置（账户 ID、运行模式）可单独放置。

### 6.2 本地主机中的存储位置

1. 项目代码与测试：
   - 根目录：`/home/sensen/dev/projects/QMT-bridge`
   - 测试脚本：
     - 集成验证：`verify_suite.py`
     - 单元测试：`tests/`
2. 配置：
   - `.env` 或环境变量（参考 `src/qmt_bridge/app/core/config.py:4-12`）用于控制：
     - `MINI_QMT_PATH`
     - `ACCOUNT_ID`
     - `MOCK_MODE`

---

## 7. 开发与验证流程建议

### 7.1 启动与联通性检查

1. 在虚拟机中启动 Bridge 服务（可通过 SSH 命令或本地脚本）。
2. 本地执行连通性测试：
   - `make test-api`（`Makefile:86-90`）或
   - `curl -f http://192.168.122.132:8001/api/v1/assets`

### 7.2 回归测试：`verify_suite.py`

1. 在本地运行：
   - `python3 verify_suite.py`
2. 预期：
   - 所有核心接口（资产、持仓、Tick、K 线、下单/撤单、板块、财务、分红等）均返回 PASS。
   - 交易日历与全市场订阅的行为：
     - 日历：若 QMT 客户端未实现，则返回明确“不支持”信息，并在测试中标记为 SKIP。
     - 全市场订阅：在 JSON 约定明确之后应返回 PASS，否则也以 SKIP 并说明原因。

### 7.3 新接口的引入步骤

1. 在虚拟机 Python 环境测试 `xtquant` 能力（例如通过 SSH 执行 `python -c "from xtquant import xtdata; dir(xtdata)"`）。
2. 根据功能选择合理的封装方式，在 `qmt_handler.py` 中添加对应方法。
3. 在 `api.py` 中增加 HTTP 路由，并保持与文档一致的路径与参数。
4. 在本地编写或扩展测试用例：
   - 集成层：在 `verify_suite.py` 中增加相应测试。
5. 更新文档：
   - 在 `docs/api/reference.md` 中补充新接口的行为与参数。

---

## 8. 阶段性计划（Roadmap）

### 阶段 1：稳定现有接口（已基本完成）

- 确保现有订单、账户、行情、扩展数据接口在本地 → VM 全链路可用。
- 澄清并记录：
  - 交易日历未实现（客户端功能缺失）。
  - 全市场订阅参数约定问题（422）。

### 阶段 2：补齐异常处理与文档

- 在服务端对“功能未实现”的 QMT 调用增加显式错误描述。
- 对 `/subscribe/whole_quote` 统一请求体约定（数组或对象），并更新文档与客户端调用方式。

### 阶段 3：扩展 xtquant 能力

- 根据业务优先级，从以下方向逐步扩展：
  - 更多行情周期与品种。
  - 历史委托与成交的丰富过滤条件。
  - 信用交易与多品种（期货/期权等）的专用接口。

### 阶段 4：监控与可观测性

- 增加基础监控指标：
  - 接口成功率、延迟分布。
  - QMT 连接状态。
  - 关键资源使用情况（如内存、线程数）。

---

## 9. 后续对接说明

- 本文档的目标，是为你后续在本地主机上进行策略和服务开发提供清晰的“蓝图”：  
  - 你可以按照各个阶段的计划，逐步把更多 QMT 能力迁移/暴露到当前项目中。  
  - 每新增一个接口，都建议同时配套：
    - VM 端 `xtquant` 功能验证。
    - `qmt_handler.py` 和 `api.py` 封装。
    - 本地验证用例与文档更新。

后续如果确定了你的主要交易品种（如仅做 A 股股票，或需要期权/期货），可以在此文档基础上再加一份“业务场景优先级表”，专门为那些场景设计接口组合与调用示例。

