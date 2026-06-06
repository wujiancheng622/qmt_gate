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

### 撤单 (Cancel Order)
- **DELETE** `/orders/{order_id}` ⭐ **已修复** - 使用RESTful DELETE方法
- **SDK 方法**: `client.cancel_order(order_id: str)`
- **Path Param**: `order_id` - 委托单号（字符串）
- **返回**: 成功时返回 `{"status": "cancelled", "order_id": "xxx", "result_code": 0}`
- **错误**: 404 如果订单不存在或无法撤销

### 查询委托 (Query Orders)
- **GET** `/orders`
- **SDK 方法**: `client.get_orders(cancelable_only: bool)`
- **Query Params**: `cancelable_only` (bool, default=False)

### 查询成交 (Query Trades)
- **GET** `/trades`
- **SDK 方法**: `client.get_trades()`

### 查询资产 (Query Assets)
- **GET** `/assets`
- **SDK 方法**: `client.get_assets()`

**响应字段 (AssetResponse)**:
- `account_id`: 账号ID
- `total_asset`: 总资产
- `cash`: 可用资金
- `market_value`: 持仓市值

### 查询持仓 (Query Positions)
- **GET** `/positions`
- **SDK 方法**: `client.get_positions()`

---

## 2. 扩展交易接口 (Extended Trading)

### 融资融券详情 (Credit/Margin Detail)
- **GET** `/credit_detail`
- **SDK 方法**: `client.get_credit_detail()`

### 新股申购额度 (Purchase Limit)
- **GET** `/purchase_limit`
- **SDK 方法**: `client.get_new_purchase_limit()`

### IPO 信息 (IPO Data)
- **GET** `/ipo_data`
- **SDK 方法**: `client.get_ipo_data()`

---

## 3. 行情数据 (Market Data)

### 历史 K 线 (Historical K-Line)
- **GET** `/market_data` ⭐ **已优化** - 自动下载分钟数据
- **SDK 方法**: `client.get_kline(...)`
- **Query Params**:
  - `stock_code`: e.g. "600000.SH"
  - `period`: "1d", "1m", "5m" ⭐ **分钟级数据会自动下载**
  - `count`: 条数 (默认 100)
  - `start_time`, `end_time`: "YYYYMMDD"
  - `dividend_type`: "front" (前复权), "back" (后复权), "none" (不复权)
  - `download`: bool (可选，默认False，分钟级自动启用)
- **注意**: 
  - 首次请求分钟K线时会自动下载历史数据，可能需要1-3秒
  - 建议先调用 `POST /data/download` 预下载数据

### 实时快照 (Real-time Tick)
- **GET** `/tick`
- **SDK 方法**: `client.get_tick(code: str)`

### 板块数据 (Sector Data)

- **GET** `/sectors`（完整路径 `/api/v1/sectors`）  
  - 功能：获取板块名称列表（如「上证A股」「上证50」等）  
  - SDK 方法：`client.get_sectors()`

- **GET** `/sector_stocks`（完整路径 `/api/v1/sector_stocks`） ⭐ **已修复**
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
| 值 | 常量名 | 说明 |
|:---|:---|:---|
| 23 | `Direction.BUY` | 买入 |
| 24 | `Direction.SELL` | 卖出 |

### 订单状态 (OrderStatus)
| 值 | 说明 |
|:---|:---|
| `SUBMITTED` | 已提交 |
| `FILLED` | 全部成交 |
| `PARTIALLY_FILLED` | 部成 |
| `CANCELLED` | 已撤单 |
| `REJECTED` | 已拒绝 |
| `UNKNOWN` | 未知 |

---

## 4. Extended Market Data (New)

### Financial Reports
- **GET** `/financial`
- **Query Params**: `stock_code`
- Returns financial report data (EPS, Net Profit, etc.)

### Trading Calendar
- **GET** `/calendar`
- **Query Params**: 
  - `market` (必须): 市场代码，"SH" (上交所) 或 "SZ" (深交所)
  - `start_time` (可选): 开始日期，格式 "YYYYMMDD"，例如 "20240101"
  - `end_time` (可选): 结束日期，格式 "YYYYMMDD"，例如 "20241231"
- **示例**: `GET /calendar?market=SH&start_time=20240101&end_time=20241231`
- **Notes**: Returns trading dates. If SDK is incompatible, returns empty list with warning log (no longer 501).

### Dividend Factors
- **GET** `/dividends`
- **Query Params**: `stock_code`
- **Returns**: XR/XD factors.

### Batch Market Data
- **POST** `/market_data/batch` ⭐ **已修复** - DataFrame处理优化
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

### Level 2 Quote ⭐ **权限要求说明**
- **GET** `/l2/quote`
- **Query Params**: `stock_code`
- **Returns**: 
  - Level 2 high-frequency quote data (requires L2 permission)
  - 如果无权限，返回：`{"error": "Stock code invalid or L2 data not available. Requires Level 2 market data subscription."}`
- **相关接口**:
  - **GET** `/l2/order` - L2委托队列
  - **GET** `/l2/transaction` - L2逐笔成交
- **权限说明**: 
  - L2数据需要向券商申请Level 2行情权限
  - 通常需要单独付费订阅
  - 测试环境可能无权限，会返回友好错误提示而不是500错误

### Credit Liability
- **GET** `/credit/liability`
- **Returns**: Credit liability information (returns empty list if unsupported/mock).

### Credit Compacts
- **GET** `/credit/compacts`
- **Returns**: Credit contracts (returns empty list if unsupported/mock).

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
  curl -X POST http://192.168.122.132:8001/api/v1/subscribe/whole_quote \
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
- **401 Unauthorized**: Authentication required (if enabled)
- **403 Forbidden**: Permission denied
- **404 Not Found**: Resource not found
- **409 Conflict**: Business conflict (e.g., order state invalid for cancel)
- **422 Unprocessable Entity**: Body schema validation failed
- **429 Too Many Requests**: Rate limit exceeded
- **500 Internal Server Error**: Server-side error
- **501 Not Implemented**: Function not supported by current QMT client

Response format (recommended):
```
{
  "data": <payload>,
  "trace_id": "<uuid>"
}
```
On error:
```
{
  "error": { "code": 501, "message": "trading calendar not supported by current QMT client" },
  "trace_id": "<uuid>"
}
```
