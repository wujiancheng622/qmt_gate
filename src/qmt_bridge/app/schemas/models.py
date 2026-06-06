from pydantic import BaseModel, Field
from typing import Optional, List, Union
from enum import Enum

class OrderStatus(str, Enum):
    SUBMITTED = "SUBMITTED"
    FILLED = "FILLED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"

class Direction(int, Enum):
    BUY = 23
    SELL = 24

class OrderRequest(BaseModel):
    stock_code: str = Field(..., description="Stock code (e.g., 600000.SH)")
    volume: int = Field(..., gt=0, description="Order volume")
    price: float = Field(0.0, description="Price (0 for market price)")
    strategy_id: str = Field("default", description="Strategy identifier")
    order_remark: str = Field("", description="Custom remark/signal ID")
    direction: Direction = Field(..., description="23=Buy, 24=Sell")

class OrderResponse(BaseModel):
    order_id: str
    message: str = "Order submitted successfully"

class AssetResponse(BaseModel):
    account_id: str
    cash: float
    market_value: float
    total_asset: float

class Position(BaseModel):
    stock_code: str
    volume: int
    can_use_volume: int
    open_price: float
    market_value: float

class EventType(str, Enum):
    ORDER_UPDATE = "ORDER_UPDATE"
    TRADE_REPORT = "TRADE_REPORT"
    ERROR = "ERROR"

class EventMessage(BaseModel):
    type: EventType
    timestamp: float
    data: dict

# --- New Models for Extended Features ---

class CreditDetail(BaseModel):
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
    stock_code: str
    limit_type: str
    max_purchase_limit: int

class FinancialData(BaseModel):
    stock_code: str
    report_date: str
    data: dict

class TradingCalendar(BaseModel):
    market: str
    dates: List[str]

class DividendInfo(BaseModel):
    stock_code: str
    date: str
    cash_div: float
    share_div_ratio: float
    share_trans_ratio: float
