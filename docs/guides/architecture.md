# 架构与源码导读

本文档整合了系统总览、数据流分析和源码阅读路线，帮助你从全局到细节逐步理解整个项目。

---

## 1. 系统定位

`QMT-bridge` 是一个纯粹的**数据桥接服务**，把只能在 Windows/QMT 环境里调用的 `xtquant` 能力，包装成能被外部系统稳定消费的 HTTP / WebSocket 服务，并额外提供 Python SDK。

它不做：策略计算、因子挖掘、回测、择时、组合优化。


### 为什么单独拆出来

1. `xtquant` 强依赖 Windows + QMT 运行环境，不能自然融入 Linux 环境。
2. 把"QMT 依赖"隔离后，主策略项目不需要直接 import `xtquant`。
3. 通过 HTTP/WS 跨机器调用，主项目和 Windows 虚拟机彻底解耦。
4. 部署、监控、回滚可以围绕这个小系统单独做。

---

## 2. 三层架构

```
src/qmt_bridge/
├── main.py                          # 服务入口层
├── sdk.py                           # 客户端 SDK
└── app/
    ├── core/config.py               # 配置中心
    ├── routers/api.py               # API 路由层
    ├── schemas/models.py            # 数据模型层
    └── services/qmt_handler.py      # QMT 适配层
```

### 2.1 服务入口层（main.py）

职责：
- 创建 FastAPI 应用
- 在 lifespan 钩子中启动和停止 `qmt_service`
- 注册 API 路由前缀 `/api/v1`
- HTTP 中间件：给每个请求补充 `X-Trace-Id` 和 `X-Response-Time-ms`
- 提供 `/health` 健康检查（返回 `connected` 状态）

### 2.2 API 路由层（api.py）

职责：
- 定义外部可访问的 HTTP / WebSocket 接口
- 并发限制（Semaphore）
- 三层超时保护
- 把内部异常转换成 HTTP 状态码
- 转发请求参数给 `QMTService`

这一层不直接写 `xtquant` 细节，只做"协议层"和"异常边界管理"。

### 2.3 QMT 适配层（qmt_handler.py）

职责：
- 管理与 QMT / xtquant 的真实连接
- 封装 `xttrader`（交易）和 `xtdata`（行情）
- 提供统一的 Python 方法给 API 路由调用
- 接收 QMT 回调并放入事件队列，给 WebSocket 推送使用

这是整个项目最核心的代码，它把外部世界和 `xtquant` 实际粘合起来。

---

## 2.4 两个服务角色（2026-10-19 起）

`main.py` 按 `QMT_ROLE` 决定注册哪些路由：`market` 只注册行情路由（白名单 `_MARKET_PATHS`），并在 `config.py` 中强制 `TRADING_ENABLED=False`、`SHARED_ACCOUNT_MODE=off`；`full` 注册全部。两个进程连接同一个 QMT 核心（pipe `qmt_gate_core`），核心里的策略是单线程，所以研发侧的大批量历史准备要避开交易时段，否则可能拖慢实盘报单。8002 对"没下载过的历史"每天第一次读某只股票的某个周期时先 `prepare_history`（仅 market 角色，见 `qmt_handler._ensure_prepared`），其余行为与 8001 共用同一份代码。

## 3. 核心数据流

### 3.1 一次请求的完整生命周期

以 `GET /api/v1/market_data` 为例：

```
客户端                      FastAPI 路由              QMTService           xtquant
  │                            │                        │                    │
  │  GET /market_data          │                        │                    │
  │ ──────────────────────────►│                        │                    │
  │                            │  _call_api()           │                    │
  │                            │  ├─ _call_qmt()        │                    │
  │                            │  │  ├─ 并发闸门(10ms)   │                    │
  │                            │  │  ├─ asyncio.to_thread                     │
  │                            │  │  └─────────────────►│ get_market_data()  │
  │                            │  │                     │ ──────────────────►│
  │                            │  │                     │◄────────────────── │
  │                            │  │                     │ DataFrame→JSON整理  │
  │                            │  │◄────────────────────│                    │
  │                            │◄───────────────────────│                    │
  │◄───────────────────────────│                        │                    │
```

关键点：路由层用 `asyncio.to_thread()` 把同步阻塞的 QMT 调用放到线程池执行，不阻塞事件循环。

### 3.2 下单流程（同步 + 异步）

