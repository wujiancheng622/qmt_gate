---
kind: external_dependency
name: xtquant — 国金证券 QMT 交易/行情 SDK（Windows-only）
slug: xtquant
category: external_dependency
category_hints:
    - vendor_identity
    - client_constraint
scope:
    - '**'
source_files:
    - src/qmt_bridge/app/services/qmt_handler.py
    - docs/guides/deployment.md
    - .trae/documents/QMT系统集成开发计划.md
---

### 身份与角色
- 国金证券 QMT 终端提供的 Python SDK，封装 `xttrader`（交易）和 `xtdata`（行情/基础数据），是本项目唯一的外部业务依赖。
- 服务运行在 Windows + Mini QMT 环境中；策略侧通过本项目的 HTTP/WS 接口间接调用，不直接 import `xtquant`。

### 集成方式
- 通过环境变量 `XTQUANT_PATH` 指向其库目录并加入 `sys.path`，或通过 `MINI_QMT_PATH` 定位 QMT 用户数据目录后由 QMT 自身加载。
- `qmt_handler.py` 中的 `QMTService` 单例维护连接、会话 ID、事件队列，并在启动时连接 QMT，后续所有交易/行情调用均经此层转发到 `xttrader` / `xtdata`。
- QMT 回调线程（`on_stock_order`、`on_stock_trade`、`on_disconnected`）通过 `queue.Queue` 桥接到 asyncio 协程，再由 WebSocket `/ws/events` 推送给客户端。

### 关键约束
- 强依赖 Windows + QMT 客户端环境，无法在 Linux 直接运行；部署必须落在安装了 Mini QMT 的 Windows VM。
- 交易开关 `TRADING_ENABLED` 默认关闭，开启后才允许下单。
- 部分能力当前未实现（如交易日历），服务端需返回 501 降级。

### 运维要点
- 使用 NSSM 或 Windows 计划任务将服务注册为系统进程，崩溃自动重启。
- 健康检查端点 `/health` 暴露 `connected` 字段用于监控。