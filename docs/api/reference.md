# QMT Bridge API 总览

本页是 QMT Bridge 的接口总览入口，面向**本地策略/服务调用方**。

- 服务入口：`http://<VM_IP>:8001/api/v1`
- WebSocket：`ws://<VM_IP>:8001/api/v1/ws/events`
- 认证：当前为内网信任模式，无认证。请保证仅在受控私有网络中使用。

> 说明：下文所有以`/xxx`形式给出的路径，均为**相对于`/api/v1`的相对路径**。  
> 例如：`/sectors` 实际完整路径为 `http://<VM_IP>:8001/api/v1/sectors`。

---

## 1. 交易接口 (Trading)

### 下单 (Submit Order)
- **POST** `/orders`
- **SDK 方法**: `client.submit_order(order: OrderRequest)`

**请求参数 (OrderRequest)**:
| 字段 | 类型 | 说明 | 示例 |
|:---|:---|:---|:---|
| `stock_code` | str | 证券代码 | `600000.SH` |
| `volume` | int | 委托数量 | `100` |
| `price` | float | 委托价格 (0=市价) | `10.5` |
| `direction` | int | 交易方向 | `23` (买入), `24` (卖出) |
| `strategy_id` | str | 策略ID (可选) | `algo_1` |
| `order_remark` | str | 备注 (可选) | `signal_01` |

**示例**:
```python
from qmt_bridge import OrderRequest, Direction

order = OrderRequest(
    stock_code="600000.SH",
    volume=100,
    price=10.5,
    direction=Direction.BUY  # 23
)
res = await client.submit_order(order)
print(res.order_id)
```

> **下单成功不等于柜台受理。** `order_id` 是券商的合同编号（如 `892`）。若返回值
> 形如 `xt1090522129`，那是 QMT 本地的 passorder 序号，意味着柜台没有接单 ——
> 实测中这类委托要么是废单（`order_status=57`），要么根本不出现在委托列表里
> （模拟账号下的港股通即如此）。服务端会为此打一条 WARNING 日志。
> 对下单结果敏感的策略，提交后应查一次 `/orders` 确认。

### 撤单 (Cancel Order)
- **DELETE** `/orders/{order_id}` - 使用RESTful DELETE方法
- **SDK 方法**: `client.cancel_order(order_id: str)`
- **Path Param**: `order_id` - 委托单号（字符串）
- **返回**: 成功时返回 `{"status": "cancelled", "order_id": "xxx", "result_code": 0}`
- **错误**: 422 如果 `order_id` 为空；404 如果订单不存在或无法撤销

> `order_id` **不保证是数字**，请当字符串原样回传，不要转 int。A 股的合同编号是
> `892` 这样的数字，港股通回来的是 `xt1090521403`。

### 查询委托 (Query Orders)
- **GET** `/orders`
- **SDK 方法**: `client.get_orders(cancelable_only: bool)`
- **Query Params**: `cancelable_only` (bool, default=False)

**响应字段**:
| 字段 | 类型 | 说明 |
|:---|:---|:---|
| `order_id` | str | 合同编号，撤单时原样回传 |
| `stock_code` | str | 证券代码 |
| `order_status` | int | 50 已报 / 54 已撤 / 56 已成 / 57 废单 |
| `side` | str | **判买卖用这个**：`BUY` / `SELL` / `UNKNOWN` |
| `order_type` | int | 23 买 / 24 卖 |
| `direction` | int | 持仓方向，股票账户上**恒为 48**，不表示买卖 |
| `offset_flag` | int | 48 开仓 / 49 平仓 |
| `order_volume` / `traded_volume` | int | 委托量 / 已成量 |
| `price` | float | 委托价（市价单会显示保护限价） |
| `strategy_name` | str | 见下方说明，**不是**你传的 `strategy_id` |
| `order_remark` | str | 你传的备注，原样回来 |
| `order_time` | int | Unix 秒 |

> ⚠️ **`direction` 会骗人**。下单请求里 `direction` 用 23/24，而查询结果里的
> `direction` 是持仓方向，买单卖单**都是 48**。照着它写判断会把所有卖单当成买单。
> 请用 `side`（或 `order_type`）。

> ⚠️ **`strategy_name` 不是 `strategy_id`**。你在 `OrderRequest.strategy_id` 里传的
> 值到不了柜台，回来的固定是大 QMT 侧的策略名（`BIGQMT_GATE`）。需要把委托关联回
> 自己的信号，请用 `order_remark` —— 实测可以原样回填。

### 查询成交 (Query Trades)
- **GET** `/trades`
- **SDK 方法**: `client.get_trades()`

字段与委托类似，另有 `traded_price` / `traded_volume` / `traded_amount` /
`traded_time`（Unix 秒）。`side`、`direction`、`strategy_name` 的说明同上。

