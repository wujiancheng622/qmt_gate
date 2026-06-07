"""QMT Bridge 的请求/响应数据模型。

这个模块的主要价值是把“接口协议”显式化：

- 路由层用它校验请求
- SDK 侧可以复用同一套模型
- 调用方阅读代码时，也能快速知道每个字段代表什么

从维护角度看，这里相当于服务端与客户端之间的公共契约层。
"""

from pydantic import BaseModel, Field
from typing import List
from enum import Enum


class OrderStatus(str, Enum):
    """订单状态枚举。

    这里是桥接层内部抽象出来的标准状态名。
    如果底层 QMT 返回的是数字或其他格式，通常会在更外层做映射后再使用。
    """

    SUBMITTED = "SUBMITTED"
    FILLED = "FILLED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"

class Direction(int, Enum):
    """买卖方向枚举。

    数值与 QMT / 券商接口常见约定保持一致：
    - 23: 买入
    - 24: 卖出
    """

    BUY = 23
    SELL = 24


class OrderRequest(BaseModel):
    """下单请求模型。"""

    stock_code: str = Field(..., description="Stock code (e.g., 600000.SH)")
    volume: int = Field(..., gt=0, description="Order volume")
    price: float = Field(0.0, description="Price (0 for market price)")
    strategy_id: str = Field("default", description="Strategy identifier")
    order_remark: str = Field("", description="Custom remark/signal ID")
    direction: Direction = Field(..., description="23=Buy, 24=Sell")

class OrderResponse(BaseModel):
    """下单结果模型。"""

    order_id: str
    message: str = "Order submitted successfully"


class AssetResponse(BaseModel):
    """账户资产快照。"""

    account_id: str
    cash: float
    market_value: float
    total_asset: float


class Position(BaseModel):
    """单只证券持仓信息。"""

    stock_code: str
    volume: int
    can_use_volume: int
    open_price: float
    market_value: float


class EventType(str, Enum):
    """事件流类型枚举。"""

    ORDER_UPDATE = "ORDER_UPDATE"
    TRADE_REPORT = "TRADE_REPORT"
    ERROR = "ERROR"


class EventMessage(BaseModel):
    """WebSocket 事件消息标准结构。"""

    type: EventType
    timestamp: float
    data: dict

# --- 扩展能力相关模型 ---
# 这些模型对应融资融券、新股申购、财务数据等扩展接口。


class CreditDetail(BaseModel):
    """融资融券账户详情。"""

    account_id: str
    status: int
    order_limit: float
    credit_ratio: float
    available_margin: float
    maintenance_ratio: float
    total_liability: float
    cash_asset: float
    market_value: float

class PurchaseLimit(BaseModel):
    """新股申购额度信息。"""

    stock_code: str
    limit_type: str
    max_purchase_limit: int


class FinancialData(BaseModel):
    """财务数据统一包装模型。"""

    stock_code: str
    report_date: str
    data: dict


class TradingCalendar(BaseModel):
    """交易日历返回模型。"""

    market: str
    dates: List[str]


class DividendInfo(BaseModel):
    """分红送转信息模型。"""

    stock_code: str
    date: str
    cash_div: float
    share_div_ratio: float
    share_trans_ratio: float
