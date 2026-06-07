# QMT-bridge 数据流与运行机制详解

## 1. 你最关心的主问题

如果把这个系统压缩成一句话，它解决的是：

“如何把只能在 Windows/QMT 内部调用的行情和交易能力，稳定地暴露给外部策略系统使用。”

因此，这个系统最重要的不是某一个接口，而是整条调用链是否清晰、可控、可观测。

## 2. 一次请求的完整生命周期

以 `GET /api/v1/market_data` 为例，一次请求会经历下面几个阶段：

### 阶段 1：客户端发起请求

调用方可能是：

- 主项目里的数据更新脚本
- 独立的调试脚本
- Python SDK `QMTClient`
- Postman / curl / 浏览器

如果来自 SDK，则入口一般是：

- `QMTClient.get_kline()`

### 阶段 2：FastAPI 路由接收请求

入口在：

- `src/qmt_bridge/app/routers/api.py`

路由层负责做三件事：

1. 解析请求参数
2. 做并发和超时保护
3. 把请求转发给 `QMTService`

### 阶段 3：QMTService 调用 xtquant

入口在：

- `src/qmt_bridge/app/services/qmt_handler.py`

这一层会：

- 判断是否在 Mock 模式
- 判断是否需要下载历史数据
- 调用 `xtdata.get_market_data()`
- 对返回结果做 JSON 化整理

### 阶段 4：结果转换

`xtquant` 返回的数据通常更偏底层和 DataFrame 风格，不适合原样直接暴露给 HTTP 客户端。

因此系统会把结果转换成更稳定、易消费的结构，例如：

```json
{
  "stock_code": "510300.SH",
  "bars": [
    {
      "time": 20240102000000,
      "open": 3.512,
      "high": 3.530,
      "low": 3.500,
      "close": 3.526,
      "volume": 123456789,
      "amount": 432100000.0
    }
  ]
}
```

### 阶段 5：HTTP 返回

路由层把结果编码成 JSON 返回给调用方。

如果有错误，则会在这里被转换为：

- `429`: 并发过高
- `503`: QMT 未连接
- `504`: QMT 操作或 API 请求超时
- `500`: 其他内部异常

## 3. 三类超时的区别

这个系统里超时不是一层，而是三层。

### 3.1 连接超时

配置项：

- `QMT_CONNECT_TIMEOUT`

含义：

- 服务启动时，等待 QMT 建立连接的最长时间

对应代码位置：

- `src/qmt_bridge/main.py`

### 3.2 单次操作超时

配置项：

- `QMT_OPERATION_TIMEOUT`

含义：

- 一次具体 QMT 调用最多执行多久，例如查询持仓、拉 K 线、下单

对应代码位置：

- `src/qmt_bridge/app/routers/api.py`

### 3.3 整体请求超时

配置项：

- `API_REQUEST_TIMEOUT`

含义：

- 从 API 入口到最终返回，整条请求链允许的总时长

它比单次操作超时更外层，用于兜底。

## 4. Mock 模式是怎么工作的

Mock 模式不是只在“返回值层”做替代，而是从更底层开始兜底。

### 4.1 导入阶段兜底

在 `qmt_handler.py` 中，如果：

- 当前环境不能正常导入 `xtquant`
- 或者配置了 `MOCK_MODE=True`

系统会改用一套本地假的类：

- `XtQuantTrader`
- `StockAccount`
- `XtQuantTraderCallback`

这样做的好处是：

- 非 Windows 环境也能跑服务
- 前后端联调不依赖真实 QMT
- 接口测试可以先走通主流程

### 4.2 业务方法级 Mock

很多方法内部也会单独分支，例如：

- `get_assets()`
- `get_positions()`
- `get_market_data()`
- `get_tick_data()`

在 Mock 模式下返回构造好的示例数据，方便外部调用方继续开发。

## 5. 为什么要单独有 SDK

很多系统做到 HTTP API 就停止了，但这个项目额外做了 `sdk.py`，原因是：

### 5.1 屏蔽底层协议细节

业务代码不必每次自己拼 URL、组织参数、处理 JSON。

### 5.2 统一异常与重试策略

SDK 已经把：

- 网络错误
- 超时
- 5xx 错误

做了统一处理。

### 5.3 统一数据模型

比如：

- `OrderRequest`
- `OrderResponse`
- `AssetResponse`
- `Position`

这样业务侧不是直接在一堆 dict 上硬写字段名。

## 6. WebSocket 事件链路

这个项目除了请求-响应式接口，还有一条事件链路。

