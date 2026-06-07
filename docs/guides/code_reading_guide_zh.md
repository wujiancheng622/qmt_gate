# QMT-bridge 源码阅读地图

## 1. 阅读目标

这份文档不是 API 手册，而是“带你读代码”的路线图。

适合的场景：

- 你准备系统学习这个子项目
- 你要开始改某个接口，但不知道从哪里入手
- 你想理解“某个返回值是在哪里生成的”
- 你想确认服务端和 SDK 的对应关系

## 2. 源码总地图

最值得看的源码目录只有一个：

```text
src/qmt_bridge/
├── __init__.py
├── main.py
├── sdk.py
└── app/
    ├── __init__.py
    ├── core/
    │   └── config.py
    ├── routers/
    │   └── api.py
    ├── schemas/
    │   └── models.py
    └── services/
        └── qmt_handler.py
```

你可以把这几个文件理解为 6 个角色：

| 文件 | 角色 | 你该重点看什么 |
|---|---|---|
| `main.py` | 服务启动壳 | 应用如何启动和关闭 |
| `config.py` | 配置中心 | 所有运行时开关从哪里来 |
| `api.py` | 接口入口层 | 请求如何变成内部方法调用 |
| `qmt_handler.py` | 核心适配层 | xtquant 是如何被包装的 |
| `models.py` | 数据模型层 | 请求和返回的数据结构长什么样 |
| `sdk.py` | 客户端封装层 | 外部项目如何优雅调用服务 |

## 3. 第一站：先看 `main.py`

文件：

- `src/qmt_bridge/main.py`

你要重点关注 4 个点：

### 3.1 lifespan

这里决定了服务启动和关闭时要做什么。

关键理解：

- FastAPI 启动时，不只是把 HTTP 服务拉起来
- 它还要尝试启动 `qmt_service`
- 所以真正的系统初始化发生在这里

### 3.2 `app.include_router(...)`

这里把 `api.py` 里的路由挂到 `/api/v1` 前缀下。

理解这一点后，你就知道为什么所有 SDK 调用路径都以 `/api/v1` 开头。

### 3.3 HTTP 中间件

中间件会给每个请求补充：

- `X-Trace-Id`
- `X-Response-Time-ms`

这对排查慢请求和日志追踪很有用。

### 3.4 `/health`

这是最小健康检查接口，主要看两个信号：

- `connected`
- `mock_mode`

## 4. 第二站：看 `config.py`

文件：

- `src/qmt_bridge/app/core/config.py`

这是整个子项目的配置中心。

阅读这个文件时，请重点回答：

1. 哪些变量是必须的？
2. 哪些变量控制安全？
3. 哪些变量控制稳定性？

### 4.1 必看的配置

- `ACCOUNT_ID`
- `MINI_QMT_PATH`
- `MOCK_MODE`
- `TRADING_ENABLED`

### 4.2 必看的稳定性配置

- `QMT_CONNECT_TIMEOUT`
- `QMT_OPERATION_TIMEOUT`
- `API_REQUEST_TIMEOUT`
- `MAX_CONCURRENT_REQUESTS`

### 4.3 必看的日志配置

- `LOG_LEVEL`
- `LOG_DIR`
- `LOG_TO_FILE`
- `MASK_SENSITIVE_DATA`

## 5. 第三站：看 `api.py`

文件：

- `src/qmt_bridge/app/routers/api.py`

这一层是“最像网关”的地方。

阅读顺序建议如下。

### 5.1 先看 `_limit_concurrency()`

它告诉你：

- 这个系统如何做请求限流
- 为什么会返回 `429`

### 5.2 再看 `_call_qmt()`

它告诉你：

- 为什么同步的 QMT 调用能被 FastAPI 安全地包进异步接口
- 为什么用了 `asyncio.to_thread()`
- 为什么会有 `QMT_OPERATION_TIMEOUT`

### 5.3 再看 `_call_api()`

它是统一异常入口。

建议你重点看下面几类异常的映射关系：

- QMT 未连接 -> `503`
- 操作超时 -> `504`
- 其他异常 -> `500`

### 5.4 最后按业务分组看接口

建议按下面顺序看：

1. 账户类：`/assets`、`/positions`
2. 交易类：`/orders`、`/trades`
3. 行情类：`/market_data`、`/tick`
4. 扩展类：`/financial`、`/calendar`、`/dividends`
5. 事件类：`/ws/events`