### 查询资产 (Query Assets)
- **GET** `/assets`
- **SDK 方法**: `client.get_assets()`

**响应字段 (AssetResponse)**:
- `total_asset`: 总资产
- `cash`: 可用资金
- `market_value`: 持仓市值

> **不要假设 `total_asset == cash + market_value`。** 实测两者稳定相差一万余元
> （2026-09-07 为 11,545.46，且随行情变动）。`market_value` 与 `/positions` 各项
> 市值之和精确相等，差额来自 QMT 自己的总资产口径。要做资金校验请以
> `cash + market_value` 为准，或直接用 `total_asset`，但不要两者互推。

### 查询持仓 (Query Positions)
- **GET** `/positions`
- **SDK 方法**: `client.get_positions()`

---

## 2. 行情数据 (Market Data)

### 历史 K 线 (Historical K-Line)
- **GET** `/market_data` - 自动下载分钟数据
- **SDK 方法**: `client.get_kline(...)`
- **Query Params**:
  - `stock_code`: e.g. "600000.SH"
  - `period`: "1d", "1m", "5m"（分钟级数据会自动下载）
  - `count`: 条数 (默认 -1，即全部)
  - `start_time`, `end_time`: "YYYYMMDD"
  - `dividend_type`: "front" (前复权), "back" (后复权), "none" (不复权)
  - `download`: bool (可选，默认False，分钟级自动启用)
  - `fill_data`: bool（默认 True；真实未填充行情显式传 False）
- **响应**: `stock_code`, `bars`, `dividend_type`, `fill_data`。Bar 新增 `preClose`、`suspendFlag`；缺失成交量/成交额不会补成 0。
- **注意**: 
  - 首次请求分钟K线时会自动下载历史数据，可能需要1-3秒
  - 建议先调用 `POST /data/download` 预下载数据

### 历史交易日

- **GET** `/trading_dates?market=SH&start_time=20180101&end_time=20260904`
- **SDK**: `client.get_trading_dates(market, start_time, end_time)`
- 调用原生 `xtdata.get_trading_dates`，按 Asia/Shanghai 转成 YYYYMMDD，返回 `calendar` 列表及 `historical_only=true`。
- 只查询历史，不调用节假日下载、不推算未来。未来日历继续使用 `/trading_calendar`；底层不支持时明确返回 503。

### 实时快照 (Real-time Tick)
- **GET** `/tick`
- **SDK 方法**: `client.get_tick(code: str)`

### 板块数据 (Sector Data)

- **GET** `/sectors`（完整路径 `/api/v1/sectors`）  
  - 功能：获取板块名称列表（如「上证A股」「上证50」等）  
  - SDK 方法：`client.get_sectors()`

- **GET** `/sector_stocks`（完整路径 `/api/v1/sector_stocks`）
  - 功能：获取**某个板块的成分股列表**  
  - Query 参数：
    - `sector_name` (必须): 字符串，必须为 `/sectors` 返回结果中的板块名称之一，例如 `"上证50"`  
    - **⚠️ 重要**: 中文板块名称需要URL编码（如 `上证A股` → `%E4%B8%8A%E8%AF%81A%E8%82%A1`）
  - SDK 方法：`client.get_sector_stocks(sector_name: str)` （SDK会自动编码）
  - 推荐调用流程：
    1. 先调用 `get_sectors()`，从返回数组中选取一个板块名称；
    2. 将该名称作为 `sector_name` 传入 `get_sector_stocks(sector_name=...)`。
  - 示例：
    ```python
    # Python自动编码
    stocks = await client.get_sector_stocks("上证A股")
    
    # curl需要手动编码
    # curl "http://IP:8001/api/v1/sector_stocks?sector_name=%E4%B8%8A%E8%AF%81A%E8%82%A1"
    ```

- **GET** `/instrument`（完整路径 `/api/v1/instrument`）  
  - 功能：获取**单只标的的合约/证券详情**  
  - Query 参数：
    - `stock_code`: 证券代码，例如 `"600000.SH"`  
  - SDK 方法：`client.get_instrument_info(stock_code: str)`


---

## 附录：枚举常量表

### 交易方向 (Direction)

**下单时**（`OrderRequest.direction`）：

| 值 | 常量名 | 说明 |
|:---|:---|:---|
| 23 | `Direction.BUY` | 买入 |
| 24 | `Direction.SELL` | 卖出 |

**查询结果里**，同名字段是另一回事 —— 见 `/orders` 一节。对照关系：

| 查询字段 | 买单 | 卖单 | 能否用来判买卖 |
|:---|:---|:---|:---|
| `side` | `"BUY"` | `"SELL"` | ✅ 推荐 |
| `order_type` | 23 | 24 | ✅ |
| `offset_flag` | 48 (开仓) | 49 (平仓) | ✅ |
| `direction` | 48 | **48** | ❌ 恒为 48 |

