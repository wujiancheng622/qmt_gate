# QMT-bridge 系统总览

## 1. 子项目定位

`QMT-bridge` 是整个 ETF 系统里的“常规行情与交易桥接层”。

它本身不做以下事情：

- 不做策略计算
- 不做因子挖掘
- 不做回测
- 不做择时
- 不做组合优化

它专门做一件事：把只能在 Windows/QMT 环境里调用的 `xtquant` 能力，包装成一个能被外部系统稳定消费的 HTTP / WebSocket 服务，并额外提供一个 Python SDK，方便别的项目直接调用。

在你的总系统里，它和主项目的关系可以理解为：

```text
ETF 主项目
  ├─ 非常规数据：Tushare / AkShare / 其他数据脚本
  └─ 常规行情数据：QMT-bridge
                      ├─ 服务端：FastAPI 暴露 HTTP / WS 接口
                      ├─ 适配层：QMTService 调 xtquant
                      └─ 客户端：QMTClient SDK 被主项目调用
```

## 2. 这个项目为什么单独拆出来

拆分这个桥接层的核心原因有 4 个：

1. `xtquant` 强依赖 Windows + QMT 运行环境，不能自然融入 Linux / 普通研究环境。
2. 把“QMT 依赖”隔离出来后，主策略项目不需要直接 import `xtquant`。
3. 可以通过 HTTP/WS 做跨机器调用，主项目和 Windows 虚拟机可以彻底解耦。
4. 部署、监控、回滚都可以围绕这个小系统单独做，降低主项目复杂度。

## 3. 系统里的三层结构

从代码组织看，这个子项目其实有三层：

### 3.1 服务入口层

文件：

- `src/qmt_bridge/main.py`

职责：

- 创建 FastAPI 应用
- 在应用启动时启动 `QMTService`
- 注册 API 路由
- 增加中间件，例如 trace id 和响应耗时
- 提供 `/health` 健康检查

这一层可以理解为“应用壳子”。

### 3.2 API 路由层

文件：

- `src/qmt_bridge/app/routers/api.py`

职责：

- 定义外部可访问的 HTTP / WebSocket 接口
- 做并发限制
- 统一处理超时
- 把内部异常转换成 HTTP 状态码
- 把外部请求参数转发给 `QMTService`

这一层不应该直接写太多 `xtquant` 细节，它主要做“协议层”和“异常边界管理”。

### 3.3 QMT 适配层

文件：

- `src/qmt_bridge/app/services/qmt_handler.py`

职责：

- 管理与 QMT / xtquant 的真实连接
- 封装 `xttrader` 和 `xtdata`
- 提供统一的 Python 方法给 API 路由调用
- 处理 Mock 模式
- 接收 QMT 回调并放入事件队列，给 WebSocket 推送使用

这一层是整个子项目最核心的代码，因为它把外部世界和 `xtquant` 实际粘合起来了。

## 4. 服务端和 SDK 的关系

很多人第一次看这个项目时，容易把“服务端”和“SDK”混在一起。

实际上它们是两个方向相反的角色：

### 4.1 服务端

相关文件：

- `src/qmt_bridge/main.py`
- `src/qmt_bridge/app/...`

职责：

- 运行在 Windows 虚拟机
- 直接连 QMT
- 提供 REST API / WebSocket

### 4.2 SDK 客户端

相关文件：

- `src/qmt_bridge/sdk.py`
- `src/qmt_bridge/__init__.py`

职责：

- 运行在其他业务项目里
- 通过 HTTP / WS 访问上面的服务端
- 为业务项目提供更 Python 化的调用接口

也就是说：

```text
业务项目 -> QMTClient(SDK) -> HTTP / WS -> FastAPI 服务端 -> QMTService -> xtquant -> QMT
```

## 5. 核心数据流

### 5.1 获取 K 线

以主项目通过 QMT-bridge 拉日线数据为例：

1. 主项目创建 `QMTClient`
2. SDK 调用 `GET /api/v1/market_data`
3. FastAPI 路由收到请求
4. 路由把调用转发给 `qmt_service.get_market_data()`
5. `QMTService` 再调用 `xtdata.get_market_data()`
6. `xtquant` 返回 DataFrame 风格数据
7. `QMTService` 把它整理成更适合 JSON 返回的 `bars` 列表
8. API 返回给 SDK
9. SDK 再把结果交给主项目消费

### 5.2 下单

1. 外部调用 `QMTClient.submit_order()`
2. SDK 发 `POST /api/v1/orders`
3. 路由检查 `TRADING_ENABLED`
4. 路由调用 `qmt_service.submit_order()`
5. `QMTService` 调用 `XtQuantTrader.order_stock()`
6. 返回 `order_id`
7. 如后续有订单状态变化，QMT 回调 `on_stock_order()`
8. 回调事件被写入队列
9. WebSocket 客户端可从 `/ws/events` 收到推送

## 6. 这个系统里的稳定性设计

虽然代码规模不大，但这里其实已经有几层稳定性保护：

### 6.1 启动超时

在 `main.py` 的 lifespan 中，启动 `QMTService` 是带超时的，防止 FastAPI 启动时永久卡死。

### 6.2 单次 QMT 调用超时

在 `api.py` 里，所有 QMT 调用会被 `_call_qmt()` 包裹，并使用 `QMT_OPERATION_TIMEOUT` 控制。

### 6.3 整体 API 请求超时

`_call_api()` 再在外层套一层 `API_REQUEST_TIMEOUT`，避免出现“QMT 调用没超时，但整个请求卡住太久”的情况。

### 6.4 并发限流

路由层使用 `Semaphore` 限制并发，避免 Windows 虚拟机或 QMT 被突发请求压垮。

### 6.5 SDK 自动重试

在 `sdk.py` 里，客户端对 5xx / 网络错误 / 超时做了自动重试，降低临时抖动对业务侧的影响。

### 6.6 Mock 模式

在开发或非 Windows 环境下，可以走 Mock 分支，这样可以让接口联调和 UI/脚本开发继续进行。

## 7. 目录阅读优先级

如果你是第一次系统学习这个子项目，建议按下面顺序看：

1. `README.md`
2. `docs/guides/system_overview_zh.md`
3. `src/qmt_bridge/main.py`
4. `src/qmt_bridge/app/routers/api.py`
5. `src/qmt_bridge/app/services/qmt_handler.py`
6. `src/qmt_bridge/sdk.py`
7. `src/qmt_bridge/app/schemas/models.py`
8. `tests/integration/verify_suite.py`

## 8. 和主项目的边界

这个子项目只负责“把 QMT 能力暴露出来”，不负责决定：

- 拉哪些 ETF
- 拉到哪里落盘
- 如何转成 parquet
- 如何做增量更新
- 如何参与因子计算

这些属于主项目的数据编排逻辑。

所以你在学习时，要把边界想清楚：

- `QMT-bridge` 解决的是“如何拿到数据 / 如何发出交易 / 如何收到事件”
- 主项目解决的是“这些数据怎么进入策略研究和生产流程”

## 9. 阅读时最值得关注的 5 个问题

建议你边看代码边回答这 5 个问题：

1. 请求进入 FastAPI 后，在哪一层被限流和超时控制？
2. `QMTService` 是如何把 `xtquant` 返回的数据改造成 JSON 的？
3. Mock 模式和真实模式的分叉点在哪里？
4. WebSocket 事件是如何从 QMT 回调流到前端/客户端的？
5. SDK 为什么要自己做重试，而不是完全依赖服务端？

只要这 5 个问题看明白了，这个子项目的主干就基本吃透了。
