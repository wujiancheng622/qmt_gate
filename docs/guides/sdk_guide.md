# SDK 使用指南

本文档介绍如何安装和使用 QMT Bridge Python SDK（`qmt-data-bridge`）连接 QMT Bridge 服务。

完整的 HTTP 接口参数和返回值请参考 [API 接口参考](../api/reference.md)。

---

## 2. 配置

```python
import asyncio
from qmt_bridge import QMTClient, QMTClientConfig

config = QMTClientConfig(
    host="127.0.0.1",   # QMT Bridge 服务地址
    port=8001,          # 服务端口：实盘/账户用 8001；研发、回测查行情用 8002
    timeout=60,         # 请求超时（秒）
    max_retries=3,      # 最大重试次数
    retry_delay=1.0     # 重试延迟（秒）
)

client = QMTClient(config)
```

| 参数 | 说明 |
|------|------|
| `host` | 服务端地址，本地调试用 `127.0.0.1`，连远程 VM 用实际 IP |
| `port` | 服务端口，默认 8001 |
| `timeout` | 单次请求超时 |
| `max_retries` | 对 5xx/网络错误的自动重试次数 |
| `retry_delay` | 重试间隔（秒） |

---

## 3. 功能用法

### 3.1 账户查询

```python
# 资金信息
assets = await client.get_assets()
print(f"可用资金: ¥{assets.cash:,.2f}")
print(f"持仓市值: ¥{assets.market_value:,.2f}")
print(f"总资产: ¥{assets.total_asset:,.2f}")

# 持仓列表
positions = await client.get_positions()
for pos in positions:
    print(f"{pos.stock_code}: {pos.volume}股, 市值¥{pos.market_value:,.2f}")
```

### 3.2 行情数据

```python
# K线数据
kline = await client.get_kline(
    code="600000.SH",
    period="1d",          # 支持 "1m", "5m", "1d"
    count=10,             # 条数，-1 为全部
    dividend_type="front" # 前复权
)
print(f"获取到 {len(kline['bars'])} 条K线")

# 实时 Tick
tick = await client.get_tick("600000.SH")

# 批量行情
batch_data = await client.get_market_data_batch(
    stock_list=["600000.SH", "600036.SH"],
    period="1d",
    count=5
)
for code, bars in batch_data.items():
    print(f"{code}: {len(bars)} 条")
```

**注意**：首次请求分钟级 K 线时会自动下载历史数据，可能需要 1-3 秒。

ETF 原始行情与因子行情需分开请求、分开保存：

```python
raw = await client.get_kline(
    "510300.SH", start_time="20120528", end_time="20260904", count=-1,
    dividend_type="none", fill_data=False, download=True,
)
front = await client.get_kline(
    "510300.SH", start_time="20120528", end_time="20260904", count=-1,
    dividend_type="front", fill_data=False,
)
dates = await client.get_trading_dates("SH", "20180101", "20260904")
```

服务端升级后需重启。返回值回显实际 `dividend_type/fill_data`；历史接口中的毫秒时间戳按 Asia/Shanghai 解释。

### 3.3 交易操作

```python
from qmt_bridge import OrderRequest, Direction

# 下单
order = OrderRequest(
    stock_code="600000.SH",
    volume=100,
    price=10.5,                   # 价格，0 为市价
    direction=Direction.BUY,      # 买入=23, 卖出=24
    strategy_id="algo_1",
    order_remark="测试订单"
)
result = await client.submit_order(order)
print(f"订单ID: {result.order_id}")

# 查询委托（返回 {"orders": [...]}）
orders_resp = await client.get_orders(cancelable_only=False)
for order in orders_resp.get("orders", []):
    # 判买卖用 side，不要用 direction —— 后者恒为 48
    print(f"订单 {order['order_id']}: {order['side']} {order['stock_code']} "
          f"状态={order['order_status']}")

# 查询成交（返回 {"trades": [...]}）
trades_resp = await client.get_trades()

# 撤单：order_id 原样回传，不要转 int（港股的形如 'xt1090521403'）
res = await client.cancel_order(result.order_id)
if res["status"] != "cancelled":
    logger.warning("撤单没撤掉: %s (order_status=%s)", res["status"], res["order_status"])
```

**安全提示**：服务端必须设置 `TRADING_ENABLED=True` 才能执行下单，否则返回 403。

#### 四个会让人写错代码的地方

0. **`order_remark` 必须每笔唯一** —— 它是底层的幂等键。重复的 remark 下，第二笔
   单照样报到柜台，但 `submit_order()` 返回的是**第一笔**的 `order_id`。实测同一
   remark 连下两单，两次都返回 `2214`，而 `2214`、`2215` 同时挂在盘口 —— 撤掉
   2214 以为平了，2215 带着一个你从没见过的编号继续挂着。

