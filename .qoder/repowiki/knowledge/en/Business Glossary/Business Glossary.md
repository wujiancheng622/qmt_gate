---
kind: business_term
name: Business Glossary
category: business_term
scope:
    - '**'
---

### QMT Bridge
- Definition：本项目对外提供的数据桥接服务，将只能在 Windows/QMT 环境调用的 xtquant 能力包装为标准 HTTP/WS 接口，使外部策略项目无需直接依赖 QMT 即可获取行情、交易、账户等数据。
- Aliases：qmt-bridge、Bridge服务、数据桥接服务

### Mini QMT
- Definition：国金证券 QMT 交易端的轻量版客户端，提供 xtquant Python SDK；服务运行前需提前安装并登录该终端，`MINI_QMT_PATH` 指向其用户数据目录。
- Aliases：miniQMT、QMT终端

### xtquant
- Definition：QMT 官方 Python SDK，包含 `xttrader`（交易接口）和 `xtdata`（行情/基础数据接口），是本项目的底层业务依赖，仅在 Windows+QMT 环境下可用。
- Aliases：xttrader、xtdata

### QMTService
- Definition：QMT 适配层的核心单例类，负责管理与 QMT/xtquant 的真实连接、会话生命周期、事件回调队列，以及所有交易/行情/扩展数据的统一方法封装。
- Aliases：QMT服务、适配层

### QMTClient
- Definition：供外部策略项目使用的 Python SDK 客户端，通过 HTTP/WS 调用 QMT Bridge 服务，内置自动重试机制，屏蔽网络抖动和临时 5xx 错误。
- Aliases：SDK客户端、QMTClientConfig

### TRADING_ENABLED
- Definition：控制是否允许下单的业务开关，默认 False；开启后才能调用交易相关接口，防止误触发真实交易。
- Aliases：交易开关

### 三层超时
- Definition：服务的稳定性设计：连接超时（QMT_CONNECT_TIMEOUT，默认10s）、操作超时（QMT_OPERATION_TIMEOUT，默认30s）、请求超时（API_REQUEST_TIMEOUT，默认60s），分别保护 QMT 连接建立、单次 QMT 调用和完整 HTTP 请求链。
- Aliases：超时保护、超时配置

### 订单更新事件
- Definition：QMT 内部线程通过 `on_stock_order` 回调产生的 ORDER_UPDATE 事件，经由 queue 桥接后通过 WebSocket `/ws/events` 推送给客户端，反映委托状态变化。
- Aliases：ORDER_UPDATE、委托事件

### 成交回报事件
- Definition：QMT 内部线程通过 `on_stock_trade` 回调产生的 TRADE_REPORT 事件，经由 queue 桥接后通过 WebSocket `/ws/events` 推送给客户端，反映实际成交信息。
- Aliases：TRADE_REPORT、成交事件