### 订单状态 (order_status)

`/orders` 返回的 `order_status` 是**数字**，不是字符串。取值：

| 值 | 常量名 | 说明 |
|:---|:---|:---|
| 48 | `ORDER_UNREPORTED` | 未报 |
| 49 | `ORDER_WAIT_REPORTING` | 待报 |
| 50 | `ORDER_REPORTED` | 已报 |
| 51 | `ORDER_REPORTED_CANCEL` | 已报待撤 |
| 52 | `ORDER_PARTSUCC_CANCEL` | 部成待撤 |
| 53 | `ORDER_PART_CANCEL` | 部撤 |
| 54 | `ORDER_CANCELED` | 已撤 |
| 55 | `ORDER_PART_SUCC` | 部成 |
| 56 | `ORDER_SUCCEEDED` | 已成 |
| 57 | `ORDER_JUNK` | **废单** |
| 255 | `ORDER_UNKNOWN` | 未知 |

> `schemas.models.OrderStatus` 里那组字符串（`SUBMITTED` / `FILLED` …）是桥接层
> 早期设计的抽象状态名，**接口并不返回它**。请按上表的数字判断。

---

## 3. 扩展行情数据 (Extended Data)

### 财务数据 (Financial Reports)
- **GET** `/financial`
- **Query Params**: `stock_code`
- Returns financial report data (Balance, Income, CashFlow tables)

### 分红送转因子 (Dividend Factors)
- **GET** `/dividends`
- **Query Params**: `stock_code`
- **Returns**: XR/XD factors

### 批量行情 (Batch Market Data)
- **POST** `/market_data/batch`
- **Body参数说明**:
  - `stock_list` (必须): 股票代码列表，例如 `["600000.SH", "000001.SZ"]`
  - `field_list` (可选): 字段列表，例如 `["time", "open", "close"]`，不指定则返回所有字段
  - `period` (可选): K线周期，默认 "1d"，可选 "1m", "5m", "1d"
  - `count` (可选): 返回条数，默认 -1 (全部)
  - `start_time` (可选): 开始时间 "YYYYMMDD"
  - `end_time` (可选): 结束时间 "YYYYMMDD"
  - `dividend_type` (可选): 复权类型，默认 "front"
  - `fill_data` (可选): 是否填充缺失数据，默认 true
- **Body示例**:
  ```json
  {
    "stock_list": ["600000.SH", "000001.SZ"],
    "field_list": ["time", "open", "high", "low", "close", "volume"],  
    "period": "1d",
    "count": 10,
    "start_time": "20230101",
    "end_time": "20231231",
    "dividend_type": "front",
    "fill_data": true
  }
  ```
- **Returns**: 
  ```json
  {
    "600000.SH": [
      {"time": 1765296000000, "open": 11.32, "close": 11.28, ...},
      ...
    ],
    "000001.SZ": [...]
  }
  ```
- **Note**: 使用正确的DataFrame索引方式，确保返回非空数据

### Full Market Subscription
- **POST** `/subscribe/whole_quote`
- **Body**: 
  ```json
  {
    "market_list": ["SH", "SZ"]
  }
  ```
- **参数说明**:
  - `market_list` (必须): 市场代码列表，例如 `["SH", "SZ", "SHF"]`
- **示例**:
  ```bash
  curl -X POST http://127.0.0.1:8001/api/v1/subscribe/whole_quote \
    -H "Content-Type: application/json" \
    -d '{"market_list": ["SH", "SZ"]}'
  ```
- Subscribes to full market tick stream (requires special permission/license). If body schema mismatch, server returns `422 Unprocessable Entity`.

---

## 5. WebSocket Events

- **URL**: `ws://<VM_IP>:8001/api/v1/ws/events`
- **Events**:
  - `ORDER_UPDATE`: Order status changes (Submitted -> Filled/Cancelled)
  - `TRADE_REPORT`: Trade execution details

---

## 6. Error Codes and Response Standards

- **200 OK**: Successful request
- **400 Bad Request**: Parameter error (missing or invalid)
- **403 Forbidden**: Permission denied
- **404 Not Found**: Resource not found
- **422 Unprocessable Entity**: Body schema validation failed
- **429 Too Many Requests**: Rate limit exceeded
- **500 Internal Server Error**: Server-side error
- **501 Not Implemented**: Function not supported by current QMT client

Response format：
- 成功时直接返回数据体（无外层包装）
- `trace_id` 通过响应头 `X-Trace-Id` 返回，不在响应体中
- 错误时返回 `{"detail": "错误描述"}`
