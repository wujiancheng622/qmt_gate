"""QMT Bridge 对外导出入口。

这个文件的作用很简单，但很重要：

1. 统一暴露 SDK 主类 `QMTClient` 和配置类 `QMTClientConfig`
2. 统一暴露下单、账户、持仓等常用数据模型
3. 让外部项目可以直接通过 `from qmt_bridge import ...` 使用能力，
   而不必关心内部目录结构

从“项目分层”的角度看：

- `app/` 是服务端实现
- `sdk.py` 是客户端封装
- 当前文件是给第三方调用方准备的公共导出层
"""

from .sdk import QMTClient, QMTClientConfig
from .app.schemas.models import (
    OrderRequest,
    OrderResponse,
    OrderStatus,
    Direction,
    AssetResponse,
    Position,
    CreditDetail,
    PurchaseLimit
)

__all__ = [
    # SDK 客户端入口
    "QMTClient",
    "QMTClientConfig",
    # 交易相关模型
    "OrderRequest",
    "OrderResponse",
    "OrderStatus",
    "Direction",
    # 账户相关模型
    "AssetResponse",
    "Position",
    # 扩展账户/申购信息模型
    "CreditDetail",
    "PurchaseLimit",
]
