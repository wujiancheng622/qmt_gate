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
    """WebSocket 事件流的类型枚举。

    这里列的是 `/ws/events` 实际会推出来的全部类型。之前只写了三个，而服务端
    早就在推 ORDER_ERROR / CANCEL_ERROR 等 —— 枚举漏了，调用方照着它写就会漏
    处理真实事件。
    """

    ORDER_UPDATE = "ORDER_UPDATE"      # 委托状态变化
    TRADE_REPORT = "TRADE_REPORT"      # 成交回报
    ORDER_ERROR = "ORDER_ERROR"        # 柜台拒单
    CANCEL_ERROR = "CANCEL_ERROR"      # 撤单被拒
    ERROR = "ERROR"                    # 桥不可达等服务级异常
    INFO = "INFO"                      # 重连成功等提示

    # 资金变动。桥接层没有 on_stock_asset 回调，所以这条不是柜台推过来的，而是
    # 服务端在心跳里顺带查 /assets、发现数值变了才推 —— 相当于「最多滞后一个
    # HEALTH_CHECK_INTERVAL（默认 30 秒）」，不是实时。需要更即时的资金数据请
    # 直接查 GET /assets。
    ASSET_UPDATE = "ASSET_UPDATE"


class EventMessage(BaseModel):
    """WebSocket 事件消息标准结构。"""

    type: EventType
    timestamp: float
    data: dict
