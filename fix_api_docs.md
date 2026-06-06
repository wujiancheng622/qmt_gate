# API文档修复清单

## 需要修复的4处文档错误

### 1. sector_stocks 参数名错误

**位置**: docs/api/reference.md 第120行附近

**当前(错误)**:
```markdown
- **GET** `/sector_stocks`（完整路径 `/api/v1/sector_stocks`）
  - Query 参数：
    - `sector`: 字符串，板块名称
```

**应改为(正确)**:
```markdown
- **GET** `/sector_stocks`（完整路径 `/api/v1/sector_stocks`）
  - Query 参数：
    - `sector_name`: 字符串，必须为 `/sectors` 返回结果中的板块名称之一
```

**代码依据**: src/qmt_bridge/app/routers/api.py:112
```python
async def get_sector_stocks(sector_name: str):
```

---

### 2. calendar 参数描述错误

**位置**: docs/api/reference.md 第175行附近

**当前(错误)**:
```markdown
### Trading Calendar
- **GET** `/calendar`
- **Query Params**: `market` (e.g. "SH", "SZ"), `start_time`, `end_time`
```

**需要明确标注必须参数**:
```markdown
### Trading Calendar
- **GET** `/calendar`
- **Query Params**: 
  - `market` (必须): 市场代码，例如 "SH" (上交所) 或 "SZ" (深交所)
  - `start_time` (可选): 开始日期，格式 "YYYYMMDD"，例如 "20240101"
  - `end_time` (可选): 结束日期，格式 "YYYYMMDD"，例如 "20241231"
- **示例**: `GET /calendar?market=SH&start_time=20240101&end_time=20241231`
```

**代码依据**: src/qmt_bridge/app/routers/api.py:165
```python
async def get_trading_calendar(market: str, start_time: str = "", end_time: str = ""):
```

---

### 3. market_data/batch Body Schema错误

**位置**: docs/api/reference.md 第185-200行

**当前(错误)**:
```json
{
  "requests": [
    {"stock_code": "600000.SH", "period": "1m", "count": 2}
  ]
}
```

**应改为(正确)**:
```json
{
  "stock_list": ["600000.SH", "000001.SZ"],
  "field_list": ["time", "open", "high", "low", "close", "volume"],
  "period": "1d",
  "count": 10,
  "start_time": "20240101",
  "end_time": "20241231",
  "dividend_type": "front",
  "fill_data": true
}
```

**完整参数说明**:
| 字段 | 类型 | 必须 | 默认值 | 说明 |
|:---|:---|:---|:---|:---|
| `stock_list` | list[str] | ✅ | - | 股票代码列表 |
| `field_list` | list[str] | ❌ | null | 字段列表，不指定则返回全部字段 |
| `period` | str | ❌ | "1d" | K线周期: "1m", "5m", "1d" |
| `count` | int | ❌ | -1 | 返回条数，-1表示全部 |
| `start_time` | str | ❌ | "" | 开始时间 YYYYMMDD |
| `end_time` | str | ❌ | "" | 结束时间 YYYYMMDD |
| `dividend_type` | str | ❌ | "front" | 复权类型 |
| `fill_data` | bool | ❌ | true | 是否填充缺失数据 |

**代码依据**: src/qmt_bridge/app/routers/api.py:196-203
```python
class BatchMarketDataRequest(BaseModel):
    stock_list: list[str]
    field_list: list[str] = None
    period: str = "1d"
    start_time: str = ""
    end_time: str = ""
    count: int = -1
    dividend_type: str = "front"
    fill_data: bool = True
```

---

### 4. subscribe/whole_quote Body格式混乱

**位置**: docs/api/reference.md 第235-238行

**当前(混乱)**:
```markdown
- **Body**: `["SH", "SZ"]` (array form)
- **Alternative Body (if enabled)**: `{ "market_list": ["SH", "SZ"] }`
```

**应统一为(正确)**:
```markdown
- **Body**: 
  ```json
  {
    "market_list": ["SH", "SZ"]
  }
  ```
- **参数说明**:
  - `market_list`: 字符串数组，市场代码列表，例如 ["SH", "SZ", "SHF"]

- **示例请求**:
  ```bash
  curl -X POST http://192.168.122.132:8001/api/v1/subscribe/whole_quote \
    -H "Content-Type: application/json" \
    -d '{"market_list": ["SH", "SZ"]}'
  ```
```

**代码依据**: src/qmt_bridge/app/routers/api.py:186-193
```python
class WholeQuoteRequest(BaseModel):
    market_list: list[str]

@router.post("/subscribe/whole_quote")
async def subscribe_whole_quote(request: WholeQuoteRequest):
    await _call_api(qmt_service.subscribe_whole_quote, request.market_list)
    return {"status": "subscribed", "markets": request.market_list}
```

---

## 测试验证

修复后用以下命令验证:

```bash
# 1. sector_stocks (修复后应成功)
curl "http://192.168.122.132:8001/api/v1/sector_stocks?sector_name=%E6%B2%AA%E6%B7%B1A%E8%82%A1"

# 2. calendar (修复后文档描述正确)
curl "http://192.168.122.132:8001/api/v1/calendar?market=SH&start_time=20241201&end_time=20241231"

# 3. market_data/batch (修复后应成功)
curl -X POST http://192.168.122.132:8001/api/v1/market_data/batch \
  -H "Content-Type: application/json" \
  -d '{
    "stock_list": ["600000.SH", "600036.SH"],
    "field_list": ["time", "open", "close"],
    "period": "1d",
    "count": 5
  }'

# 4. subscribe/whole_quote (修复后应成功)
curl -X POST http://192.168.122.132:8001/api/v1/subscribe/whole_quote \
  -H "Content-Type: application/json" \
  -d '{"market_list": ["SH", "SZ"]}'
```

---

## 预期结果

全部4个接口应返回 `200 OK` 而不是 `422 Unprocessable Entity`