下单分两个阶段：

**同步阶段（立即返回 order_id）：**
```
SDK.submit_order() → POST /orders → 检查 TRADING_ENABLED → QMTService.submit_order() → 返回 order_id
```

**异步阶段（通过 WebSocket 推送后续状态）：**
```
QMT SDK 内部线程
  ├─ on_stock_order()  → queue.put() → WebSocket → 客户端收到 ORDER_UPDATE
  └─ on_stock_trade()  → queue.put() → WebSocket → 客户端收到 TRADE_REPORT
```

### 3.3 WebSocket 事件链路

QMT 回调在 **xtquant SDK 自己的线程**里触发，不能直接操作 asyncio 协程。所以用 `queue.Queue` 做线程安全的桥梁：

```
QMT 回调线程                    FastAPI asyncio 协程
─────────────                   ──────────────────
on_stock_trade()                websocket_endpoint()
  └─ queue.put(event) ────────►   └─ queue.get_nowait()
                                     └─ websocket.send_json()
```

`/ws/events` 路由以 10ms 轮询队列，有事件就推给客户端。

---

## 4. 稳定性设计

### 4.1 三层超时

```
│←──────────── API_REQUEST_TIMEOUT (60s) ──────────────→│
│                                                        │
│  │←──── QMT_OPERATION_TIMEOUT (30s) ────→│             │
│  │                                        │             │
│  │  │←10ms→│                             │             │
│  │  │拿许可 │  线程池里跑 QMT             │             │
```

| 层级 | 配置项 | 默认值 | 作用 |
|------|--------|--------|------|
| 连接超时 | `QMT_CONNECT_TIMEOUT` | 10s | 服务启动时连接 QMT 的超时 |
| 操作超时 | `QMT_OPERATION_TIMEOUT` | 30s | 单次 QMT 调用的执行超时 |
| 请求超时 | `API_REQUEST_TIMEOUT` | 60s | 整个请求链（含排队+执行）的总超时 |

### 4.2 并发限流

`asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)` 控制同时进入 QMT 调用的请求数（默认 100）。超过时只等 10ms，拿不到许可直接返回 429。

### 4.3 SDK 自动重试

`sdk.py` 中的 `_request_json_with_retry()` 对 5xx / 网络错误 / 超时做了自动重试，降低临时抖动对业务侧的影响。

### 4.4 错误码映射

| HTTP 状态码 | 触发条件 |
|-------------|----------|
| 200 | 请求成功 |
| 400 | 参数错误 |
| 403 | 交易被禁止（TRADING_ENABLED=False） |
| 404 | 资源不存在（如撤单时订单未找到） |
| 422 | 请求体格式校验失败 |
| 429 | 并发过高 |
| 500 | 服务端内部异常 |
| 503 | QMT 未连接 |
| 504 | QMT 操作或 API 请求超时 |

---

## 5. 关键配置项

| 配置项 | 作用 | 风险点 |
|--------|------|--------|
| `ACCOUNT_ID` | 指定交易账户 | 必填，不填会启动失败 |
| `MINI_QMT_PATH` | QMT 用户数据目录 | 路径错会导致连接失败 |
| `XTQUANT_PATH` | xtquant 库目录 | 不设则需 sys.path 已包含 |
| `TRADING_ENABLED` | 是否允许下单 | 误开会放出真实交易能力 |
| `PORT` | 服务监听端口 | 默认 8001 |
| `QMT_CONNECT_TIMEOUT` | 启动连接超时 | 太短可能误判失败 |
| `QMT_OPERATION_TIMEOUT` | 单次 QMT 调用超时 | 太短会导致查询频繁 504 |
| `API_REQUEST_TIMEOUT` | 整体 API 超时 | 太短会导致外部调用不稳定 |
| `MAX_CONCURRENT_REQUESTS` | 最大并发数 | 太大可能压垮 VM / QMT |

---

## 6. 源码阅读路线

### 6.1 六个文件的角色

| 文件 | 角色 | 重点看什么 |
|------|------|------------|
| `main.py` | 服务启动壳 | 应用如何启动和关闭 |
| `config.py` | 配置中心 | 所有运行时开关从哪里来 |
| `api.py` | 接口入口层 | 请求如何变成内部方法调用 |
| `qmt_handler.py` | 核心适配层 | xtquant 是如何被包装的 |
| `models.py` | 数据模型层 | 请求和返回的数据结构 |
| `sdk.py` | 客户端封装层 | 外部项目如何调用服务 |