## 6. 第四站：深入看 `qmt_handler.py`

文件：

- `src/qmt_bridge/app/services/qmt_handler.py`

这是全项目最重要的文件。

### 6.1 为什么它最重要

因为它负责把 `xtquant` 的以下能力揉合到一起：

- `XtQuantTrader`
- `xtdata`
- QMT 回调
- Mock 模式
- JSON 友好结构转换

### 6.2 阅读顺序建议

#### 第一段：导入与 Mock 替身类

先看顶部的 `try/except ImportError`。

你会理解：

- 为什么非真实环境也能启动
- 为什么服务端可以做纯接口联调

#### 第二段：`QMTService` 初始化

重点看：

- 单例实现
- `session_id`
- `queue`
- `connected`
- `trader` / `account`

#### 第三段：生命周期方法

- `start()`
- `stop()`

你会看明白服务到底什么时候连 QMT。

#### 第四段：最关键的 3 个业务方法

- `submit_order()`
- `get_market_data()`
- `get_market_data_ex()`

这 3 个方法能代表：

- 交易调用
- 单标的行情调用
- 多标的/多字段行情调用

#### 第五段：事件回调

- `on_stock_order()`
- `on_stock_trade()`
- `on_disconnected()`

这三段能帮你理解 WebSocket 事件从哪里来。

## 7. 第五站：看 `models.py`

文件：

- `src/qmt_bridge/app/schemas/models.py`

很多人会忽略这个文件，但它很重要，因为这里定义了“接口契约”。

你在这里重点关注：

- `OrderRequest`
- `OrderResponse`
- `AssetResponse`
- `Position`
- `EventMessage`

只要你理解了这些模型，就能更快判断：

- 请求体应该长什么样
- 返回体理想上应该长什么样
- SDK 与服务端之间哪些字段必须一致

## 8. 第六站：看 `sdk.py`

文件：

- `src/qmt_bridge/sdk.py`

这个文件要带着“客户端视角”去看，而不是服务端视角。

### 8.1 先看 `QMTClientConfig`

它定义了 SDK 的连接参数和重试参数。

### 8.2 再看 `_request_json_with_retry()`

这是 SDK 的核心方法。

你要重点看清：

- URL 是怎么拼的
- 为什么每次请求都创建 `ClientSession`
- 哪些错误会重试
- 为什么只对 `5xx` 做服务端重试

### 8.3 最后看业务方法

例如：

- `get_assets()`
- `get_positions()`
- `get_kline()`
- `get_tick()`
- `submit_order()`
- `listen_events()`

这些方法本质上都只是 `_request_json_with_retry()` 的业务封装。

## 9. 你要如何追一条功能链

如果你以后要查“某个接口怎么实现的”，建议用下面的方法。

### 例子：查 K 线接口

1. 从 SDK 的 `get_kline()` 开始
2. 看它请求的是哪个 URL
3. 去 `api.py` 找对应路由
4. 看路由最终调用了 `qmt_service` 的哪个方法
5. 去 `qmt_handler.py` 看这个方法如何调用 `xtdata`
6. 看最终返回结构是怎么组织的

### 例子：查 WebSocket 事件

1. 从 `sdk.py` 的 `listen_events()` 开始
2. 找到服务端对应 `/ws/events`
3. 看路由如何从队列中取数据
4. 再回到 `qmt_handler.py` 看哪些回调往队列里塞事件

## 10. 改代码时的建议策略

### 10.1 如果你要改接口协议

要同时检查：

- `models.py`
- `api.py`
- `sdk.py`
- `README_SDK.md`
- `docs/api/reference.md`

### 10.2 如果你要改真实 QMT 调用

重点检查：

- `qmt_handler.py`
- Mock 分支是否也要同步
- 返回值是否还能被 JSON 序列化

### 10.3 如果你要加新接口

推荐顺序：

1. 先在 `qmt_handler.py` 封装底层能力
2. 再在 `api.py` 加路由
3. 再在 `sdk.py` 加对应方法
4. 最后补文档和测试

## 11. 最后的学习建议

第一次学时，不要试图把所有接口一次性记住。

更高效的做法是先抓住这几个主轴：

1. 服务怎么启动
2. 路由怎么调服务
3. 服务怎么调 xtquant
4. 结果怎么变成 JSON
5. SDK 怎么再把它消费回去

这 5 个主轴搞懂后，你再看单个接口就会非常快。
