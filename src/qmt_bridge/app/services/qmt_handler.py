"""QMT 适配层（经 xtquant_big_convert 桥接大 QMT）。

这是整个 QMT-bridge 项目最核心的服务模块，负责把底层的 QMT 能力
包装成统一、稳定、可被路由层调用的方法。

本模块主要承担 4 类职责：

1. 管理与 QMT 的连接生命周期
2. 封装交易接口，例如下单、撤单、查委托、查成交
3. 封装行情接口，例如 K 线、Tick、板块、合约详情
4. 接收 QMT 回调，并经事件中枢扇出给 WebSocket 订阅者

底层不再是 MiniQMT 的 `xtquant`（2026-09-18 起停用），而是
`bigqmt_signal_trader.xtquant_compat` —— 当前受控部署经named pipe调用大QMT，
遗留Redis后端仍保留。当前版本为pipe0.3.78 / 业务SDK0.3.71。方法名和返回对象刻意对齐MiniQMT，但有几处
语义不同，各自在调用点就地注明：

- `get_market_data()` 在大 QMT 上恒返回空表，行情一律走 `get_market_data_ex()`，
  且它的表是转置的（行=时间、列=字段）
- `connect()` 恒返回 0，连通性只能靠 `ping()` 判定
- 断线不会触发 `on_disconnected()`，靠后台心跳发现
"""

import json
import logging
import math
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from importlib import metadata as importlib_metadata
from pathlib import Path
from zoneinfo import ZoneInfo
from typing import Dict, List, Set

# Settings must load first: it selects the bridge SDK directory on sys.path.
from ..core.config import settings
from bigqmt_signal_trader import xtquant_compat as _bridge
from bigqmt_signal_trader.xtquant_compat import (
    StockAccount,
    XtQuantTrader,
    XtQuantTraderCallback,
)

from ...bar_queries import BAR_PERIODS
from ..schemas.models import OrderRequest
from .event_hub import EventHub

logger = logging.getLogger(__name__)

# 兼容层把 539 个 xtconstant 常量直接挂在自己模块上（值与原生 MiniQMT 逐一比对
# 过），所以沿用 xtconstant 这个名字，下单处的 FIX_PRICE /
# MARKET_PEER_PRICE_FIRST 写法不必改。
xtconstant = _bridge

# QMT passorder 的传统价格类型 14=对手价（沪市市价买卖用，见 submit_order）。
SH_PEER_PRICE = 14

_CN_TZ = ZoneInfo("Asia/Shanghai")
# Legacy Redis identity only. Controlled core identity uses SDK_VERSION below;
# its independently versioned pipe is reported in *_pipe_transport_version.
EXPECTED_BRIDGE_VERSION = "0.3.53"
EXPECTED_BRIDGE_SOURCE_COMMIT = "1a4647181b69c185b4b1a5430d37640d205e29d1"
EXPECTED_BRIDGE_MANIFEST_ID = "xtquant-big-convert:0.3.53:1a4647181b69c185b4b1a5430d37640d205e29d1"
DEPLOYMENT_MANIFEST_NAME = "deployment_manifest.json"


def _client_bridge_version() -> str:
    """Return the version of the bridge code that is actually imported.

    Prefer the module's version stamp over distribution metadata.  qmt_gate is
    deliberately editable during development, and a stale ``.dist-info`` can
    otherwise report 0.3.24 while Python is executing a candidate checkout.
    The metadata fallback keeps this useful for older bridge packages that did
    not expose ``__version__``.
    """

    try:
        import bigqmt_signal_trader as bridge_package
    except Exception:
        bridge_package = None
    value = str(getattr(bridge_package, "__version__", "") or "").strip()
    if value:
        return value
    try:
        return str(importlib_metadata.version("xtquant-big-convert"))
    except importlib_metadata.PackageNotFoundError:
        return "unknown"


def _client_redis_version() -> str:
    """Return the external redis-py version without importing QMT's copy."""

    try:
        import redis

        return str(getattr(redis, "__version__", "") or "unknown")
    except Exception:
        return "unknown"


def _redis_version_allowed(version: str) -> bool:
    try:
        major = int(str(version).split(".", 1)[0])
    except (TypeError, ValueError, AttributeError):
        return False
    return 5 <= major < 8


def _today() -> str:
    """当前交易日（YYYYMMDD，上海时区）。用于按日切分推送去重集合。"""

    return datetime.now(_CN_TZ).strftime("%Y%m%d")


def _trade_timestamp(trade) -> int:
    """成交时间的 Unix 秒。

    `query_stock_trades()` 回来的成交对象里 `traded_time` **恒为 0**（回调里的
    同名字段是好的，只有查询这条路径坏）。同一个对象上的 `traded_at` 是
    'HHMMSS' 字符串（如 '92933' = 09:29:33，注意不补前导零），用它加当日日期
    还原。取不到就返回 0，与修复前的行为一致，不会更糟。
    """

    raw = getattr(trade, "traded_time", 0)
    try:
        raw = int(raw)
    except (TypeError, ValueError):
        raw = 0
    if raw > 0:
        return raw

    at = str(getattr(trade, "traded_at", "") or "").strip()
    if not at.isdigit():
        return 0
    try:
        clock = datetime.strptime(at.zfill(6), "%H%M%S").time()
        today = datetime.now(_CN_TZ).date()
        return int(datetime.combine(today, clock, tzinfo=_CN_TZ).timestamp())
    except (ValueError, OverflowError, OSError):
        return 0


_COUNTER_ERROR_RE = re.compile(r"\[(\d{4,})\]\[([^\]]*)\]")


def _parse_counter_error(error_id, error_msg: str):
    """把柜台错误码从消息文本里挖出来。

    桥回来的 `error_id` **恒为 2147483647**（INT_MAX，即"没有码"），真正的错误码
    埋在 `error_msg` 里：

        [COUNTER] [251005][证券可用数量不足]\\r[p_stock_code=000568,...]
                   ^^^^^^  ^^^^^^^^^^^^^^^^

    调用方想按错误码分支（比如「可用数量不足就跳过，资金不足就告警」）时，拿到
    的永远是同一个 2147483647，什么也分不出来。这里解析出 (251005, '证券可用
    数量不足')；解析不出来就原样返回，不猜。

    Returns:
        (error_id, error_text) —— error_text 是简短描述，完整原文仍在 error_msg。
    """

    text = str(error_msg or "")
    match = _COUNTER_ERROR_RE.search(text)
    if not match:
        return error_id, ""
    try:
        return int(match.group(1)), match.group(2).strip()
    except (TypeError, ValueError):
        return error_id, match.group(2).strip()


def _side_of(record) -> str:
    """委托/成交是买还是卖，"BUY" / "SELL" / "UNKNOWN"。

    存在的理由是 `direction` 这个字段名会骗人：股票账户上它**恒为 48**
    （DIRECTION_FLAG_BUY，多头），卖单也是 48 —— 它说的是持仓方向，不是这笔
    委托的买卖。真正区分买卖的是 `order_type`（23 买 / 24 卖）。

    偏偏下单请求 `OrderRequest.direction` 用的又是 23/24，同一个词在进和出两
    个方向上含义不同，照着 `direction` 写判断的调用方会把所有卖单当成买单。
    原字段照旧返回（契约不破），另给这一个不会看错的。
    """

    order_type = getattr(record, "order_type", None)
    if order_type == xtconstant.STOCK_BUY:
        return "BUY"
    if order_type == xtconstant.STOCK_SELL:
        return "SELL"
    # 成交对象上偶尔没有 order_type，退回到 offset_flag：48 开仓 = 买，49 平仓 = 卖
    offset = getattr(record, "offset_flag", None)
    if offset == xtconstant.OFFSET_FLAG_OPEN:
        return "BUY"
    if offset == xtconstant.OFFSET_FLAG_CLOSE:
        return "SELL"
    return "UNKNOWN"


# 委托状态的分组。数字含义见 docs/api/reference.md 的枚举附录。
TERMINAL_ORDER_STATUS = frozenset({53, 54, 56, 57})    # 部撤/已撤/已成/废单
CANCELLED_ORDER_STATUS = frozenset({53, 54})           # 部撤/已撤 —— 撤成功了
CANCELLING_ORDER_STATUS = frozenset({51, 52})          # 已报待撤/部成待撤 —— 还在撤
WORKING_ORDER_STATUS = frozenset({48, 49, 50, 55})     # 未报/待报/已报/部成 —— 还挂着


def _warn_if_no_client_config() -> None:
    """启动时确认桥的私有配置真的加载到了。

    Redis 凭据在仓库根目录的 `bigqmt_signal_trader_client_config.py` 里，靠模块名
    import。找不到时 `load_client_config()` 返回空配置 —— 没有密码，Redis 直接
    回 `NOAUTH Authentication required`，而服务只会打一条 "ping failed" 就进重连
    循环，重连永远不会成功，日志里也没有任何东西指向真正的原因。

    实测 2026-09-07：`uv run qmt-bridge`（即 `run.ps1 start`）就是这样，而
    `python -m uvicorn` 正常 —— 差别只在 sys.path 里有没有仓库根目录。
    config.py 现在会自己补上，这里再确认一次并说清楚，免得下次换个装法又踩。
    """

    try:
        config = _bridge.load_client_config() or {}
    except Exception as exc:                      # pragma: no cover - 防御
        logger.warning("could not read the bridge client config: %s", exc)
        return

    if config.get("redis_config"):
        return

    logger.error(
        "bridge client config not found -- Redis will connect without "
        "credentials and every call will fail with NOAUTH. Expected an "
        "importable module named %s on sys.path (normally %s in the repo root). "
        "sys.path[0] is %s",
        " or ".join(_bridge.DEFAULT_CLIENT_CONFIG_MODULES),
        "bigqmt_signal_trader_client_config.py",
        sys.path[0] if sys.path else "<empty>",
    )


# 大 QMT 按这个数量拆单：超过它，柜台会把一笔委托切成多笔。
COUNTER_SPLIT_VOLUME = 1_000_000