```python
# 放个每笔不同的值进去；它会原样回填到委托和成交里，正好用来追踪信号
order_remark = f"{signal_id}|{int(time.time() * 1000)}"
```

1. **`direction` 在查询结果里恒为 48**，买单卖单都一样。它是持仓方向，不是这笔
   委托的买卖。判买卖请用 `side`（`"BUY"` / `"SELL"`）或 `order_type`（23 / 24）。
   下单请求里的 `direction`（23/24）才是买卖 —— 同名不同义。
2. **`strategy_id` 传不到柜台**。委托和成交回来的 `strategy_name` 固定是大 QMT
   侧的策略名（`BIGQMT_GATE`）。要把委托关联回自己的信号，用 `order_remark`，
   它能原样回填。
3. **拿到 `order_id` 不等于柜台受理了**。形如 `xt1090522129` 的返回值是 QMT 本地
   的 passorder 序号，意味着没进柜台（废单，或者压根不出现在委托列表里）。真实
   合同编号是 `892` 这样的。对结果敏感的策略，提交后查一次 `get_orders()` 确认。

```python
result = await client.submit_order(order)
if str(result.order_id).startswith("xt"):
    logger.error("委托未被柜台受理: %s", result.order_id)
```

4. **撤单看 `status`，不要看 `result_code`**。服务端已经替你回查确认过了，
   `status` 是委托的真实状态（`cancelled` / `pending_cancel` / `not_cancelled` /
   `unknown`）。`result_code=0` 只表示指令被受理 —— 对已撤的委托再撤一次同样回 0。
   撤不掉的情况（已成交、编号不存在）会抛 `RuntimeError`（服务端 404）。

### 3.4 板块与合约

```python
# 所有板块
sectors = await client.get_sectors()

# 板块成分股
stocks = await client.get_sector_stocks("沪深A股")

# 合约详情
instrument = await client.get_instrument_info("600000.SH")
print(f"涨停价: {instrument.get('UpStopPrice')}")
```

### 3.5 扩展数据

```python
# 分红送转
dividends = await client.get_dividends("600000.SH")
```

### 3.6 WebSocket 事件监听

```python
async def listen_events():
    # 设置回调
    client.on_order_update = lambda data: print(f"订单更新: {data}")
    client.on_trade_report = lambda data: print(f"成交回报: {data}")

    # 启动监听（无限等待，Ctrl+C 终止）
    await client.listen_events()

asyncio.run(listen_events())
```

事件类型：

| 类型 | 触发时机 | 对应回调 |
|:---|:---|:---|
| `ORDER_UPDATE` | 委托状态变化（已报/已撤/已成/废单） | `on_order_update` |
| `TRADE_REPORT` | 成交回报 | `on_trade_report` |
| `ORDER_ERROR` | 柜台拒单 | `on_order_error` |
| `CANCEL_ERROR` | 撤单被拒 | `on_cancel_error` |
| `ERROR` | 桥不可达等服务级异常 | `on_error` |
| `INFO` | 重连成功等提示 | `on_event` |
| `ASSET_UPDATE` | 资金变动（心跳轮询，最多滞后一个心跳周期） | `on_event` |

没有专用回调的事件会走 `on_event` catch-all；两个都没设时，错误类事件会打
WARNING 日志，不会被无声丢掉。

实测时序：下单后 `ORDER_UPDATE`(50 已报) **早于 HTTP 响应到达**，成交时依次收到
`ORDER_UPDATE`(56 已成) 和 `TRADE_REPORT`。所以按 `order_id` 关联事件的代码要能
处理「事件比 `submit_order()` 的返回值先到」。

---

## 4. 数据模型

### OrderRequest（下单请求）

| 字段 | 类型 | 说明 |
|------|------|------|
| `stock_code` | str | 股票代码，如 `"600000.SH"` |
| `volume` | int | 委托数量 |
| `price` | float | 委托价格（0=市价） |
| `direction` | Direction | `BUY=23`(买入), `SELL=24`(卖出) |
| `strategy_id` | str | 策略ID（可选，默认 "default"） |
| `order_remark` | str | 备注（可选） |

### AssetResponse（资产信息）

| 字段 | 类型 | 说明 |
|------|------|------|
| `cash` | float | 可用资金 |
| `market_value` | float | 持仓市值 |
| `total_asset` | float | 总资产 |

### Position（持仓）

| 字段 | 类型 | 说明 |
|------|------|------|
| `stock_code` | str | 股票代码 |
| `volume` | int | 持仓数量 |
| `can_use_volume` | int | 可用数量 |
| `open_price` | float | 开仓均价 |
| `market_value` | float | 持仓市值 |

---

## 5. 最佳实践

### 5.1 错误处理

```python
try:
    result = await client.submit_order(order)
    print(f"下单成功: {result.order_id}")
except aiohttp.ClientError as e:
    print(f"网络错误: {e}")
except RuntimeError as e:
    print(f"业务错误: {e}")
```

