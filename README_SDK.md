# QMT Data Bridge Python SDK

QMT数据桥接客户端SDK - 用于连接QMT Bridge服务的Python客户端库，支持交易、行情数据获取。

## 特性

- ✅ **异步设计**: 基于asyncio/aiohttp，高性能并发
- ✅ **自动重试**: 网络故障自动重试，指数退避
- ✅ **类型安全**: 完整的类型注解和Pydantic数据验证
- ✅ **全面功能**: 支持交易、行情、L2数据、WebSocket事件流
- ✅ **生产就绪**: v2.1.0企业级稳定性（超时控制、并发限流）

## 安装

### 从PyPI安装（推荐）
```bash
pip install qmt-data-bridge
```

### 从源码安装
```bash
git clone https://github.com/your-org/QMT-bridge.git
cd QMT-bridge
pip install -e .
```

## 快速开始

### 1. 基础配置

```python
import asyncio
from qmt_bridge import QMTClient, QMTClientConfig

# 配置客户端
config = QMTClientConfig(
    host="192.168.122.132",  # QMT Bridge服务地址
    port=8001,                # 服务端口
    timeout=60,               # 请求超时（秒）
    max_retries=3,            # 最大重试次数
    retry_delay=1.0           # 重试延迟（秒）
)

client = QMTClient(config)
```

### 2. 查询账户资产

```python
async def get_account_info():
    # 获取资金信息
    assets = await client.get_assets()
    print(f"可用资金: ¥{assets.cash:,.2f}")
    print(f"持仓市值: ¥{assets.market_value:,.2f}")
    
    # 获取持仓
    positions = await client.get_positions()
    for pos in positions:
        print(f"{pos.stock_code}: {pos.volume}股, 市值¥{pos.market_value:,.2f}")

asyncio.run(get_account_info())
```

### 3. 下单交易

```python
from qmt_bridge import OrderRequest, Direction

async def place_order():
    # 创建订单
    order = OrderRequest(
        stock_code="600000.SH",
        volume=100,
        price=10.5,
        direction=Direction.BUY,  # 23=买入, 24=卖出
        strategy_id="algo_1",
        order_remark="测试订单"
    )
    
    # 提交订单
    result = await client.submit_order(order)
    print(f"订单ID: {result.order_id}")
    
    # 查询订单
    orders = await client.get_orders(cancelable_only=False)
    for o in orders:
        print(f"订单 {o.order_id}: {o.stock_code}, 状态={o.order_status}")
    
    # 撤单
    await client.cancel_order(result.order_id)

asyncio.run(place_order())
```

### 4. 获取行情数据

```python
async def get_market_data():
    # 获取K线数据
    kline_1m = await client.get_kline(
        stock_code="600000.SH",
        period="1m",      # 1分钟K线
        count=10,         # 最近10条
        dividend_type="front"  # 前复权
    )
    print(f"获取到 {len(kline_1m['bars'])} 条1分钟K线")
    
    # 获取实时Tick
    tick = await client.get_tick("600000.SH")
    print(f"最新价: {tick['lastPrice']}, 涨跌幅: {tick['change']:.2%}")
    
    # 批量获取行情
    batch_data = await client.get_market_data_batch(
        stock_list=["600000.SH", "600036.SH"],
        period="1d",
        count=5
    )
    for code, bars in batch_data.items():
        print(f"{code}: {len(bars)} 条日K线")

asyncio.run(get_market_data())
```

### 5. 板块与成分股

```python
async def get_sector_data():
    # 获取所有板块
    sectors = await client.get_sectors()
    print(f"共有 {len(sectors)} 个板块")
    
    # 获取板块成分股
    stocks = await client.get_sector_stocks("沪深A股")
    print(f"沪深A股共有 {len(stocks)} 只股票")
    
    # 获取合约详情
    instrument = await client.get_instrument_info("600000.SH")
    print(f"涨停价: {instrument['UpStopPrice']}")
    print(f"跌停价: {instrument['DownStopPrice']}")

asyncio.run(get_sector_data())
```

