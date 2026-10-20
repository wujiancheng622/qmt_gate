# 按策略的事件流（2026-10-20）

共享账户模式下，策略的**真实数据**（账户、订单、成交、事件）一律走带令牌的 REST：`/strategy-accounts/{id}/…`，天然按策略隔离。WebSocket 只是"提示"（收到后去拉自己的账本视图）。

- `ws://host:8001/api/v1/strategy-accounts/{id}/ws`：**本策略自己的事件流**。令牌放请求头 `x-strategy-token`（不放 URL）。服务端用账本里本策略下过单的 `order_remark` 过滤，只转发本策略订单的 ORDER_UPDATE / TRADE_REPORT / CORE_EXEC_HINT / ORDER_ERROR / CANCEL_ERROR，以及服务级 ERROR；**不转发** ASSET_UPDATE（全账户现金）和别的策略的订单。令牌错误或策略不存在：握手即拒绝（1008）。
- `ws://host:8001/api/v1/ws/events`：旧的全账户事件流，无鉴权，所有策略的订单都在里面。`WS_GLOBAL_EVENTS_ENABLED=False`（`runtime/service/backend.env`）可在 enforced 模式下拒绝它；所有策略迁到按策略流之后再关。
- SDK：`QMTClientConfig(host, port, strategy_id="policy", strategy_token=...)` 两者都给时自动连按策略流。Policy 在共享模式下已这样配置。

验证：`tests/test_event_stream_contract.py`（过滤逻辑）、`scripts/step2_events.py`（实盘模拟：sim_grid 5 条、sim_rot 5 条、空闲 etf_probe 0 条，无他人订单，错误令牌被拒）。