### 5.2 批量并发查询

```python
# 并发查询多个接口
assets, positions, sectors = await asyncio.gather(
    client.get_assets(),
    client.get_positions(),
    client.get_sectors(),
)

# 批量行情（单次请求多只股票）
data = await client.get_market_data_batch(
    stock_list=["600000.SH", "600036.SH", "601318.SH"],
    period="1d",
    count=10
)
```

### 5.3 配置管理

```python
import os
from qmt_bridge import QMTClientConfig

def get_client_config():
    return QMTClientConfig(
        host=os.getenv("QMT_HOST", "127.0.0.1"),
        port=int(os.getenv("QMT_PORT", "8001")),
        timeout=int(os.getenv("QMT_TIMEOUT", "60")),
        max_retries=int(os.getenv("QMT_MAX_RETRIES", "3")),
    )
```

### 5.4 大量数据分批处理

```python
async def get_all_stocks_data(stock_list, batch_size=50):
    results = []
    for i in range(0, len(stock_list), batch_size):
        batch = stock_list[i:i+batch_size]
        data = await client.get_market_data_batch(
            stock_list=batch, period="1d", count=1
        )
        results.append(data)
        await asyncio.sleep(0.1)  # 避免过载
    return results
```

### 5.5 JSON 序列化

Pydantic v2 模型不能直接 `json.dumps()`，需要先 `.model_dump()`：

```python
import json

assets = await client.get_assets()
# 正确
print(json.dumps(assets.model_dump(), indent=2, ensure_ascii=False))

# 错误：会报 TypeError
# print(json.dumps(assets))
```

### 5.6 通用行情查询与长历史

qmt_gate是公共基础服务。Policy、ETF、研究和回测使用同一行情合同；不按用途划定不同历史能力。当天、10根、半年只是某次调用或验收范围，不是服务的固定业务限制。

- 日期、周期、复权、`count`及`fill_data`保持调用方语义，不擅自加一根或推算更早起点。
- `subscribe=None`表示省略、沿用原生默认；`True/False`明确传到底层。批量历史读取建议显式`False`，避免建立原生常驻行情订阅。
- 当前适配识别已有API的九个周期，以及`none/front/back/front_ratio/back_ratio`五种复权。未知周期明确拒绝，防止底层静默退化成日线。
- `count=-1`须明确起止；10年、15年等完整区间由外部适配自动拆成原生可接受的小页，再按原生时间标签合并。重叠数据不一致时失败，不静默选择某一版本。
- 分页不证明数据完整。上市前、停牌、缺缓存和权限问题仍需分别核实；原生空结果、零量额以及等差复权可能出现的负值原样保留，不替换成其他价格。

`BarReadLimits`配置单次工作量：最大证券数、正count、每小页跨度、计划请求数和整个逻辑请求的累计行数。默认值匹配当前部署core的能力，可以收紧；提高预算不能越过当前桥的真实上限，也不会扩大券商数据权限。`count=-1`的返回数量不受原生正count5000上限约束，而受独立的累计行数预算保护。

只读是一项权限，不是另一种数据产品。下面使用同一公共服务类；调用前须显式选择已验证的0.65客户端源码，不要覆盖旧服务依赖。

```python
import os
from functools import partial
from qmt_bridge.bar_queries import BarReadLimits
from qmt_bridge.core_provider import create_core_provider
from qmt_bridge.app.services.qmt_handler import QMTService

factory = partial(
    create_core_provider,
    pipe_name=os.environ["QMT_CORE_PIPE_NAME"],
    read_only=True,
    query_limits=BarReadLimits(max_requests=128, max_response_rows=100000),
)
service = QMTService.for_core_readonly(
    provider_factory=factory, account_id=os.environ["QMT_ACCOUNT_ID"]
)
try:
    service.start()
    bars = service.get_market_data(
        "600036.SH", period="1d", count=-1,
        start_time="20110101", end_time="20251231",
        dividend_type="back_ratio", fill_data=False,
        subscribe=False, download=False,
    )
finally:
    service.stop()
```

HTTP/SDK的`get_kline`、`get_market_data_batch`同样支持可选`subscribe`，不改变旧的缺省请求形状。默认常驻HTTP尚未自动切换到上述实例，隔离路由接线验证不等于运行服务已经迁移。短期兼容参数`research_readonly`仅是`read_only`权限别名，不再改变任何查询范围。

数据准备与读取分开。当前无key管道读取实例不支持`download=True`，会明确拒绝；不会在读取中隐式下载或修补缺数。全范围分红等后端尚缺的能力也明确报告，不能因为通用接口设计而声称原生已经支持。

R5因子价格使用原生`back_ratio`，成交估值使用`none`，这是R5自身的价格选择；公共服务不替调用方选口径。当前供应商复权快照也不等于历史时点可见版本。完整R5抓取器的数据准备、全历史分红和上市资料流程仍须独立适配。