### 6. WebSocket实时事件

```python
async def listen_events():
    # 设置事件回调
    client.on_order_update = lambda data: print(f"订单更新: {data}")
    client.on_trade_report = lambda data: print(f"成交回报: {data}")
    
    # 启动事件监听
    await client.listen_events()

asyncio.run(listen_events())
```

## 完整API参考

### 账户与交易

| 方法 | 功能 | 返回 |
|:---|:---|:---|
| `get_assets()` | 查询资金 | `AssetResponse` |
| `get_positions()` | 查询持仓 | `List[Position]` |
| `get_orders(cancelable_only=False)` | 查询委托 | `List[Order]` |
| `get_trades()` | 查询成交 | `List[Trade]` |
| `submit_order(order: OrderRequest)` | 下单 | `OrderResponse` |
| `cancel_order(order_id: str)` | 撤单 | `Dict` |

### 行情数据

| 方法 | 功能 | 参数 |
|:---|:---|:---|
| `get_kline(stock_code, period, count, ...)` | 获取K线 | period: "1m"/"5m"/"1d" |
| `get_tick(stock_code)` | 获取实时Tick | - |
| `get_market_data_batch(stock_list, ...)` | 批量行情 | 支持多只股票 |
| `get_sectors()` | 获取板块列表 | - |
| `get_sector_stocks(sector_name)` | 获取成分股 | sector_name: 板块名 |
| `get_instrument_info(stock_code)` | 合约详情 | - |

### Level-2数据

| 方法 | 功能 | 需要权限 |
|:---|:---|:---|
| `get_l2_quote(stock_code)` | L2逐笔行情 | ✅ 需L2订阅 |
| `get_l2_order(stock_code)` | L2委托队列 | ✅ 需L2订阅 |
| `get_l2_transaction(stock_code)` | L2逐笔成交 | ✅ 需L2订阅 |

### 扩展功能

| 方法 | 功能 |
|:---|:---|
| `get_credit_detail()` | 融资融券详情 |
| `get_new_purchase_limit()` | 新股申购额度 |
| `get_ipo_data()` | IPO信息 |
| `get_financial(stock_code)` | 财务数据 |
| `get_trading_calendar(market, start_time, end_time)` | 交易日历 |
| `get_dividends(stock_code)` | 分红信息 |
| `subscribe_whole_quote(market_list)` | 全市场订阅 |

### WebSocket

| 方法 | 功能 |
|:---|:---|
| `listen_events()` | 监听订单/成交事件 |

**事件类型**:
- `ORDER_UPDATE`: 订单状态变化
- `TRADE_REPORT`: 成交回报

## 数据模型

### OrderRequest (下单请求)
```python
OrderRequest(
    stock_code: str,        # 股票代码，如 "600000.SH"
    volume: int,            # 数量
    price: float,           # 价格（0为市价）
    direction: int,         # 23=买入, 24=卖出
    strategy_id: str = "",  # 策略ID（可选）
    order_remark: str = ""  # 备注（可选）
)
```

### AssetResponse (资产信息)
```python
{
    "cash": float,         # 可用资金
    "market_value": float  # 持仓市值
}
```

### Position (持仓)
```python
{
    "account_id": str,      # 账户ID
    "stock_code": str,      # 股票代码
    "volume": int,          # 持仓数量
    "can_use_volume": int,  # 可用数量
    "open_price": float,    # 开仓均价
    "market_value": float   # 持仓市值
}
```

## 最佳实践

### 1. 使用上下文管理器（推荐）

虽然当前SDK不强制要求，但建议在实际项目中封装：

```python
class QMTSession:
    def __init__(self, config: QMTClientConfig):
        self.client = QMTClient(config)
    
    async def __aenter__(self):
        # 可以在这里添加连接验证
        return self.client
    
    async def __aexit__(self, *args):
        # 清理资源
        pass

async def main():
    config = QMTClientConfig(host="192.168.122.132")
    async with QMTSession(config) as client:
        assets = await client.get_assets()
        print(assets)
```