def _warn_if_will_be_split(stock_code: str, volume: int) -> None:
    """单笔超过拆单门槛时出声。

    大 QMT 按 **1,000,000 股**一笔拆单。实测一次调用产生 **38 笔委托**
    （37,023,700 股 = 37×100万 + 1×23,700），30 笔废单 + 8 笔挂单冻结 814 万现金，
    而 `place_order` 的返回值**只有一个** order_id —— 调用方撤掉自己拿到的那个
    就以为平了，其余 N-1 笔还挂着并占着资金。

    真正的修法（回查 `order_remark` 归并、或直接拒绝）还没定，见
    `docs/verification-log.md` 的 P0-1。**在那之前至少让它可见**：
    真踩到的那天，日志里会有一条明确的告警，而不是几十笔莫名其妙的废单。

    2026-09-09 实测边界：单笔 20 万元时临界单价是 0.20 元，而全市场 A 股最低
    0.770、ETF 最低 0.337 —— 小资金账户碰不到。但 policy 是按
    `预算 × 25%` 起步再网格加仓的，预算配大了就会过线。
    """

    if volume <= COUNTER_SPLIT_VOLUME:
        return
    pieces = -(-volume // COUNTER_SPLIT_VOLUME)          # 向上取整
    logger.warning(
        "%s: order volume %d exceeds the counter's split threshold %d -- "
        "it will be split into about %d orders, and only ONE order_id comes "
        "back. The rest are invisible to the caller: cancelling the returned "
        "id does NOT flatten the position. See P0-1 in docs/verification-log.md",
        stock_code, volume, COUNTER_SPLIT_VOLUME, pieces,
    )


def _order_to_dict(order) -> Dict:
    """委托对象 -> 可 JSON 序列化的字典。

    单独抽出来是为了让 `query_orders()` 和 `query_order()` 共用同一套字段 ——
    两处各写一遍的话，加字段时漏掉一处就会让两个接口的返回悄悄不一样。
    """

    return {
        "order_id": str(order.order_id),
        "stock_code": order.stock_code,
        "order_status": order.order_status,
        "order_volume": order.order_volume,
        "price": getattr(order, "price", None),
        "traded_volume": getattr(order, "traded_volume", None),
        "strategy_name": getattr(order, "strategy_name", ""),
        "order_remark": getattr(order, "order_remark", ""),
        # direction 在股票账户上恒为 48，判买卖请用 side，见 _side_of
        "direction": getattr(order, "direction", None),
        "side": _side_of(order),
        "offset_flag": getattr(order, "offset_flag", None),
        "order_type": getattr(order, "order_type", None),
        "order_time": getattr(order, "order_time", None),
    }


def _trade_to_dict(trade) -> Dict:
    """成交对象 -> 可 JSON 序列化的字典。

    与 `_order_to_dict` 同理：`query_trades()` 和 TRADE_REPORT 事件共用一份，
    免得同一笔成交在两条路径上字段不一样。
    """

    return {
        "order_id": str(trade.order_id),
        "stock_code": trade.stock_code,
        "traded_id": str(getattr(trade, "traded_id", "") or ""),
        "traded_price": trade.traded_price,
        "traded_volume": trade.traded_volume,
        # 不能直接取 traded_time —— 查询路径上它恒为 0，见 _trade_timestamp
        "traded_time": _trade_timestamp(trade),
        "traded_amount": getattr(trade, "traded_amount", None),
        # The BigQMT compatibility trade exposes native DEAL commissions.
        # Keep this additive: existing SDK consumers ignore unknown keys.
        # A zero or missing value is NOT proof that the broker charged no fee.
        "commission": getattr(trade, "commission", None),
        "strategy_name": getattr(trade, "strategy_name", ""),
        "order_remark": getattr(trade, "order_remark", ""),
        # direction 恒为 48，判买卖请用 side
        "direction": getattr(trade, "direction", None),
        "side": _side_of(trade),
        "offset_flag": getattr(trade, "offset_flag", None),
    }


# 各周期一个交易日大约多少根，用来把 count 折算成需要下载的天数。
_BARS_PER_TRADING_DAY = {"1m": 240, "5m": 48, "15m": 16, "30m": 8, "60m": 4}

# 桥真正认得的周期。实测确认：2d 每两个交易日一根、1w 对齐周末、1mon 对齐月末，
# 都是真聚合，不是兜底。
SUPPORTED_PERIODS = BAR_PERIODS


def _validate_period(period: str) -> str:
    """认不出来的周期必须报错，不能放行。

    实测 `7m` / `1s` / `abc` / 空串**全都静默退化成日线**（相邻两根间隔
    1440 分钟）。回测里把 5m 写成 7m，拿到的是日线数据，而根数、时间戳递增、
    OHLC 自洽全部通过 —— 分辨率错了却没有任何迹象。宁可报错。
    """

    name = str(period or "").strip()
    if name not in SUPPORTED_PERIODS:
        raise ValueError(
            f"unsupported period {period!r}; expected one of "
            f"{sorted(SUPPORTED_PERIODS)}"
        )
    return name


def _validate_time_str(name: str, value) -> str:
    """`start_time` / `end_time` 必须是 xtdata 认得的格式，否则当场报错。

    认三种：空串（不限）、`YYYYMMDD`、`YYYYMMDDHHMMSS`。

    实测 2026-09-09：格式写错（`start_time=not-a-date`）会让桥的
    `get_market_data_ex()` **整个回 None**，落到「桥没应答」那条分支上，
    于是路由层报 **503** —— 而 SDK 对 5xx 重试 `max_retries` 次，一个永远不可能
    成功的请求要白占桥的 QMT 主线程三遍。

    日期格式是调用方能自己看出来的错，该是 4xx。抛 `ValueError`，
    `_call_api` 会把它映射成 422。
    """

    text = "" if value is None else str(value).strip()
    if not text:
        return ""
    if not text.isdigit() or len(text) not in (8, 14):
        raise ValueError(
            f"{name} must be empty, 'YYYYMMDD' or 'YYYYMMDDHHMMSS'; got {value!r}"
        )
    month, day = int(text[4:6]), int(text[6:8])
    if not (1 <= month <= 12) or not (1 <= day <= 31):
        raise ValueError(f"{name} is not a real date: {value!r}")
    return text


def _query_start_for(period: str, count: int, start_time: str) -> str:
    """按 count 取分钟线时的查询起点。

    **不给 start_time 的话，分钟线只能取到今天。** 实测 512720.SH：
    `1m count=500` 回 241 根（今天全部），`1m count=-1` 也是 241 根，
    而带上 `start_time=20260901` 就能回 1205 根跨五个交易日。日线不受影响
    （`count=-1` 正常回全量 1712 根、一直到 2019 年上市日）。

    也就是同一个 count 在日线和分钟线上语义不同，调用方要 500 根分钟线只能
    拿到今天的那几根，且**看不出被截断了**。这里给分钟线补一个够用的起点，
    让 count 真正生效。

    只在「分钟周期 + 有正的 count + 调用方没给 start_time」时介入；
    其余情况一律原样，免得把日线的全量查询夹窄。
    """

    if start_time or count is None or count <= 0:
        return start_time
    if period not in _BARS_PER_TRADING_DAY:
        return start_time
    return _download_start_for(period, count, "")


def _warn_if_placeholder_bars(stock: str, rows: list) -> None:
    """`fill_data` 会在标的还不存在的日子上编出 K 线来，这里把它说出来。

    实测 512720.SH（上市日 20190816）：
      - 区间完全在上市前（1990 年）-> 9 根 O=H=L=C=**今天的收盘价**、量 0
      - 区间跨过上市日（20190801-）-> 11 根 O=H=L=C=**0.0**、量 0

    价格为 0 的那种最危险：策略在上面算收益率会除零、或看到 -100% 再 +∞，
    均线全废，而根数、时间单调、OHLC 自洽这些检查**全部通过**。

    不改数据 —— 直接删行会让依赖行数对齐的调用方错位。只是让它可见，
    并在文档里写明：取历史区间做回测请传 `fill_data=False`（实测能挡掉伪造，
    且不会丢真实数据：有效区间两种都是 117 根）。
    """

    placeholder = 0
    for row in rows:
        if row.get("volume") or row.get("amount"):
            break
        o, h, l, c = (row.get("open"), row.get("high"),
                      row.get("low"), row.get("close"))
        if o == h == l == c:
            placeholder += 1
        else:
            break
    if placeholder:
        zero = rows[0].get("close") == 0
        logger.warning(
            "%s: leading %d bar(s) are fill_data placeholders (%s, zero volume) "
            "-- the instrument had no data yet; pass fill_data=false for "
            "historical ranges",
            stock, placeholder, "price 0" if zero else "flat price",
        )


def _fetch_count_for(count: int) -> int:
    """向桥请求的根数 —— 比调用方要的多一根。

    大 QMT 在每根分钟 K 线切换时有一个约 15 秒的空窗：当前这根已经收尾、下一根
    还没建立，`count=N` 只回得出 N-1 根。实测每分钟第 45~59 秒稳定复现，
    `count=1` 在那段时间**直接回空表** —— 策略每个 tick 取最新一根价格的话，
    每分钟约四分之一的时间会拿不到数据，而空表和「这只票今天没交易」长得一样。

    多要一根就能填掉这个空窗（实测 18 次采样从 6 次空变成 0 次空），代价只是
    偶尔多传一根 bar。要全量（count<=0）时不动。
    """

    return count + 1 if count > 0 else count


def _download_start_for(period: str, count: int, start_time: str) -> str:
    """自动补历史时的下载起点。

    原来无条件用 '20200101'：调用方只要最近 3 根 1m 线，也会去拉六年多的分钟
    数据 —— 实测单只 5~13 秒，首次请求还会被 QMT_OPERATION_TIMEOUT 掐成 503。
    策略每个 tick 拿最新一根分钟线是常规用法，不该付这个代价。

    调用方显式给了 start_time 就听它的；只给 count 时按周期折算出够用的天数
    （交易日 -> 自然日粗略乘 2，再加 7 天缓冲盖过长假）；要全量（count<0）时
    仍然拉全量。
    """

    if start_time:
        return start_time
    bars_per_day = _BARS_PER_TRADING_DAY.get(period)
    if bars_per_day is None or count is None or count < 0:
        return "20200101"
    trading_days = max(1, -(-int(count) // bars_per_day))   # 向上取整
    span = timedelta(days=trading_days * 2 + 7)
    return (datetime.now(_CN_TZ) - span).strftime("%Y%m%d")


def _warn_if_not_settled(order_id, stock_code: str) -> None:
    """下单返回了 passorder 的本地序号而不是柜台合同编号时，喊一声。

    2026-09-07 实测：柜台受理的委托，`order_sys_id` 是纯数字合同编号（'892'）；
    柜台**没有**受理的，回来的是 passorder 本地序号 'xt1090522129' 这种形状 ——
    100 笔资金不足的废单全是 xt 前缀且 order_status=57，港股通那笔更是连委托
    列表都没进去。

    但 xt 前缀在这里只是**观察到的信号，不是协议保证**，所以不据此报错 ——
    万一别的账户/品种上它是合法编号，判失败就是误伤。只记 WARNING：单没下出
    去时服务端日志里有痕迹，不至于事后完全无从查起。调用方要确认委托真的到了
    柜台，仍应查一次 GET /orders。
    """

    sys_id = str(order_id or "")
    if sys_id.startswith("xt"):
        logger.warning(
            "order for %s came back with a passorder-local id %s instead of a "
            "broker order number; the counter likely did not accept it "
            "(check GET /orders)",
            stock_code, sys_id,
        )


def _trade_key(trade) -> str:
    """成交去重键。

    原来用 `order_id + traded_time` 组合，而 `traded_time` 在查询路径上恒为 0
    —— 一笔委托分多次成交时，几条记录的键完全相同，重连补推只会推出第一条，
    其余被当成重复丢掉。柜台给了 `traded_id`（本例 '50001375'）是成交流水的
    唯一编号，直接用它。取不到才退回旧组合键。
    """

    traded_id = getattr(trade, "traded_id", None) or getattr(trade, "trade_id", None)
    if traded_id:
        return f"tid:{traded_id}"
    return f"{trade.order_id}_{_trade_timestamp(trade)}"


# /market_data 对外承诺的整套 bar 字段。显式列出而不是留空，是因为空
# field_list 会让桥退回 RPC 全量取数（实测慢一个数量级）。
_BAR_FIELDS = [
    "time", "open", "high", "low", "close", "volume", "amount",
    "preClose", "suspendFlag", "settle", "openInterest",
]


# 语义上是整数的 bar 字段。大 QMT 按请求的字段组合走不同取数路径，同一个 time
# 可能回 int64 也可能回 float64（毫秒时间戳出现小数点很难看，也不好比较），
# 所以这几个字段统一成 int，让 /market_data 和 /market_data/batch 口径一致。
_INT_BAR_FIELDS = {"time", "suspendFlag", "openInterest"}


# MiniQMT get_divid_factors 的列名与顺序，用来还原 /dividends 的 columns。
_DIVID_COLUMNS = [
    "interest", "stockBonus", "stockGift", "allotNum", "allotPrice", "gugai", "dr",
]


def _num(value, cast=float):
    """把 numpy 标量和 NaN 收敛成 JSON 能表达的值。

    大 QMT 回来的 bar 字段是 numpy 标量，缺失值是 NaN。两者都过不了
    `json.dumps`：numpy 类型不是原生 int/float，而 NaN 会被写成裸 `NaN`，
    那不是合法 JSON，下游解析器直接报错。ETF 的 settle 就永远是 NaN。

    `cast=None` 表示保留原本的数值类型，只做 numpy 拆箱和 NaN 归一 —— 批量行情
    接口用这条路径，因为它原来是 `val.item()`，int 字段（如 time）出去就是 int，
    强转成 float 会改变对外的字段类型。
    """

    if value is None:
        return None
    if hasattr(value, "item"):  # numpy 标量 -> 原生 Python
        value = value.item()
    try:
        if isinstance(value, float) and math.isnan(value):
            return None
        return value if cast is None else cast(value)
    except (TypeError, ValueError):
        return None


def _as_yyyymmdd(value) -> str:
    """日期归一成 8 位字符串。

    大 QMT 的日历接口回的是 'YYYYMMDD' 字符串，MiniQMT 回的是毫秒时间戳。
    两种都认，这样这段代码不绑定在某一个后端上。
    """

    text = str(value)
    if len(text) == 8 and text.isdigit():
        return text
    try:
        return datetime.fromtimestamp(
            int(value) / 1000, ZoneInfo("Asia/Shanghai")
        ).strftime("%Y%m%d")
    except (TypeError, ValueError, OSError):
        return text


def _mask_account(account_id: object) -> str:
    value = str(account_id or "")
    return f"{value[:2]}***{value[-2:]}" if len(value) >= 5 else "***"


class _NotHongKong(RuntimeError):
    """An HK Connect query answered with a non-HK code (an old core answers it as the stock account)."""


def _hk_error_text(exc: BaseException) -> str:
    """Why one HK Connect channel is unreadable, in words the operator page can show (never the raw exception)."""
    text = str(exc).lower()
    if isinstance(exc, _NotHongKong):
        return f"返回了非港股代码（{exc}），已拒绝"
    if isinstance(exc, TimeoutError):
        return "查询超时"
    if isinstance(exc, ConnectionError):
        return "连接断开"
    if "not connected" in text:
        return "柜台未连接"
    if "rejected" in text or "cash-stock account" in text:
        return "核心拒绝了查询"
    return f"查询失败（{type(exc).__name__}）"


class QMTService(XtQuantTraderCallback):
    """QMT 服务单例。

    为什么做成单例：

    - 整个进程里通常只需要一个 QMT 连接上下文
    - 避免多个实例同时连同一个账户，导致状态混乱
    - 方便让路由层通过全局 `qmt_service` 访问同一份连接状态和事件中枢
    """

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(QMTService, cls).__new__(cls)
            cls._instance.initialized = False
        return cls._instance

    def __init__(self):
        if self.initialized:
            return

        # 账户、路径、会话号都属于“连接级”信息，在服务实例初始化时一次性确定。
        self.account_id = getattr(self, "_core_account_id", settings.ACCOUNT_ID)
        # 大 QMT 桥不读这个路径（它经 RPC 连大 QMT 的策略进程，不碰 userdata 目录），
        # 保留只是为了让构造签名和日志跟原来一致。
        self.mini_qmt_path = settings.MINI_QMT_PATH
        self.session_id = int(time.time())
        # 事件扇出中枢。回调线程往里发，每个 WebSocket 订阅者各拿一份；
        # 没有订阅者时事件直接丢弃，不再无人消费地堆积。
        self.events = EventHub()
        self.connected = False  # 当前是否已完成 QMT 连接
        # A live ping only proves that some bridge answers.  Trading is allowed
        # only after the client and QMT-side bridge identity matches.
        self.client_bridge_version = _client_bridge_version()
        self.client_bridge_source_commit = EXPECTED_BRIDGE_SOURCE_COMMIT
        self.client_manifest_id = EXPECTED_BRIDGE_MANIFEST_ID
        self.client_redis_version = _client_redis_version()
        self.server_bridge_version = None
        self.client_pipe_transport_version = None
        self.server_pipe_transport_version = None
        self.server_bridge_source_commit = None
        self.server_manifest_id = None
        self.server_package_dir = None
        self.server_rpc_revision = None
        self.bridge_version_match = False
        self.write_ready = False
        self.write_block_reason = "bridge not connected"
        self.last_account_status = None   # core account status seen by the link gate (0 = logged in)
        self._link_gate = None   # BrokerLinkGate, built on first use when QMT_CLIENT_LOG_DIR is set
        # 最近一次 ping 成功的时间。`connected` 由心跳维护，最长可能落后一个心跳
        # 周期，所以把时间戳一并暴露给 /health，让调用方自己判断新鲜度。
        self.last_ping_at: float = 0.0
        # 上一次推送过的资金快照，用来判断「有没有变」，避免重复推同样的事件。
        self._last_asset_snapshot: tuple | None = None
        self._core_lifecycle_lock = threading.RLock()

        # 重连相关状态
        self._reconnect_thread = None
        self._reconnect_stop = threading.Event()
        # 心跳相关状态。大 QMT 桥断掉时不会回调 on_disconnected，只能主动探。
        self._heartbeat_thread = None
        self._heartbeat_stop = threading.Event()
        # 记录已推送过的 order_id 和 成交记录，用于重连后去重。
        # 必须按交易日分隔：QMT 的 order_id 每天从头重新编号，跨日沿用同一个集合
        # 会把「今天的 515」误判成「昨天推过的 515」，重连补推时被静默跳过。
        # `_dedup_day` 记录集合当前属于哪一天，换日时整体清空。
        self._pushed_order_ids: Set[str] = set()
        self._pushed_order_states: Dict[str, Dict] = {}
        self._pushed_trade_keys: Set[str] = set()
        self._push_lock = threading.RLock()
        self._dedup_day: str = _today()

        if getattr(self, "_core_provider_factory", None) is not None:
            self._core_provider = self._new_core_provider()
            self.trader = self._core_provider.trader
        else:
            self.trader = XtQuantTrader(self.mini_qmt_path, self.session_id)
        # 账户类型以大 QMT 侧的 BIGQMT_ACCOUNT_TYPE 为准 —— 客户端声明的类型不会
        # 传到服务端，这里传值只用于本地的类型不一致告警。
        self.account = (self._core_provider.account if self._uses_core_readonly()
                        else StockAccount(self.account_id, "STOCK"))

        self.initialized = True

    @classmethod
    def for_core_readonly(cls, *, provider_factory, account_id):
        """Explicit isolated instance; never alters the legacy global singleton.

        The factory owns the reviewed SDK selection and must return a new,
        keyless CoreProvider for the supplied account/day on every invocation.
        No service is started here. HTTP/runtime configuration is unchanged.
        """
        return cls._for_core(provider_factory, account_id, writable=False)

    @classmethod
    def for_core_writable(cls, *, provider_factory, account_id):
        """Core service whose keyed provider is armed after each verified start.

        Orders still go only through SharedOrderCoordinator; the HTTP layer
        requires the enforced shared-account boundary for this backend.
        """
        return cls._for_core(provider_factory, account_id, writable=True)

    @classmethod
    def _for_core(cls, provider_factory, account_id, *, writable):
        if (not callable(provider_factory) or type(account_id) is not str
                or not account_id.isascii() or not account_id.isdigit()):
            raise ValueError("explicit core factory and account identity required")
        service = object.__new__(cls)
        service.initialized = False
        service._core_provider_factory = provider_factory
        service._core_account_id = account_id
        service._core_writable = writable
        service.__init__()
        return service

    def _uses_core_readonly(self):
        # Historical name: true for every core-provider service, writable or not.
        return getattr(self, "_core_provider_factory", None) is not None

    def _new_core_provider(self):
        provider = self._core_provider_factory(account_id=self.account_id, trade_day=_today())
        keyed = bool(getattr(self, "_core_writable", False))
        if (provider.account_id != self.account_id or provider.trade_day != _today()
                or getattr(provider, "_has_key", None) is not keyed
                or getattr(provider, "read_only", None) is keyed
                or getattr(provider, "_armed", None) is not False):
            provider.stop()
            raise RuntimeError("core service requires a keyless matching account/day provider"
                               if not keyed else
                               "core service requires a keyed matching account/day provider")
        return provider

    def _arm_core_writes(self, provider):
        """Arm a writable provider once its own event pipe is live.

        Failure leaves writes closed (write_ready False); reads keep working.
        Pending intents need no special step here: the coordinator never
        resends a recorded request and keeps unresolved reservations.
        """
        if not getattr(self, "_core_writable", False) or not settings.TRADING_ENABLED:
            return
        deadline = time.monotonic() + 3
        while not provider.events_ready() and time.monotonic() < deadline:
            time.sleep(0.05)
        try:
            provider.arm_writes()
        except Exception as exc:
            logger.error("Core writes stay closed: %s", exc)

    def _market_data_source(self, method):
        if not self._uses_core_readonly():
            return _bridge.xtdata
        if not self.connected:
            raise RuntimeError("QMT not connected")
        data = self._core_provider.xtdata
        if not callable(getattr(data, method, None)):
            raise NotImplementedError(f"core read-only provider does not support {method}")
        return data

    def _core_bar_query(self, period, count, start_time, end_time, download,
                        stock_list, dividend_type, fill_data, subscribe):
        """Validate a core read; on explicit download=True, prepare history first.

        Returns False (legacy path), True (core read) or "prepared" when the
        caller only asked for preparation (count == 0, /data/download).
        """
        if not self._uses_core_readonly():
            return False
        if download:
            if not getattr(self, "_core_writable", False):
                raise NotImplementedError("data preparation is a separate capability of this read-only adapter")
            self._core_prepare(period, count, start_time, end_time, stock_list)
            if count == 0:
                return "prepared"
        from ...bar_queries import BarReadLimits, validate_bar_read
        params = dict(period=period, count=count, start_time=start_time,
                      end_time=end_time, stock_list=stock_list,
                      dividend_type=dividend_type, fill_data=fill_data,
                      subscribe=subscribe)
        validator = getattr(self._core_provider, "validate_bar_request", None)
        if callable(validator):
            validator(params)
        else:
            validate_bar_read(params, getattr(self._core_provider, "query_limits", BarReadLimits()))
        if not download and settings.QMT_ROLE == "market" and getattr(self, "_core_writable", False):
            # The terminal only holds history it was asked to fetch; an unprepared
            # stock silently returns today's bar alone. Prepare once per day.
            self._ensure_prepared(period, count, start_time, end_time, stock_list)
        return True

    def _read_bars_preparing_once(self, xtdata, core_query, period, count, start_time, end_time,
                                  stock_list, **kwargs):
        """Read bars; if the terminal never fetched this window, prepare it once and retry.

        An unprepared multi-page minute window comes back as placeholder bars that
        disagree between pages. Preparing is a separate keyed capability, so only
        retry when it exists; otherwise the original error stands.
        """
        try:
            return xtdata.get_market_data_ex(period=period, start_time=start_time, end_time=end_time,
                                             count=count, stock_list=stock_list, **kwargs)
        except Exception as exc:
            if (not core_query or "overlapping bars disagree" not in str(exc)
                    or not getattr(self, "_core_writable", False) or period == "1d"):
                raise
            logger.info("window not prepared locally; preparing %s %s once and retrying", stock_list, period)
            self._core_prepare(period, count, start_time, end_time, stock_list)
            return xtdata.get_market_data_ex(period=period, start_time=start_time, end_time=end_time,
                                             count=count, stock_list=stock_list, **kwargs)

    def _core_prepare(self, period, count, start_time, end_time, stock_list):
        """Explicit date window for the core's single-security preparation."""
        if not self.connected:
            raise RuntimeError("QMT not connected")
        end = str(end_time or "")[:8] or _today()
        if start_time:
            start = str(start_time)[:8]
        elif period == "1m":
            start = end
        else:
            # count bars back; -1 (all) means the core's ten-year window.
            days = 3660 if count is None or count < 0 else int(count) * 7 // 5 + 15
            start = (datetime.strptime(end, "%Y%m%d") - timedelta(days=days)).strftime("%Y%m%d")
        failures = []
        done = []
        for code in stock_list:
            try:
                self._core_provider.prepare_history(code, period, start, end)
                done.append(code)
            except NotImplementedError:
                raise
            except Exception as exc:
                logger.warning("prepare failed for %s (%s): %s", code, period, exc)
                failures.append(exc)
        if failures and len(failures) == len(stock_list):
            raise failures[-1]
        return done, start, end

    def _ensure_prepared(self, period, count, start_time, end_time, stock_list):
        """Prepare each (stock, period) window once per day; later reads are plain."""
        today = _today()
        cache = self.__dict__.setdefault("_prepared_windows", {})
        # The core prepares only 1d and 1m; every other period is built from one of them.
        minutes = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "60m": 60}.get(period)
        base = "1m" if minutes else "1d"
        need_end = str(end_time or "")[:8] or today
        if start_time:
            need_start = str(start_time)[:8]
        elif count is None or count < 0:
            need_start = (datetime.strptime(need_end, "%Y%m%d") - timedelta(days=3660 if base == "1d" else 7)).strftime("%Y%m%d")
        else:
            days = (int(count) * minutes // 240 + 3) * 7 // 5 + 3 if minutes else int(count) * 7 // 5 + 15
            need_start = (datetime.strptime(need_end, "%Y%m%d") - timedelta(days=days)).strftime("%Y%m%d")
        todo = []
        for code in stock_list:
            have = cache.get((code, base))
            if not (have and have[0] == today and have[1] <= need_start and have[2] >= need_end):
                todo.append(code)
        if not todo:
            return
        done, start, end = self._core_prepare(base, 0, need_start, need_end, todo)
        for code in done:
            cache[(code, base)] = (today, start, end)

    def _start_core_readonly(self):
        try:
            self._core_provider.start(self)
            self.connected = self.ping()
            if not self.connected:
                raise RuntimeError("core read-only provider did not answer verified ping")
            self._refresh_deployment_info()
            self._arm_core_writes(self._core_provider)
            self._update_write_ready()
        except Exception:
            self.connected = False
            self._update_write_ready()
            self._core_provider.stop()
            self._start_reconnect()
        self._start_heartbeat()

    def _reconnect_core_readonly(self):
        """Reuse the exact factory; never construct the legacy trader on failure."""
        while not self._reconnect_stop.wait(5):
            candidate = None
            try:
                candidate = self._new_core_provider()
                candidate.start(self)
                if self._reconnect_stop.is_set():
                    return
                if not bool((candidate.trader.client.call("ping") or {}).get("pong")):
                    raise RuntimeError("core read-only reconnect ping failed")
                if self._reconnect_stop.is_set():
                    return
                self._refresh_deployment_info(candidate.trader)
                self._arm_core_writes(candidate)
                # The candidate has already validated actual core identity.
                # Do not leave an old subscriber alongside the replacement.
                with self._core_lifecycle_lock:
                    if self._reconnect_stop.is_set():
                        return
                    self._core_provider.stop()
                    self._core_provider = candidate
                    self.trader, self.account = candidate.trader, candidate.account
                    candidate = None
                    self.connected = True
                    self._update_write_ready()
                self._sync_missed_orders()
                return
            except Exception as exc:
                self.connected = False
                self._update_write_ready()
                logger.warning("Core read-only reconnect failed: %s", exc)
            finally:
                if candidate is not None:
                    candidate.stop()

    def ping(self) -> bool:
        """向大 QMT 桥发一次 ping，确认它此刻真的在应答。

        这是唯一可靠的连通性判据。`connect()` 在桥接层是**恒返回 0** 的，
        桥进程早就没了它也照样返回 0；如果拿它当凭证，`connected` 会永远为真，
        `/health` 就会在服务已经失效时继续报 ok。
        """

        try:
            if self._uses_core_readonly():
                self._core_provider._check_deployment()
            pong = self.trader.client.call("ping") or {}
        except Exception as exc:
            logger.warning("QMT bridge ping failed: %s", exc)
            return False
        alive = bool(pong.get("pong"))
        if alive:
            self.last_ping_at = time.time()
        return alive

    def _refresh_deployment_info(self, trader=None):
        """Read and record the QMT-side bridge deployment stamp.

        Connectivity and deployment identity are intentionally separate.  A
        mismatched deployment may still be useful for read-only diagnosis, but
        it must not be allowed to submit or cancel orders.  Older upstream
        servers do not report a source SHA, so the same-host QMT package
        manifest is used as a second identity source.
        """

        trader = trader or self.trader
        if self._uses_core_readonly():
            # This path is keyless/read-only and must not masquerade as .53.
            from ...core_provider import SDK_VERSION, SOURCE_COMMIT
            from ...pipe_control import PipeControl
            info = trader.client.call("get_deployment_info") or {}
            validator = PipeControl(lambda *_: None, None, self.account_id)
            try:
                validator.bind_deployment(info)
                matched = info.get("version") == SDK_VERSION and info.get("source_commit") == SOURCE_COMMIT
            except Exception:
                matched = False
            self.client_bridge_version = SDK_VERSION
            self.client_bridge_source_commit = SOURCE_COMMIT
            self.client_manifest_id = None
            self.client_redis_version = "not_used"
            self.server_bridge_version = info.get("version")
            provider = getattr(getattr(trader, 'client', None), '_provider', None)
            transport = getattr(provider, '_transport', None)
            pipe_version = getattr(transport, 'pipe_transport_version', None)
            self.client_pipe_transport_version = pipe_version if type(pipe_version) is str else None
            self.server_pipe_transport_version = info.get('pipe_transport_version')
            self.server_bridge_source_commit = info.get("source_commit")
            self.server_package_dir = info.get("package_dir")
            self.server_rpc_revision = info.get("rpc_revision")
            self.server_manifest_id = info.get("manifest_id")
            self.bridge_version_match = matched
            logger.info('QMT core versions: client pipe=%s SDK=%s; server pipe=%s SDK=%s',
                        self.client_pipe_transport_version or 'unknown', self.client_bridge_version,
                        self.server_pipe_transport_version or 'unknown', self.server_bridge_version)
            self._update_write_ready()
            if not matched:
                raise RuntimeError("core read-only deployment identity mismatch")
            return info
        self.server_bridge_version = None
        self.client_pipe_transport_version = None
        self.server_pipe_transport_version = None
        self.server_bridge_source_commit = None
        self.server_manifest_id = None
        self.server_package_dir = None
        self.server_rpc_revision = None
        self.bridge_version_match = False
        try:
            info = trader.client.call("get_deployment_info") or {}
        except Exception as exc:
            logger.error("Could not read QMT bridge deployment info: %s", exc)
            self._update_write_ready()
            return {}

        server_version = str(info.get("version") or "").strip()
        self.server_bridge_version = server_version or None
        self.server_package_dir = str(info.get("package_dir") or "").strip() or None
        self.server_bridge_source_commit = str(info.get("source_commit") or "").strip() or None
        self.server_manifest_id = str(info.get("manifest_id") or "").strip() or None
        self.server_rpc_revision = str(info.get("rpc_revision") or "").strip() or None

        # v0.3.53's upstream deployment endpoint reports the package path but
        # not a source SHA.  The deployment step writes a small manifest next
        # to that package; read it when the client and server share this host.
        if self.server_package_dir and (
            not self.server_bridge_source_commit or not self.server_manifest_id
        ):
            try:
                manifest_path = Path(self.server_package_dir) / DEPLOYMENT_MANIFEST_NAME
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                self.server_bridge_source_commit = (
                    str(manifest.get("source_commit") or "").strip() or None
                )
                self.server_manifest_id = (
                    str(manifest.get("manifest_id") or "").strip() or None
                )
            except (OSError, ValueError, TypeError) as exc:
                logger.error("Could not read QMT bridge deployment manifest: %s", exc)

        self.bridge_version_match = bool(
            server_version == EXPECTED_BRIDGE_VERSION
            and self.client_bridge_version == EXPECTED_BRIDGE_VERSION
            and self.server_bridge_source_commit == self.client_bridge_source_commit
            and self.server_manifest_id == self.client_manifest_id
        )
        if self.bridge_version_match:
            logger.info(
                "QMT bridge identity matches: client=%s server=%s source_commit=%s manifest=%s rpc_revision=%s",
                self.client_bridge_version,
                self.server_bridge_version,
                self.server_bridge_source_commit,
                self.server_manifest_id,
                self.server_rpc_revision or "unknown",
            )
        else:
            logger.error(
                "QMT bridge identity mismatch: client=%s server=%s client_commit=%s server_commit=%s "
                "client_manifest=%s server_manifest=%s rpc_revision=%s",
                self.client_bridge_version,
                self.server_bridge_version or "unknown",
                self.client_bridge_source_commit,
                self.server_bridge_source_commit or "unknown",
                self.client_manifest_id,
                self.server_manifest_id or "unknown",
                self.server_rpc_revision or "unknown",
            )
        self._update_write_ready()
        return info

    def _update_write_ready(self) -> bool:
        if self._uses_core_readonly() and not getattr(self, "_core_writable", False):
            self.write_ready = False
            self.write_block_reason = "explicit core read-only service; financial methods disabled"
            return False
        if self._uses_core_readonly():
            provider = self._core_provider
            link_reason = self.broker_link_reason()
            reasons = [reason for failed, reason in (
                (not getattr(self, "connected", False), "bridge not connected"),
                (not getattr(self, "bridge_version_match", False), "core identity mismatch"),
                (not settings.TRADING_ENABLED, "TRADING_ENABLED=False"),
                (not provider._armed or provider._latched, "core writes not armed"
                 + ("; core event pipe not connected (known QMT-side startup race: fully restart QMT)"
                    if settings.TRADING_ENABLED and getattr(self, "_core_writable", False)
                    and not provider.events_ready() else "")),
                (bool(link_reason), link_reason or ""),
            ) if failed]
            self.write_ready = not reasons
            self.write_block_reason = "; ".join(reasons)
            return self.write_ready
        reasons = []
        if not getattr(self, "connected", False):
            reasons.append("bridge not connected")
        if not getattr(self, "bridge_version_match", False):
            reasons.append("client/server bridge identity mismatch")
        redis_version = getattr(self, "client_redis_version", "unknown")
        if not _redis_version_allowed(redis_version):
            reasons.append(f"unsupported external redis-py version={redis_version}")
        if not bool(getattr(settings, "TRADING_ENABLED", False)):
            reasons.append("TRADING_ENABLED=False")
        self.write_ready = not reasons
        self.write_block_reason = "; ".join(reasons)
        return self.write_ready

    def broker_link_reason(self) -> str | None:
        """Why QMT is not logged in to the broker counter, None when it is (or the check is not configured)."""
        log_dir = getattr(settings, "QMT_CLIENT_LOG_DIR", "")
        if not log_dir:
            return None
        if self._link_gate is None:
            from .broker_link import BrokerLinkGate
            self._link_gate = BrokerLinkGate(log_dir, self._broker_account_status)
        return self._link_gate.reason()

    def _broker_account_status(self) -> int | None:
        """The core's account status code (0 = logged in); None if it reports nothing."""
        rows = self.trader.client.call("query_account_status", {})
        if not rows:
            return None
        row = rows[0]
        value = row.get("status") if isinstance(row, dict) else getattr(row, "status", None)
        self.last_account_status = int(value) if value is not None else None
        return self.last_account_status

    def submit_block_reason(self) -> str | None:
        """Why an order must not be sent now (None = ok). Used before any reservation is made, so a refusal
        is a durable NOT_SUBMITTED that the caller can treat as a clean failure rather than an unknown send."""
        if self._uses_core_readonly():
            self._update_write_ready()
        if not getattr(self, "connected", False) or not getattr(self, "write_ready", False):
            return f"broker write path not ready: {getattr(self, 'write_block_reason', 'unknown')}"
        return None

    def _assert_write_ready(self) -> None:
        """Fail closed for every order/cancel operation."""

        if self._uses_core_readonly() and not getattr(self, "_core_writable", False):
            raise RuntimeError("core read-only service does not permit financial methods")
        if self._uses_core_readonly():
            self._update_write_ready()  # provider may have disarmed since the last heartbeat
        if getattr(self, "write_ready", False):
            return
        raise RuntimeError(
            "QMT bridge write path is not ready: "
            f"{getattr(self, 'write_block_reason', 'unknown reason')}"
        )

    # Backward-compatible internal name used by the first candidate tests.
    def _assert_bridge_version_match(self) -> None:
        self._assert_write_ready()

    def start(self):
        """启动 QMT 服务并尝试建立连接。"""

        if self._uses_core_readonly():
            self._start_core_readonly()
            return
        logger.info("Starting QMT Service (account=%s)", _mask_account(self.account_id))
        _warn_if_no_client_config()
        try:
            self.trader.register_callback(self)
            self.trader.start()
            self.trader.connect()
            # 订阅账户，后续订单/成交回调才会经 Redis 事件流推回来。
            self.trader.subscribe(self.account)

            # 用 ping 而不是 connect() 的返回值来判定连通。
            self.connected = self.ping()
        except Exception as exc:
            # Newer bridge versions can surface connect() failures directly.
            # Keep HTTP alive and let the normal reconnect loop recover instead
            # of letting FastAPI lifespan return with no reconnect worker.
            logger.error("Initial QMT bridge connection failed: %s", exc)
            self.connected = False
            self._update_write_ready()
            try:
                self.trader.stop()
            except Exception:
                logger.debug("Failed to stop partially-started QMT trader", exc_info=True)

        if self.connected:
            self._refresh_deployment_info()
            logger.info("QMT bridge connected")
        else:
            logger.error("QMT bridge did not answer ping; starting reconnect loop")
            self._start_reconnect()

        self._start_heartbeat()

    def _start_heartbeat(self):
        """启动后台心跳。

        大 QMT 桥跑在 QMT 内置 Python 的策略里，策略被停掉（收盘自动停、人工停、
        QMT 重启）时不会有任何回调通知我们，`connected` 会一直停在 True。所以
        这里主动探活，让 `/health` 说的是实话。
        """

        if self._heartbeat_thread is not None and self._heartbeat_thread.is_alive():
            return
        self._heartbeat_stop.clear()
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop, name="qmt-heartbeat", daemon=True
        )
        self._heartbeat_thread.start()

    def _stop_heartbeat(self):
        self._heartbeat_stop.set()
        if self._heartbeat_thread is not None:
            self._heartbeat_thread.join(timeout=5)
            self._heartbeat_thread = None

    def _poll_asset(self):
        """轮询账户资金，变化了就推一条 ASSET_UPDATE。

        大 QMT 桥接层没有 `on_stock_asset` 回调，资金变动不会自己推过来。
        `ASSET_UPDATE` 是本服务对外承诺的事件类型，与其让它悄悄消失，不如在
        心跳里顺带查一次 —— 心跳线程本来就在跑，多这一次查询没有额外的线程成本。

        只在数值真的变了的时候推，避免每个心跳周期都给所有订阅者发一条相同的
        事件。代价是资金变动从「推送」变成「最多滞后一个心跳周期」，这一点在
        `EventType.ASSET_UPDATE` 的说明里注明了。
        """

        try:
            asset = self.get_assets()
        except Exception as exc:
            logger.debug("asset poll skipped: %s", exc)
            return

        snapshot = (
            _num(getattr(asset, "cash", None)),
            _num(getattr(asset, "market_value", None)),
            _num(getattr(asset, "total_asset", None)),
        )
        if snapshot == self._last_asset_snapshot:
            return
        self._last_asset_snapshot = snapshot

        cash, market_value, total_asset = snapshot
        self.events.publish(
            {
                "type": "ASSET_UPDATE",
                "timestamp": time.time(),
                "data": {
                    "account_id": str(getattr(asset, "account_id", self.account_id)),
                    "cash": cash,
                    "market_value": market_value,
                    "total_asset": total_asset,
                },
            }
        )

    def _heartbeat_loop(self):
        interval = max(5, int(settings.HEALTH_CHECK_INTERVAL))
        while not self._heartbeat_stop.wait(interval):
            alive = self.ping()
            if alive:
                self.connected = True
                if self._uses_core_readonly():
                    self._update_write_ready()
                self._poll_asset()
                continue
            if self.connected:
                # 从“通”掉到“不通”的那一刻才告警并起重连，避免重连期间每个
                # 心跳周期都刷一条同样的日志。
                logger.error("QMT bridge heartbeat lost; marking disconnected")
                self.connected = False
                self.bridge_version_match = False
                self._update_write_ready()
                self.events.publish(
                    {
                        "type": "ERROR",
                        "timestamp": time.time(),
                        "data": {"message": "QMT bridge unreachable, reconnecting..."},
                    }
                )
                self._start_reconnect()

    def stop(self):
        """停止底层 trader、心跳与重连线程，并标记连接断开。"""

        # 先停心跳和重连线程，避免在 trader.stop() 过程中又触发重连
        self._stop_heartbeat()
        self._stop_reconnect()
        if self._uses_core_readonly():
            with self._core_lifecycle_lock:
                try:
                    self._core_provider.stop()
                finally:
                    self.connected = False
                    self.bridge_version_match = False
                    self._update_write_ready()
        else:
            self.trader.stop()
        self.connected = False
        self.bridge_version_match = False
        self._update_write_ready()

    def submit_order(self, order: OrderRequest) -> int:
        """提交订单到 QMT。

        这里不直接关心 HTTP 或 JSON，只接受已经过 Pydantic 校验的 `OrderRequest`。
        """

        if not self.connected:
            raise RuntimeError("QMT not connected")
        self._assert_bridge_version_match()

        # 指定价格走限价；price=0 表示对手方最优价。深市用 xtquant 的 MARKET_PEER_PRICE_FIRST(44)；
        # 沪市用 QMT 传统的"对手价"14：QMT 2.1.33 起沪市拒绝 42~45（消息日志"对手方最优价格委托
        # 无效, 无法下单"，委托不会产生），独立 passorder 测试（2026-10-26）证实 14 按卖一/买一价成交。
        # 不使用裸数字 5，避免把 LATEST_PRICE(5) 误当成对手方最优价。
        if float(order.price) > 0:
            price_type = xtconstant.FIX_PRICE
        elif order.stock_code.upper().endswith(".SH"):
            price_type = SH_PEER_PRICE
        else:
            price_type = xtconstant.MARKET_PEER_PRICE_FIRST
        _warn_if_will_be_split(order.stock_code, int(order.volume))

        order_id = self.trader.order_stock(
            self.account,
            order.stock_code,
            order.direction.value,
            int(order.volume),
            price_type,
            order.price,
            order.strategy_id,
            order.order_remark,
        )
        _warn_if_not_settled(order_id, order.stock_code)
        return order_id

    def get_assets(self):
        """获取账户资产。

        返回值是 xtquant 返回的资产对象。
        """

        if not self.connected:
            raise RuntimeError("QMT not connected")
        assets = self.trader.query_stock_asset(self.account)
        if assets is None:
            raise RuntimeError("QMT asset query unavailable")
        return assets

    def get_hk_positions(self) -> Dict[str, Dict]:
        """港股通持仓（只读），按通道分别返回：{通道: {"rows": [...], "at": 时刻} 或 {"error": 原因, "at": 时刻}}。

        同一账号按 HUGANGTONG/SHENGANGTONG 类型查，一侧失败不影响另一侧的结果。旧核心拒绝非 STOCK
        类型。交易侧的港股代码带通道后缀（00981.HGT 沪港通、.SGT 深港通），统一成 .HK，原代码留在
        raw_code。查回来只要有一行是别的后缀（.SH/.SZ 等），就说明核心把它当股票账户答了，该通道按
        错误处理，绝不把 A 股当港股显示。这是可选的只读查询：单个通道的异常在这里就地记下，不走全局
        断连处理；真断连由心跳发现。"""
        accounts = getattr(getattr(self, "_core_provider", None), "hk_accounts", None)
        if not self._uses_core_readonly() or not accounts:
            raise RuntimeError("HK Connect positions need the core backend")
        result = {}
        for kind, account in accounts:
            try:
                rows = []
                for row in self.get_positions(account):
                    head, _, suffix = row["stock_code"].rpartition(".")
                    if suffix not in ("HK", "HGT", "SGT") or not head:
                        raise _NotHongKong(f".{suffix}")
                    rows.append({**row, "stock_code": head + ".HK", "raw_code": row["stock_code"],
                                 "account_type": kind})
                result[kind] = {"rows": rows, "at": time.time()}
            except Exception as exc:
                logger.debug("HK Connect %s positions unavailable", kind, exc_info=True)
                result[kind] = {"error": _hk_error_text(exc), "at": time.time()}
        return result

    def get_positions(self, account=None) -> List[Dict]:
        """获取持仓列表，并统一整理成字典列表。"""

        if not self.connected:
            raise RuntimeError("QMT not connected")

        # 注意：query_stock_position(account, code) 只返回单只股票持仓，
        # query_stock_positions(account) 才返回全部持仓列表。
        try:
            positions = self.trader.query_stock_positions(account or self.account)
        except ValueError as exc:
            # 0.3.40+ deliberately raises when a required POSITION field is
            # missing.  That is a server-data integrity failure, not a client
            # parameter error; normalize it to the unavailable family so the
            # router returns HTTP 503 rather than HTTP 422.
            raise RuntimeError(f"QMT position data unavailable: {exc}") from exc
        if positions is None:
            raise RuntimeError("QMT position query unavailable")
        if not isinstance(positions, (list, tuple)):
            raise RuntimeError("QMT position data unavailable: response is not a list")

        result = []
        seen_codes = set()
        try:
            for p in positions:
                code = str(p.stock_code or "").strip().upper()
                quantity = int(p.volume)
                sellable = int(p.can_use_volume)
                open_price = float(p.open_price)
                market_value = float(p.market_value)
                if not code or code in seen_codes:
                    raise ValueError("missing or duplicate stock_code")
                if (quantity < 0 or sellable < 0 or sellable > quantity
                        or float(p.volume) != quantity
                        or float(p.can_use_volume) != sellable):
                    raise ValueError("invalid position quantities")
                if not math.isfinite(open_price) or not math.isfinite(market_value):
                    raise ValueError("non-finite position price or value")
                seen_codes.add(code)
                result.append({
                    "account_id": getattr(p, "account_id", self.account_id),
                    "stock_code": code,
                    "volume": quantity,
                    "can_use_volume": sellable,
                    "open_price": open_price,
                    "market_value": market_value,
                })
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError(f"QMT position data unavailable: {exc}") from exc
        return result

    def get_market_data(self, stock_code: str, count: int = 10, start_time: str = None, end_time: str = None, download: bool = False, period: str = "1d", dividend_type: str = "front", fill_data: bool = True, subscribe=None):
        """获取单只证券行情，并整理为 JSON 友好的 bars 结构。

        走的是 `get_market_data_ex()` 而不是同名的 `get_market_data()`：后者在
        大 QMT 上**恒返回空表**（换字段、换复权、显式时间区间、count=-1 都试过，
        一律是 Empty DataFrame），终端自己也会提示「接口版本较老，推荐使用
        get_market_data_ex 替代」。

        两者的表还是转置关系：

            MiniQMT   data[字段] -> 表(行=股票, 列=时间)   取值 .loc[code, col]
            大 QMT    data[代码] -> 表(行=时间, 列=字段)   按行读

        对外返回的 bars 结构保持不变，SDK 侧无感。
        """

        xtdata = self._market_data_source("get_market_data_ex")
        core_query = self._core_bar_query(period, count, start_time, end_time, download,
                                          [stock_code], dividend_type, fill_data, subscribe)
        if core_query == "prepared":
            return {"stock_code": stock_code, "bars": [], "dividend_type": dividend_type,
                    "fill_data": fill_data}
        if core_query:
            download = False  # already prepared by the core

        period = _validate_period(period)
        start_time = _validate_time_str("start_time", start_time)
        end_time = _validate_time_str("end_time", end_time)

        # 分钟级别数据需要先下载历史数据
        if period in ["1m", "5m"] and not download and not core_query:
            logger.info("%s data needs history; auto-enabling download for %s", period, stock_code)
            download = True

        if download:
            # 下载动作与查询动作解耦是为了兼顾：
            # - 初次拉分钟线时先补历史
            # - 后续查询仍走统一接口
            download_start = _download_start_for(period, count, start_time)
            download_end = end_time if end_time else ""
            logger.info(
                "Downloading %s history for %s from %s to %s",
                period, stock_code, download_start, download_end,
            )
            # dividend_type 必须和随后的查询一致，否则复权缓存不命中。
            xtdata.download_history_data(
                stock_code=stock_code,
                period=period,
                start_time=download_start,
                end_time=download_end,
                dividend_type=dividend_type,
            )
            if count == 0:
                return {"stock_code": stock_code, "bars": [], "dividend_type": dividend_type,
                        "fill_data": fill_data}

        data = self._read_bars_preparing_once(
            xtdata, core_query, period,
            # 多要一根盖过分钟线切换的空窗，见 _fetch_count_for
            count if core_query else _fetch_count_for(count),
            # 分钟线光给 count 只取得到今天，见 _query_start_for
            (start_time or "") if core_query else _query_start_for(period, count, start_time or ""),
            end_time if end_time else "",
            [stock_code],
            field_list=_BAR_FIELDS,
            dividend_type=dividend_type,
            fill_data=fill_data,
            **({"subscribe": subscribe} if subscribe is not None else {}),
        )

        if data is None:
            # 桥完全没应答，这才是服务故障。
            raise RuntimeError("QMT market data unavailable")

        frame = data.get(stock_code)
        if frame is None or not len(frame):
            # **查不到数据不是服务故障。**
            #
            # 这里原来抛的是含 "unavailable" 的 RuntimeError，被 `_call_api` 映射
            # 成 **503**，而 SDK 对 5xx 会重试 `max_retries` 次 —— 于是一个空区间
            # 要白占桥的 QMT 主线程三遍，最后还是失败。实测 2026-09-09：日期格式
            # 写错（`start_time=not-a-date`）、日期区间倒置，都会落到这条。
            #
            # 而 `get_market_data_ex()`（批量那条路）对同样的情况是**回空表 + 打
            # 告警**。同一件事两个端点两种行为，调用方要写两套处理。这里对齐到
            # 批量那边：空结果就是空结果，200 + 空 bars。
            logger.warning(
                "%s %s data empty (start=%r end=%r count=%s) -- returning an "
                "empty bar list; check the code and the date range",
                stock_code, period, start_time, end_time, count,
            )
            return {"stock_code": stock_code, "dividend_type": dividend_type,
                    "fill_data": fill_data, "bars": []}

        # 终端不一定给全所要的字段（例如 ETF 没有 settle），缺列时给 None 而不是
        # 补 0 —— 「没有这个数」和「这个数是 0」在行情里是两回事。
        columns = set(frame.columns)
        result: List[Dict] = []

        for _, row in frame.iterrows():
            result.append(
                {
                    "time": _num(row.get("time"), int),
                    "open": _num(row.get("open")),
                    "high": _num(row.get("high")),
                    "low": _num(row.get("low")),
                    "close": _num(row.get("close")),
                    "volume": _num(row.get("volume")),
                    "amount": _num(row.get("amount")),
                    "preClose": _num(row.get("preClose")) if "preClose" in columns else None,
                    "suspendFlag": _num(row.get("suspendFlag"), int) if "suspendFlag" in columns else None,
                    "settle": _num(row.get("settle")) if "settle" in columns else None,
                    "open_interest": _num(row.get("openInterest"), int) if "openInterest" in columns else 0,
                }
            )
        # 上面多要了一根，这里截回调用方要的根数
        if count > 0:
            result = result[-count:]
        return {"stock_code": stock_code, "dividend_type": dividend_type,
                "fill_data": fill_data, "bars": result}

    def get_tick_data(self, stock_code: str):
        """获取最新 Tick（**只有一条**，不是序列）。

        原来的签名带一个 `count=100`，但从来没被用到 —— `get_full_tick()` 返回的
        就是每只票当前的那一个快照。参数留着只会让人以为能取到 100 条历史 tick，
        路由层和 SDK 也都没传过它，删掉。要 tick 序列请用分钟线。
        """

        xtdata = self._market_data_source("get_full_tick")
        tick = xtdata.get_full_tick([stock_code])
        if not tick:
            return {}
        data = tick.get(stock_code)
        if not data:
            return {}
        # 直接返回 xtdata 原始字段名，方便对照 xtdata 文档
        return data

    def get_sector_list(self):
        """获取板块列表（大 QMT 上是降级能力）。

        大 QMT 进程里枚举不到终端的真实板块表 —— 原生 xtdata SDK 连不上行情
        服务，`ContextInfo` 也没有这个方法。不显式要兜底的话桥会直接抛错。

        `allow_fallback=True` 拿到的是一组写死的常用板块名（沪深A股/科创板/
        创业板 等 13 个），**不是**终端里的真实板块列表，用户自建的板块永远不会
        出现。这些名字仍然可以正常喂给 `get_stock_list_in_sector()`。
        """

        xtdata = self._market_data_source("get_sector_list")
        if self._uses_core_readonly():
            return xtdata.get_sector_list()
        return xtdata.get_sector_list(allow_fallback=True)

    def get_stock_list_in_sector(self, sector_name: str):
        """获取指定板块下的证券列表。"""

        xtdata = self._market_data_source("get_stock_list_in_sector")
        return xtdata.get_stock_list_in_sector(sector_name)

    def call_readonly_rpc(self, method: str, params: dict | None = None, *, deadline_mono=None):
        """调用 core 只读扩展 RPC 方法（不涉及账户或交易）。"""
        from ...pipe_control import EXTENDED_READ_METHODS, ExtendedReadUnavailable

        if type(method) is not str or method not in EXTENDED_READ_METHODS:
            raise ValueError("unsupported extended read method")
        if self._uses_core_readonly() and not self.connected:
            raise ExtendedReadUnavailable()
        xtdata = self._market_data_source("call_readonly_rpc")
        call = getattr(xtdata, "call_readonly_rpc", None)
        if not callable(call):
            raise ExtendedReadUnavailable("extended reads require a core provider")
        return call(method, params, deadline_mono=deadline_mono)

    def get_etf_info_ext(self, code: str, *, deadline_mono=None):
        return self.call_readonly_rpc("get_etf_info_ext", {"code": code}, deadline_mono=deadline_mono)

    def get_industry_of_stock(self, code: str, standard: str = "SW", *, deadline_mono=None):
        return self.call_readonly_rpc("get_industry_info", {"mode": "stock", "code": code, "standard": standard}, deadline_mono=deadline_mono)

    def get_industry_members(self, industry: str, *, deadline_mono=None):
        return self.call_readonly_rpc("get_industry_info", {"mode": "members", "industry": industry}, deadline_mono=deadline_mono)

    def get_sector_tree(self, sector: str = "", *, deadline_mono=None):
        return self.call_readonly_rpc("get_sector_tree", {"sector": sector}, deadline_mono=deadline_mono)

    def get_index_weight(self, index_code: str, stock_code: str, *, deadline_mono=None):
        return self.call_readonly_rpc("get_index_weight", {"index_code": index_code, "stock_code": stock_code}, deadline_mono=deadline_mono)

    def get_turnover_rate(self, stock_list: list[str], start_time: str, end_time: str, *, deadline_mono=None):
        return self.call_readonly_rpc(
            "get_turnover_rate",
            {"stock_list": list(stock_list), "start_time": start_time, "end_time": end_time},
            deadline_mono=deadline_mono,
        )

    def get_holders(self, mode: str, stock_list: list[str], start_time: str, end_time: str, holder_type: str = "holder", *, deadline_mono=None):
        payload = {
            "mode": mode,
            "stock_list": list(stock_list),
            "start_time": start_time,
            "end_time": end_time,
        }
        if mode == "top10":
            payload["holder_type"] = holder_type
        return self.call_readonly_rpc("get_holders", payload, deadline_mono=deadline_mono)

    def get_option_info(self, mode: str, *, deadline_mono=None, **kwargs):
        payload = {"mode": mode}
        payload.update(kwargs)
        return self.call_readonly_rpc("get_option_info", payload, deadline_mono=deadline_mono)

    def get_future_info(self, code: str, *, deadline_mono=None):
        return self.call_readonly_rpc("get_future_info", {"code": code}, deadline_mono=deadline_mono)

    def get_quote_extended(self, code: str, *, deadline_mono=None):
        return self.call_readonly_rpc("get_quote_extended", {"code": code}, deadline_mono=deadline_mono)

    def get_history_meta(self, mode: str, *, deadline_mono=None, **kwargs):
        payload = {"mode": mode}
        payload.update(kwargs)
        return self.call_readonly_rpc("get_history_meta", payload, deadline_mono=deadline_mono)

    def get_ipo_info_ext(self, ipo_type: str = "", *, deadline_mono=None):
        return self.call_readonly_rpc("get_ipo_info_ext", {"ipo_type": ipo_type}, deadline_mono=deadline_mono)

    def get_instrument_detail(self, stock_code: str):
        """获取证券基础信息，查不到返回 None。

        查不到**不是**服务故障。这里原来抛的是含 "unavailable" 的 RuntimeError，
        被路由层映射成 503，于是 SDK 的 5xx 重试逻辑会把同一个不存在的代码重试
        三遍 —— 每一遍都白占桥的主线程，而结果永远不会变。路由层现在把 None
        翻成 404。
        """

        xtdata = self._market_data_source("get_instrument_detail")
        detail = xtdata.get_instrument_detail(stock_code) or None
        # An unknown HK code (08083.HK) comes back as a dict whose fields are all None.
        if isinstance(detail, dict) and all(v is None for v in detail.values()):
            return None
        return detail

    def get_trading_calendar(
        self,
        market: str = "SH",
        start_time: str = "",
        end_time: str = "",
    ) -> list[str]:
        """获取指定市场交易日历（含节假日与周末的精确跳过）。

        - market      SH / SZ（xtdata 目前只支持这两个）
        - start_time  '20200101' 8 位字符串，为空表示历史起点
        - end_time    '20261231' 8 位字符串，为空表示当前时间
        - 返回        8 位日期字符串 list
        """

        xtdata = self._market_data_source("get_trading_calendar")

        try:
            dates = xtdata.get_trading_calendar(market, start_time, end_time)
        except Exception as exc:
            raise RuntimeError(f"QMT holiday calendar unavailable: {exc}") from exc
        if dates is None:
            raise RuntimeError("QMT calendar query unavailable")
        return [_as_yyyymmdd(value) for value in dates]

    def get_trading_dates(self, market: str, start_time: str, end_time: str) -> list[str]:
        """Use native historical sessions without downloading/predicting holidays."""
        xtdata = self._market_data_source("get_trading_dates")

        tz = ZoneInfo("Asia/Shanghai")
        if end_time > datetime.now(tz).strftime("%Y%m%d"):
            raise RuntimeError("QMT historical calendar unavailable for future dates")
        dates = xtdata.get_trading_dates(market, start_time, end_time, -1)
        if dates is None:
            raise RuntimeError("QMT historical calendar unavailable")
        # 大 QMT 回的是 'YYYYMMDD' 字符串，MiniQMT 回的是毫秒时间戳。原来这里写死
        # 了除以 1000，碰上字符串会直接 TypeError。
        return [_as_yyyymmdd(value) for value in dates]

    def cancel_order(self, order_id: str):
        """撤单。

        **不要把 order_id 转成 int。** 它不总是数字：A 股的合同编号形如
        '204'，港股通回来的是 'xt1090521403'。`cancel_order_stock` 本来就收
        字符串，桥内部的 `_resolve_order_sys_id` 会在 OrderId / int / 字符串
        三种形态间还原出券商真正认的那个 合同编号 —— 我们只要原样递过去。
        转 int 会让港股撤单永远失败。
        """

        if not self.connected:
            raise RuntimeError("QMT not connected")
        sys_id = str(order_id).strip()
        if not sys_id:
            raise ValueError("order_id must not be empty")
        self._assert_bridge_version_match()
        return self.trader.cancel_order_stock(self.account, sys_id)

    def query_orders(self, cancelable_only: bool = False):
        """查询委托列表，并整理成可 JSON 序列化的结构。"""

        if not self.connected:
            raise RuntimeError("QMT not connected")
        orders = self.trader.query_stock_orders(self.account, cancelable_only)
        if orders is None:
            raise RuntimeError("QMT order query unavailable")
        return [_order_to_dict(o) for o in orders]

    def query_order(self, order_id: str):
        """查单笔委托，查不到返回 None。

        底层没有单笔查询，是拉全量再筛 —— 成本和 `query_orders()` 一样
        （实测约 120ms），所以别拿它在循环里逐笔查。
        """

        if not self.connected:
            raise RuntimeError("QMT not connected")
        wanted = str(order_id).strip()
        order = self.trader.query_stock_order(self.account, wanted)
        return _order_to_dict(order) if order is not None else None

    def query_trades(self):
        """查询成交列表，并整理成可 JSON 序列化的结构。"""

        if not self.connected:
            raise RuntimeError("QMT not connected")
        trades = self.trader.query_stock_trades(self.account)
        if trades is None:
            raise RuntimeError("QMT trade query unavailable")
        return [_trade_to_dict(t) for t in trades]

    # --- 扩展能力 ---
    def get_divid_factors(self, stock_code: str, date: str | None = None):
        """获取分红送转因子。

        大 QMT 回的是 `{毫秒时间戳字符串: [7 个因子]}`，不是 MiniQMT 的
        DataFrame。对外仍然吐 `{columns, rows, index, count}`，列名按 MiniQMT
        的顺序补回去，这样 SDK 侧看不出差别。
        """

        xtdata = self._market_data_source("get_divid_factors")
        if self._uses_core_readonly():
            # One day, or the full native list when no date is given.
            raw = xtdata.get_divid_factors(stock_code, date or "", date or "")
        elif date is not None:
            raw = xtdata.get_divid_factors(stock_code, date, date)
        else:
            raw = xtdata.get_divid_factors(stock_code)
        if raw is None:
            raise RuntimeError(f"QMT dividend query unavailable for {stock_code}")
        if not len(raw):
            return {"columns": [], "rows": [], "index": [], "count": 0}

        # 万一哪天底层换回 DataFrame，这条路径继续走原来的处理。
        if hasattr(raw, "columns") and hasattr(raw, "values"):
            return {
                "columns": list(raw.columns),
                "rows": raw.values.tolist(),
                "index": [(i.strftime("%Y%m%d") if self._uses_core_readonly() and hasattr(i, "strftime")
                           else _as_yyyymmdd(i)) for i in raw.index],
                "count": len(raw),
            }

        def _key(k):
            # 键是毫秒时间戳字符串，按数值排序才是时间序；万一哪天不是纯数字，
            # 退回字符串排序，也不要让整个接口炸掉。
            text = str(k)
            return (0, int(text), "") if text.lstrip("-").isdigit() else (1, 0, text)

        index = sorted(raw, key=_key)
        rows = [[_num(v) for v in raw[k]] for k in index]
        width = max((len(r) for r in rows), default=0)
        columns = list(_DIVID_COLUMNS[:width])
        columns += [f"col{i}" for i in range(len(columns), width)]
        return {
            "columns": columns,
            "rows": rows,
            "index": [_as_yyyymmdd(k) for k in index],
            "count": len(rows),
        }

    def get_market_data_ex(self, field_list: List[str] = None, stock_list: List[str] = None, period: str = "1d", start_time: str = "", end_time: str = "", count: int = -1, dividend_type: str = "front", fill_data: bool = True, download: bool = False, subscribe=None):
        """获取批量行情，并转换成按股票分组的 JSON 结构。

        返回结构示意：

        {
            "600000.SH": [{"time": ..., "open": ..., "close": ...}, ...],
            "600036.SH": [...]
        }

        **分钟线要先预热。** 日线终端有全量数据，随查随有；分钟线则只有终端下载
        过的标的才查得到，没下载过的会返回空列表（实测连查三次都是空，不是重试
        能解决的）。首次对一批新标的取分钟线时传 `download=True` 预热一次，之后
        常规轮询就不用带了。

        **只给 count 的分钟线原本只能取到今天**（`1m count=500` 实测回 241 根，
        就是当天全部）。这里会替调用方折算一个起点，让 count 真正生效，
        见 `_query_start_for`。日线不受影响。

        **`fill_data=True`（默认）会在标的还不存在的日子上编出 K 线**：跨上市日
        的区间里，上市前那几天是 O=H=L=C=0、量 0。取历史区间做回测请传
        `fill_data=False`。见 `_warn_if_placeholder_bars`。
        """

        xtdata = self._market_data_source("get_market_data_ex")
        core_query = self._core_bar_query(period, count, start_time, end_time, download,
                                          stock_list, dividend_type, fill_data, subscribe)
        if core_query == "prepared":
            return {}
        if core_query:
            download = False  # already prepared by the core

        period = _validate_period(period)
        start_time = _validate_time_str("start_time", start_time)
        end_time = _validate_time_str("end_time", end_time)

        if not field_list:
            field_list = ["time", "open", "high", "low", "close", "volume", "amount"]

        if not stock_list:
            return {}

        # 分钟线光给 count 取不到今天以外的数据，替调用方补一个起点。
        query_start = start_time if core_query else _query_start_for(period, count, start_time)

        # 默认不逐只预下载：大 QMT 的下载要占用策略主线程，一次批量查询里对每只
        # 标的各发一次下载会把主线程按住很久（实测单只 1m 要 5~13 秒）。终端已经
        # 有的数据查询直接读得到，所以常规轮询不该付这个代价。
        #
        # 但终端**没有**某只票的分钟数据时，这里会静默返回空表 —— 策略拿不到价格
        # 却看不出原因。所以给一个显式的 download 开关，供启动时预热用；平时仍然
        # 关着。
        if download:
            for stock in stock_list:
                try:
                    xtdata.download_history_data(
                        stock_code=stock,
                        period=period,
                        start_time=_download_start_for(period, count, start_time),
                        end_time=end_time or "",
                        dividend_type=dividend_type,
                    )
                except Exception as exc:
                    logger.warning("prefetch failed for %s (%s): %s", stock, period, exc)

        data = self._read_bars_preparing_once(
            xtdata, core_query, period,
            # 同上，多要一根盖过分钟线切换的空窗
            count if core_query else _fetch_count_for(count),
            query_start, end_time, stock_list,
            field_list=field_list,
            dividend_type=dividend_type,
            fill_data=fill_data,
            **({"subscribe": subscribe} if subscribe is not None else {}),
        )
        if data is None:
            raise RuntimeError("QMT batch market data unavailable")

        # 大 QMT 直接按代码分组返回，每只一张表（行=时间、列=字段），
        # 所以这里只需按行摊平，不必再做矩阵转置。
        result = {}

        for stock in stock_list:
            frame = data.get(stock)
            if frame is None or not len(frame):
                result[stock] = []
                continue

            columns = set(frame.columns)
            rows = []
            for _, row in frame.iterrows():
                bar = {}
                for field in field_list:
                    if field in columns:
                        # 整数语义的字段统一成 int，其余保留原本类型（cast=None
                        # 只拆 numpy 包装并把 NaN 归成 None）。
                        cast = int if field in _INT_BAR_FIELDS else None
                        bar[field] = _num(row.get(field), cast)
                if bar:
                    rows.append(bar)
            result[stock] = rows[-count:] if count > 0 else rows
            _warn_if_placeholder_bars(stock, result[stock])

        # 空结果要留痕。策略每个 tick 批量取分钟线，某只票没预热就是一直空表，
        # 而空表和「这只票今天没交易」长得一样 —— 不出声的话排查时无从下手。
        empty = [s for s, rows in result.items() if not rows]
        if empty:
            logger.warning(
                "batch %s data empty for %d/%d symbols: %s%s",
                period, len(empty), len(stock_list), empty[:5],
                " ..." if len(empty) > 5 else "",
            )

        return result

    # --- Callbacks ---
    def _roll_dedup_day(self) -> None:
        """换日时清空推送去重集合。

        每个进入去重逻辑的入口都先调一次。服务通常跨夜长驻，不清理的话集合会
        一直涨；但真正的问题不是内存 —— 是 order_id 每日重编号，昨天的编号会
        把今天的同号委托挡在补推之外。
        """

        # Older in-memory instances and isolated adapters may predate these fields.
        if not hasattr(self, "_push_lock"):
            self._push_lock = threading.RLock()
        with self._push_lock:
            if not hasattr(self, "_pushed_order_states"):
                self._pushed_order_states = {}
            today = _today()
            if today != self._dedup_day:
                logger.info(
                    "Trading day rolled %s -> %s; clearing push dedup sets (%d orders, %d trades)",
                    self._dedup_day, today,
                    len(self._pushed_order_ids), len(self._pushed_trade_keys),
                )
                self._pushed_order_ids.clear()
                self._pushed_order_states.clear()
                self._pushed_trade_keys.clear()
                self._dedup_day = today

    def _publish_order(self, order, *, replay: bool = False) -> bool:
        """Publish a complete order; core observer events remain hints only."""
        if self._uses_core_readonly():
            self.events.publish({"type": "CORE_EXEC_HINT", "timestamp": time.time(),
                                 "source_event": "order", "evidence": "hint_only",
                                 "data": _order_to_dict(order)})
            return True
        data = _order_to_dict(order)
        data["status"] = data["order_status"]
        data["volume"] = data["order_volume"]
        self._roll_dedup_day()
        with self._push_lock:
            order_id = data["order_id"]
            # The ID set is retained for compatibility and day/reset bookkeeping.
            previous = (self._pushed_order_states.get(order_id)
                        if order_id in self._pushed_order_ids else None)
            if replay and previous is not None:
                if previous == data:
                    return False
                # A query may race a newer live callback. Never replay a working
                # snapshot over a terminal one or reduce known executed volume.
                if (previous["order_status"] in TERMINAL_ORDER_STATUS
                        and data["order_status"] not in TERMINAL_ORDER_STATUS):
                    return False
                before_volume = previous.get("traded_volume")
                after_volume = data.get("traded_volume")
                if (before_volume is not None and after_volume is not None
                        and after_volume < before_volume):
                    return False
            self.events.publish({"type": "ORDER_UPDATE", "timestamp": time.time(), "data": data})
            self._pushed_order_ids.add(order_id)
            self._pushed_order_states[order_id] = dict(data)
            return True

    def _publish_trade(self, trade, *, replay: bool = False) -> bool:
        """Use the full trade contract; core observer events remain hints only."""
        if self._uses_core_readonly():
            self.events.publish({"type": "CORE_EXEC_HINT", "timestamp": time.time(),
                                 "source_event": "trade", "evidence": "hint_only",
                                 "data": _trade_to_dict(trade)})
            return True
        data = _trade_to_dict(trade)
        key = _trade_key(trade)
        self._roll_dedup_day()
        with self._push_lock:
            if replay and key in self._pushed_trade_keys:
                return False
            self.events.publish({"type": "TRADE_REPORT", "timestamp": time.time(), "data": data})
            self._pushed_trade_keys.add(key)
            return True

    def on_stock_order(self, order):
        """订单状态更新回调。

        注意这里不直接做网络发送，而是先写入线程安全队列，
        再由 WebSocket 端去消费，避免回调线程和异步发送逻辑直接耦合。
        """

        # Live callbacks are never suppressed by replay deduplication.
        self._publish_order(order)

    def on_stock_trade(self, trade):
        """成交回报回调。"""

        self._publish_trade(trade)

    def on_stock_asset(self, asset):
        """资金变动回调。

        当账户资金发生变化（如下单冻结、成交扣款等）时触发。

        注意：**大 QMT 桥接层没有这个回调**（`XtQuantTraderCallback` 上不存在
        `on_stock_asset`），所以经桥运行时它不会被调用，`ASSET_UPDATE` 事件也就
        不会出现在 WebSocket 流里。方法先保留 —— 消费方要拿资金变动，目前只能
        轮询 `GET /assets`。
        """

        logger.info(
            "Asset update: account=%s, cash=%s, total_asset=%s",
            _mask_account(getattr(asset, "account_id", "")),
            getattr(asset, "cash", ""),
            getattr(asset, "total_asset", ""),
        )
        event = {
            "type": "ASSET_UPDATE",
            "timestamp": time.time(),
            "data": {
                "account_id": str(getattr(asset, "account_id", "")),
                "cash": getattr(asset, "cash", 0.0),
                "market_value": getattr(asset, "market_value", 0.0),
                "total_asset": getattr(asset, "total_asset", 0.0)
            }
        }
        self.events.publish(event)

    def on_order_error(self, order_error):
        """下单失败回调。

        QMT 拒绝委托时触发，例如余额不足、代码无效、超出涨跌停等。
        """

        raw_msg = getattr(order_error, "error_msg", "")
        error_id, error_text = _parse_counter_error(
            getattr(order_error, "error_id", 0), raw_msg)
        logger.warning("Order error: order_id=%s, error_id=%s, error_msg=%s",
                       getattr(order_error, "order_id", ""), error_id, raw_msg)
        event = {
            "type": "ORDER_ERROR",
            "timestamp": time.time(),
            "data": {
                "order_id": str(getattr(order_error, "order_id", "")),
                # 柜台真实错误码；桥给的原值恒为 2147483647，见 _parse_counter_error
                "error_id": error_id,
                # 简短描述，如「证券可用数量不足」；解析不出来时是空串
                "error_text": error_text,
                # 柜台原文，含参数明细，排查时有用
                "error_msg": raw_msg,
                "strategy_name": getattr(order_error, "strategy_name", ""),
                "order_remark": getattr(order_error, "order_remark", "")
            }
        }
        if self._uses_core_readonly():
            event.update(type="CORE_EXEC_HINT", source_event="order_error", evidence="hint_only")
        self.events.publish(event)

    def on_cancel_error(self, cancel_error):
        """撤单失败回调。

        QMT 拒绝撤单时触发，例如订单已成交、订单不存在等。
        """

        raw_msg = getattr(cancel_error, "error_msg", "")
        error_id, error_text = _parse_counter_error(
            getattr(cancel_error, "error_id", 0), raw_msg)
        logger.warning("Cancel error: order_id=%s, error_id=%s, error_msg=%s",
                       getattr(cancel_error, "order_id", ""), error_id, raw_msg)
        event = {
            "type": "CANCEL_ERROR",
            "timestamp": time.time(),
            "data": {
                "order_id": str(getattr(cancel_error, "order_id", "")),
                "order_sysid": getattr(cancel_error, "order_sysid", ""),
                "error_id": error_id,
                "error_text": error_text,
                "error_msg": raw_msg
            }
        }
        if self._uses_core_readonly():
            event.update(type="CORE_EXEC_HINT", source_event="cancel_error", evidence="hint_only")
        self.events.publish(event)

    def on_disconnected(self):
        """QMT 断连回调。

        标记断连状态并通知 WebSocket 客户端，
        同时启动后台重连线程自动恢复连接。
        """

        logger.warning("QMT Disconnected, starting auto-reconnect...")
        self.connected = False
        self.bridge_version_match = False
        self._update_write_ready()
        self.events.publish({"type": "ERROR", "data": {"message": "Disconnected, reconnecting..."}})
        self._start_reconnect()

    # --- 重连机制 ---
    def _start_reconnect(self):
        """启动后台重连线程（如果尚未启动）。"""

        if self._reconnect_thread is not None and self._reconnect_thread.is_alive():
            # 重连线程已经在跑了，不重复启动
            return
        self._reconnect_stop.clear()
        self._reconnect_thread = threading.Thread(
            target=self._reconnect_loop,
            name="qmt-reconnect",
            daemon=True
        )
        self._reconnect_thread.start()

    def _stop_reconnect(self):
        """停止重连线程。"""

        self._reconnect_stop.set()
        if self._reconnect_thread is not None:
            self._reconnect_thread.join(timeout=5)
            if self._uses_core_readonly() and self._reconnect_thread.is_alive():
                # Retain ownership until the blocked bounded candidate returns
                # and observes the stop flag, rather than losing its thread.
                return
            self._reconnect_thread = None

    def _reconnect_loop(self):
        """后台重连循环。

        每 5 秒尝试一次重连，直到成功或服务被停止。
        重连成功后自动补充查询断连期间的委托和成交。
        """
        if self._uses_core_readonly():
            self._reconnect_core_readonly()
            return

        attempt = 0
        reconnect_interval = 5  # 重试间隔（秒）

        while not self._reconnect_stop.is_set():
            attempt += 1
            logger.info("Reconnect attempt %d (waiting %ss)...", attempt, reconnect_interval)

            # 等待重试间隔（可被 stop 提前中断）
            if self._reconnect_stop.wait(reconnect_interval):
                break

            if self._reconnect_stop.is_set():
                break

            # 这一轮新建的 trader。接管成功后置回 None，`finally` 据此判断要不要
            # 把它停掉 —— 见循环末尾。
            new_trader = None
            try:
                # 每次重连需要创建新的 trader 实例
                # 因为旧连接的 trader 对象可能已经处于无效状态
                self.session_id = int(time.time())
                new_trader = XtQuantTrader(self.mini_qmt_path, self.session_id)
                new_trader.register_callback(self)
                new_trader.start()
                new_trader.connect()

                # connect() 恒返回 0，用 ping 判定桥是否真的回来了；否则重连会
                # 在桥仍然死着的时候立刻“成功”，把服务标成可用。
                try:
                    alive = bool((new_trader.client.call("ping") or {}).get("pong"))
                except Exception:
                    alive = False

                if alive:
                    new_trader.subscribe(self.account)
                    # Keep the version gate synchronized with the trader that
                    # is about to be adopted, not the failed old connection.
                    self._refresh_deployment_info(new_trader)
                    # 替换旧 trader
                    try:
                        self.trader.stop()
                    except Exception:
                        pass
                    self.trader = new_trader
                    self.connected = True
                    self._update_write_ready()
                    logger.info("QMT reconnected successfully after %d attempts.", attempt)

                    # 通知 WebSocket 客户端已恢复
                    self.events.publish({
                        "type": "INFO",
                        "data": {"message": "Reconnected", "attempts": attempt}
                    })

                    # 补充查询断连期间的委托和成交
                    self._sync_missed_orders()
                    # 已经接管，别在 finally 里把它停掉
                    new_trader = None
                    break
                else:
                    logger.warning("Reconnect attempt %d failed: bridge did not answer ping", attempt)
            except Exception as e:
                logger.warning("Reconnect attempt %d failed with exception: %s", attempt, e)
            finally:
                # **没接管的 trader 必须停掉。**
                #
                # 原来只有 `else` 分支停，`except` 分支不停 —— 而桥死掉时 ping 抛的
                # 正是异常（`redis rpc timeout`），走的就是不停的那条。每次尝试于是
                # 漏下一个 trader：它的回调还注册在 self 上，它的 Redis 消费线程还活着。
                #
                # 实测 2026-09-08：桥断了 42 分钟，530 次重连里 278 次走 except，
                # 泄漏 278 个 trader。桥恢复后**每一条委托/成交事件都被推 279 遍**
                # （278 个泄漏的 + 1 个在用的），把下游 policy 的事件队列瞬间灌到
                # 1100+ 条，真正的成交记录排在后面几分钟都写不进库。进程当时
                # 308 个线程、551 条 Redis 连接。
                #
                # `finally` 而不是在两个分支里各写一遍：新增分支时不会再漏掉。
                if new_trader is not None:
                    try:
                        new_trader.stop()
                    except Exception:
                        pass

    def _sync_missed_orders(self) -> bool:
        """重连后补充查询当日委托和成交。

        QMT 断连期间发生的委托状态变化和成交不会通过回调补发，
        但 query_stock_orders / query_stock_trades 返回的是当日全量数据，
        所以可以查出断连期间错过的记录，做去重后塞入 queue。
        """

        try:
            # 断连可能跨夜，补推前先按日切一次去重集合
            self._roll_dedup_day()
            # Query both snapshots before changing replay bookkeeping. None means
            # unavailable, not an authoritative empty order/trade history.
            orders = self.trader.query_stock_orders(self.account, False)
            if orders is None:
                raise RuntimeError("QMT order query unavailable during reconnect backfill")
            trades = self.trader.query_stock_trades(self.account)
            if trades is None:
                raise RuntimeError("QMT trade query unavailable during reconnect backfill")
            new_order_count = sum(self._publish_order(order, replay=True) for order in orders)
            new_trade_count = sum(self._publish_trade(trade, replay=True) for trade in trades)

            logger.info("Synced missed data after reconnect: %d new orders, %d new trades",
                        new_order_count, new_trade_count)
            return True
        except Exception as e:
            logger.error("Failed to sync missed orders/trades after reconnect: %s", e)
            self.events.publish({"type": "ERROR", "timestamp": time.time(),
                                 "data": {"message": f"Reconnect backfill incomplete: {e}"}})
            return False


def _build_service():
    """Construct the process-wide service for the configured backend.

    core_readonly never falls back to the legacy trader: a wrong SDK version
    or a missing pipe fails here or stays disconnected, but stays read-only.
    """
    if settings.QMT_BACKEND not in ("core_readonly", "core"):
        return QMTService()
    import bigqmt_signal_trader as package
    from ...core_provider import SDK_VERSION, create_core_provider

    sdk_root = Path(settings.QMT_CORE_SDK_PATH).resolve()
    if (package.__version__ != SDK_VERSION
            or sdk_root not in Path(package.__file__).resolve().parents):
        raise RuntimeError(f"core backend loaded a bridge SDK other than the configured business SDK {SDK_VERSION} directory")
    pipe_name = settings.QMT_CORE_PIPE_NAME
    writable = settings.QMT_BACKEND == "core"
    secret = (Path(settings.QMT_CORE_KEY_FILE).read_text(encoding="ascii").strip()
              if writable else None)
    if writable and not secret:
        raise RuntimeError("core backend key file is empty")

    def factory(*, account_id, trade_day):
        return create_core_provider(account_id=account_id, trade_day=trade_day,
                                    pipe_name=pipe_name, secret=secret, read_only=not writable,
                                    isolate_working_cancel=(writable and settings.PORT == 8001
                                                            and settings.SHARED_ACCOUNT_MODE == "enforced"))

    build = QMTService.for_core_writable if writable else QMTService.for_core_readonly
    return build(provider_factory=factory, account_id=str(settings.ACCOUNT_ID))


# 全局单例实例，供整个 FastAPI 服务共享。
qmt_service = _build_service()