### 6.1 QMT 原始事件来源

QMT 在订单更新、成交回报时，会回调：

- `on_stock_order()`
- `on_stock_trade()`

### 6.2 本系统的处理方式

这两个回调不会直接操作 WebSocket，而是先构造一个标准事件对象，放到 `queue.Queue()` 中。

原因是：

- 回调线程和 WebSocket 协程不是同一个执行上下文
- 先入队可以解耦生产者和消费者

### 6.3 WebSocket 消费方式

`/ws/events` 会持续轮询队列：

1. 如果队列有事件，立即发给客户端
2. 如果队列为空，sleep 很短时间后继续轮询

这是一种简单直接的实现，优点是容易理解，缺点是存在轮询开销。

## 7. 行情接口为什么要做二次整理

`xtdata.get_market_data()` 返回的数据结构对“程序内部处理”很友好，但对 HTTP API 不够友好。

典型问题包括：

- 带有 pandas / numpy 类型
- 多字段分散在多个对象中
- 直接序列化成 JSON 不够直观

因此 `QMTService.get_market_data()` 和 `get_market_data_ex()` 做了两件关键事：

1. 把多张表重组为按股票、按 bar 的 JSON 结构
2. 把 numpy/pandas 标量转成原生 Python 类型

这一步是这个桥接系统最关键的“适配”价值之一。

## 8. 交易安全是怎么控制的

这个系统里有一个非常重要的总开关：

- `TRADING_ENABLED`

对应逻辑在：

- `src/qmt_bridge/app/routers/api.py`

也就是说，哪怕服务连接上了 QMT，只要这个变量没开，`POST /orders` 也会被拒绝。

这是一层非常必要的“硬保护”，因为：

- 测试环境可能也连着真实账户
- 调试脚本可能误调用下单接口
- SDK 调用方可能没有严格区分只读与可交易场景

## 9. 关键配置项对照表

| 配置项 | 作用 | 风险点 |
|---|---|---|
| `ACCOUNT_ID` | 指定交易账户 | 错配会连错账户 |
| `MINI_QMT_PATH` | QMT 安装 / 用户数据路径 | 路径错会导致连接失败 |
| `MOCK_MODE` | 是否启用模拟模式 | 误开会拿到假数据 |
| `TRADING_ENABLED` | 是否允许下单 | 误开会放出真实交易能力 |
| `PORT` | 服务监听端口 | 与其他服务冲突 |
| `QMT_CONNECT_TIMEOUT` | 启动连接超时 | 太短可能误判失败 |
| `QMT_OPERATION_TIMEOUT` | 单次 QMT 调用超时 | 太短会导致查询频繁 504 |
| `API_REQUEST_TIMEOUT` | 整体 API 超时 | 太短会导致外部调用不稳定 |
| `MAX_CONCURRENT_REQUESTS` | 最大并发数 | 太大可能压垮 VM / QMT |

## 10. 你在阅读源码时的推荐路线

推荐带着“从外到内”的思路阅读：

1. 先看 `README.md`，知道系统目标
2. 再看 `main.py`，知道服务怎么启动
3. 再看 `api.py`，知道外部能调什么
4. 再看 `qmt_handler.py`，知道每个接口最后怎么落到 xtquant
5. 最后看 `sdk.py`，知道业务方为什么可以方便调用

## 11. 你后面改代码时最容易踩的坑

### 11.1 只改了 SDK，没改服务端

很多能力是两头配套的：

- 服务端暴露接口
- SDK 封装调用方法

改一边不改另一边，很容易出现“接口存在但 SDK 不可用”或“SDK 方法有了但服务端没实现”。

### 11.2 直接把 xtquant 原始对象返回给 API

这样会导致：

- JSON 序列化失败
- 返回结构不稳定
- 外部调用方难以解析

### 11.3 把超时全堆在一层

这个项目的超时分层是有意义的，不能简单粗暴地只保留一个总超时。

### 11.4 在非 Windows 环境下误以为真实模式可运行

这个项目的“真实价值”依赖 QMT 和 `xtquant`，非对应环境只能走 Mock 或纯 SDK 联调。

## 12. 一句话总结

如果你以后要向别人介绍这套子系统，可以直接这么说：

“`QMT-bridge` 是一个把 QMT/xtquant 封装成标准 HTTP + WebSocket 服务，并额外提供 Python SDK 的桥接层；它的核心价值不是策略，而是把交易终端能力稳定、安全、可远程地暴露给外部系统。”