### 2. 错误处理

```python
async def safe_order():
    try:
        order = OrderRequest(
            stock_code="600000.SH",
            volume=100,
            price=10.5,
            direction=Direction.BUY
        )
        result = await client.submit_order(order)
        print(f"下单成功: {result.order_id}")
    
    except aiohttp.ClientError as e:
        print(f"网络错误: {e}")
    except RuntimeError as e:
        print(f"业务错误: {e}")
    except Exception as e:
        print(f"未知错误: {e}")
```

### 3. 批量操作

```python
async def batch_operations():
    # 并发查询多个接口
    tasks = [
        client.get_assets(),
        client.get_positions(),
        client.get_orders(),
    ]
    assets, positions, orders = await asyncio.gather(*tasks)
    
    # 批量获取行情
    stock_list = ["600000.SH", "600036.SH", "601318.SH"]
    market_data = await client.get_market_data_batch(
        stock_list=stock_list,
        period="1d",
        count=10
    )
```

### 4. 配置管理

```python
# config.py
import os
from qmt_bridge import QMTClientConfig

def get_client_config():
    return QMTClientConfig(
        host=os.getenv("QMT_HOST", "192.168.122.132"),
        port=int(os.getenv("QMT_PORT", "8001")),
        timeout=int(os.getenv("QMT_TIMEOUT", "60")),
        max_retries=int(os.getenv("QMT_MAX_RETRIES", "3")),
    )

# main.py
from qmt_bridge import QMTClient
from config import get_client_config

client = QMTClient(get_client_config())
```

## 常见问题

### Q1: 如何处理大量数据请求？
**A**: 使用批量接口和并发控制：
```python
# 分批处理
import asyncio

async def get_all_stocks_data(stock_list, batch_size=50):
    results = []
    for i in range(0, len(stock_list), batch_size):
        batch = stock_list[i:i+batch_size]
        data = await client.get_market_data_batch(
            stock_list=batch,
            period="1d",
            count=1
        )
        results.append(data)
        await asyncio.sleep(0.1)  # 避免过载
    return results
```

### Q2: WebSocket断线如何重连？
**A**: SDK已内置重试机制，但可以添加自定义逻辑：
```python
async def listen_with_retry():
    while True:
        try:
            await client.listen_events()
        except Exception as e:
            print(f"连接断开: {e}, 5秒后重连...")
            await asyncio.sleep(5)
```

### Q3: 如何调试请求？
**A**: 启用日志：
```python
import logging

logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger("qmt_bridge")
logger.setLevel(logging.DEBUG)
```

### Q4: 支持同步调用吗？
**A**: 可以封装同步接口：
```python
def get_assets_sync():
    return asyncio.run(client.get_assets())

# 或使用 asyncio.new_event_loop()
```

## 更新日志

### v2.1.0 (2025-12-13)
- ✅ 企业级稳定性升级
- ✅ 三层超时控制 (启动/操作/请求)
- ✅ HTTP自动重试机制 (指数退避)
- ✅ 并发限流保护
- ✅ WebSocket长连接修复
- ✅ 完整类型注解

### v2.0.1 (2025-12-10)
- 初始SDK版本
- 基础交易和行情功能

## 贡献指南

欢迎提交Issue和Pull Request！

1. Fork本仓库
2. 创建功能分支: `git checkout -b feature/amazing-feature`
3. 提交变更: `git commit -m 'Add amazing feature'`
4. 推送分支: `git push origin feature/amazing-feature`
5. 提交PR

## 许可证

MIT License - 详见 [LICENSE](LICENSE) 文件

## 联系方式

- 项目主页: https://github.com/your-org/QMT-bridge
- 问题反馈: https://github.com/your-org/QMT-bridge/issues
- 邮箱: quant@example.com

## 致谢

感谢所有贡献者的支持！