### 6.2 推荐阅读顺序

```
main.py → api.py → qmt_handler.py → models.py → sdk.py
```

#### 第一站：main.py

关注 4 个点：
- `lifespan`：服务启动时如何连接 QMT
- `app.include_router(...)`：路由挂载到 `/api/v1`
- HTTP 中间件：trace id 和响应耗时
- `/health`：健康检查

#### 第二站：config.py

重点回答：
- 哪些变量是必须的？（`ACCOUNT_ID`、`MINI_QMT_PATH`、`TRADING_ENABLED`）
- 哪些变量控制稳定性？（三层超时、并发限制）

#### 第三站：api.py

按以下顺序阅读：
1. `_limit_concurrency()`：请求限流
2. `_call_qmt()`：为什么用 `asyncio.to_thread()`
3. `_call_api()`：异常如何映射成 HTTP 状态码
4. 业务接口：`/assets` → `/orders` → `/market_data` → `/ws/events`

#### 第四站：qmt_handler.py

这是最重要的文件，按以下段落阅读：
1. 导入与初始化：`xtquant` 如何被加载
2. `QMTService` 初始化：单例、`session_id`、`queue`、`connected`
3. 生命周期方法：`start()` / `stop()`
4. 核心业务方法：`submit_order()`、`get_market_data()`、`get_market_data_ex()`
5. 事件回调：`on_stock_order()`、`on_stock_trade()`、`on_disconnected()`

#### 第五站：models.py

重点关注：`OrderRequest`、`OrderResponse`、`AssetResponse`、`Position`、`EventMessage`

#### 第六站：sdk.py

带着"客户端视角"阅读：
1. `QMTClientConfig`：连接参数和重试参数
2. `_request_json_with_retry()`：URL 拼接、重试策略
3. 业务方法：本质都是 `_request_json_with_retry()` 的封装

---

## 7. 如何追踪一条功能链

### 例子：查 K 线接口

1. 从 SDK 的 `get_kline()` 开始
2. 看它请求的是哪个 URL（`GET /market_data`）
3. 去 `api.py` 找对应路由
4. 看路由最终调用了 `qmt_service` 的哪个方法（`get_market_data()`）
5. 去 `qmt_handler.py` 看这个方法如何调用 `xtdata`
6. 看最终返回结构是怎么组织的

### 例子：查 WebSocket 事件

1. 从 `sdk.py` 的 `listen_events()` 开始
2. 找到服务端对应 `/ws/events`
3. 看路由如何从队列中取数据
4. 再回到 `qmt_handler.py` 看哪些回调往队列里塞事件

---

## 8. 改代码时的建议

### 加新接口

推荐顺序：
1. 先在 `qmt_handler.py` 封装底层能力
2. 再在 `api.py` 加路由
3. 再在 `sdk.py` 加对应方法
4. 最后补 `docs/api/reference.md` 和 `docs/guides/sdk_guide.md`

### 改接口协议

要同时检查：`models.py`、`api.py`、`sdk.py`、`docs/api/reference.md`

### 容易踩的坑

- 只改了 SDK 没改服务端（或反过来），导致两头不配套
- 直接把 xtquant 原始对象返回给 API（JSON 序列化失败）
- 把超时全堆在一层（破坏分层超时的意义）

## 共享账户使用约定

多个策略共用一个 QMT 账号时：**同一时间一只证券只属于一个策略，空仓时谁先买归谁**（2026-11-02 用户决定）。

- 第一笔买单自动占用，不用提前登记；卖到 0 且单子结清后自动释放。
- 别的策略这时买入会被拒（409，`instrument is unowned or belongs to another strategy`），它这次跳过这只，钱空着，不会串账。
- 柜台上还有账本外的持仓、或还有送转股没到账时，也不能占用。沪深股票和基金之外的代码不能自动占用。
- 手动买的持仓走 `POST /strategy-accounts/{id}/holdings`：股数必须等于柜台持仓，整只转给策略，不动现金。Policy 页面添加手动标的时会自动调用。
- 已归策略的证券不要在 QMT 手动买卖，账本和柜台对不上会锁账本。没归策略的持仓（UNASSIGNED 或账本里没有）随便买卖，不参与对账。
- `register_security` 只用于提前指定归属，日常用不到。
