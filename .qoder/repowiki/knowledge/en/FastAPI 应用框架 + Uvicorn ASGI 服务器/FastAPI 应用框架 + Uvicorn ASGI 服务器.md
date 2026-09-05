---
kind: external_dependency
name: FastAPI 应用框架 + Uvicorn ASGI 服务器
slug: fastapi-uvicorn
category: external_dependency
category_hints:
    - framework_behavior
scope:
    - '**'
source_files:
    - src/qmt_bridge/main.py
    - pyproject.toml
    - docs/guides/architecture.md
---

### 身份与角色
- FastAPI 作为 Web 框架定义 REST API（路由前缀 `/api/v1`）和 WebSocket 端点（`/ws/events`）。

### 集成模式
- 入口 `main.py` 创建 FastAPI 应用，在 lifespan 钩子中启动/停止 QMT Service，注册路由中间件（补充 `X-Trace-Id`、`X-Response-Time-ms`），并提供 `/health` 健康检查。
- 所有外部请求经路由层并发限流（`asyncio.Semaphore`）、超时保护（三层：连接/操作/API 请求），再转发到 QMT 适配层。

### 依赖分组
- FastAPI、Uvicorn、WebSockets、Python-Multipart 等属于 `[server]` 可选依赖组，需通过 `uv sync --extra server` 或 `.\run.ps1 install` 安装；仅安装核心依赖不会包含这些包。

### 行为约定
- 错误统一映射为 HTTP 状态码（400/403/404/422/429/500/503/504），响应体含结构化错误信息。
- 交易相关接口受 `TRADING_ENABLED` 开关保护，关闭时返回 403。