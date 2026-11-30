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

> ⚠️ **`order_remark` 必须每笔唯一 —— 它是底层的幂等键。**
> 重复的 `order_remark` 会以最糟糕的方式处理：**第二笔单照样报到柜台，但返回的
> 是第一笔的 `order_id`**。2026-09-07 实测，用同一个 remark 连下两单，两次都返回
> `2214`，而委托列表里 `2214` 和 `2215` 同时挂着 —— 调用方撤掉 2214、以为已经平
> 了，`2215` 却带着一个它从没见过的编号继续挂在盘口。
>
> 请在 remark 里放一个每笔不同的值（信号 id、时间戳、递增序号都行）。它会原样
> 回填到委托和成交里，正好用来做信号追踪。

> **下单成功不等于柜台受理。** `order_id` 是券商的合同编号（如 `892`）。若返回值
> 形如 `xt1090522129`，那是 QMT 本地的 passorder 序号，意味着柜台没有接单 ——
> 实测中这类委托要么是废单（`order_status=57`），要么根本不出现在委托列表里
> （模拟账号下的港股通即如此）。服务端会为此打一条 WARNING 日志。
> 对下单结果敏感的策略，提交后应查一次 `/orders` 确认。

### 撤单 (Cancel Order)
- **DELETE** `/orders/{order_id}` - 使用RESTful DELETE方法
- **SDK 方法**: `client.cancel_order(order_id: str)`
- **Path Param**: `order_id` - 委托单号（字符串）
- **错误**: 422 `order_id` 为空；404 委托不存在（或连状态都读不到）；
  409 委托存在但没撤掉 —— 见下方「撤不掉时」

**返回**:
```json
{"status": "cancelled", "order_id": "1409", "result_code": 0,
 "order_status": 54, "confirmed": true, "order": { ... }}
```

| `status` | 含义 | `confirmed` |
|:---|:---|:---|
| `cancelled` | 已撤/部撤，**撤掉了** | true |
| `pending_cancel` | 柜台还在处理，需再查 | false |
| `not_cancelled` | 委托已成交或废单，**没撤掉** | true |
| `unknown` | 回查失败或状态归不了类，只能看 `result_code` | false |

`pending_cancel` 也包含委托**仍然在挂**的情形（未报/待报/已报/部成）：撤单指令
收下了、委托还活着，结论就还没定，必须再查一次。

> `status` 取自**委托的真实状态**，不是撤单指令的受理结果。服务端在撤单后会回查
> 一次委托（约 +120ms，实测撤单总耗时 404ms）—— 因为 `result_code=0` 只说明指令
> 被 QMT 受理：对一笔已经撤掉的委托再撤一次同样回 0，委托在撤单发出的同一瞬间
> 成交时也可能回 0。光看 `result_code`，「撤掉了」和「没撤掉但指令收下了」长得
> 一模一样。
>
**撤不掉时**（底层回 -1），服务端会回查一次再回答，三种情况分得很清楚：

| HTTP | 含义 | 能不能重发这笔单 |
|:---|:---|:---|
| 404 | 委托不存在，或连它的状态都读不到 | 状态未知，先查清楚 |
| 409 `still_working: false` | 委托已到终态（已成交/废单），没什么可撤的 | 可以 |
| 409 `still_working: true` | **委托还挂在盘上**，只是柜台此刻不受理撤单 | **绝对不行** |

409 的 `detail` 里带 `order_id` / `order_status` / `still_working` / `order`。

> `still_working: true` 是最要紧的一种，实测场景是**收盘集合竞价 14:57-15:00**：
> 那三分钟内所有撤单一律回 -1，而委托全都还是 50(已报)；更麻烦的是那段时间下的
> 单**收盘后依然撤不掉**，同时 `GET /orders?cancelable_only=true` 还一直把它们
> 列为可撤（QMT 自身两个接口互相矛盾，桥这层修不了，只能如实转述）。
> 所以「查可撤委托 → 逐个撤」这种收盘清理循环在这个窗口会一直失败，
> 把 409 当成「单没了」去重发，就会两笔单同时挂在盘上。

**注意撤一个不存在的编号，底层要 3 秒多才返回。**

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

### 策略成交价格偏差

本机看板与 `GET /api/v1/ops/trades`、`GET /api/v1/ops/trades.csv` 使用网关账本中仍有效的成交。一笔委托分多次成交时，每次成交各有一行。人工冲回的成交保留在委托详情中，滑点留空。两盘各读自己的账本，CSV 包含 `gateway_port`、策略、交易日、委托及成交编号。

接口接受 `strategy`、`day_from`、`day_to`、`side`（`BUY` 或 `SELL`）与 `security` 筛选。日期格式为 `YYYYMMDD`。省略起始日时，默认显示符合筛选条件的最近 5 个有成交的交易日，结束日也参与筛选。CSV 导出整个筛选范围。

策略可在 `POST /api/v1/strategy-accounts/{strategy_id}/orders` 的原请求里传可选的 `reference_price` 字符串，例如 `"4.100"`。它随订单记录，可填写回测使用的参考价或策略产生信号时的计划价。带同一 `request_id` 重试时应保留同一个参考值。字段只用于事后分析，委托价格仍由原下单字段决定。

| 字段 | 口径 |
|---|---|
| `submitted_price` | 网关保存的送单限价，市价单或缺少原始委托价时为空 |
| `execution_price` | 柜台逐笔成交价。旧记录缺少原始成交价时用成交金额除以数量，`execution_price_source` 标记来源 |
| `reference_price` | 有策略计划价时取计划价（`strategy_reference`），否则用送单限价（`submitted_price`）。历史订单也按此口径计算，市价单缺计划价时留空 |
| `submitted_price_delta` / `price_delta` | 成交价分别减委托价和基准价，单位为元每股或每份 |
| `slippage_bps` | 买入以成交价减基准价，卖出以基准价减成交价。再除以基准价并乘 10,000 |
| `slippage_amount` | 上述按买卖方向取符号的价差乘成交数量，单位为元，不含费用 |

滑点为正表示买贵或卖便宜，负值表示买便宜或卖贵。统计一个策略的总体滑点时，可将各笔 `slippage_amount` 加总，除以对应的基准成交额之和（`reference_price × quantity`），再乘 10,000 得到基准金额加权的 bp。比较回测时使用与回测相同的参考价口径。

**报单前盘口。** 网关保存报单前风控已读取的买一、卖一和最新成交价，无需额外行情请求。快照随同一委托保存，分笔成交使用同一快照。CSV 中 `quote_tick_time` 和 `quote_dispatch_time` 是行情与网关派发时刻（Unix 秒），`quote_age_seconds` 为两者间隔。柜台实际收到委托的时间可能晚于派发时刻。

| 字段 | 口径 |
|---|---|
| `order_price_mode` | `peer` 表示请求送单价为 0，由 QMT 使用对手方最优价。`limit` 表示策略传了限价，含策略自己按盘口定出的限价。缺原请求价时留空 |
| `quote_bid1`、`quote_ask1`、`quote_last` | 快照的买一、卖一和最新成交价。`quote_bid1_volume`、`quote_ask1_volume` 保留 QMT 的一档挂量原值 |
| `quote_mid` | 双边报价均有正挂量且卖一不低于买一时，取两者均值 |
| `quote_opposite_price` | 买入用有效卖一，卖出用有效买一。双边报价交叉时留空 |
| `quote_mid_slippage_bps` / `quote_mid_slippage_amount` | 成交相对中间价的方向调整价差，按上述公式折算为 bp 和元 |
| `quote_opposite_slippage_bps` / `quote_opposite_slippage_amount` | 成交相对买卖方向对应的一档报价的方向调整价差 |
| `quote_last_slippage_bps` / `quote_last_slippage_amount` | 成交相对最新成交价的方向调整价差 |
| `quote_status` | `two_sided` 为有效双边，`incomplete_book` 为缺有效一档，`crossed_book` 为报价交叉，`stale` 为快照过旧，`invalid_time` 为时间无效，`no_snapshot` 为无快照 |

缺快照的历史成交保留原有委托价滑点。行情比派发早超过 10 秒时仍保留快照，盘口滑点留空。单边和交叉盘口的中间价滑点留空，时间有效时仍可用最新成交价比较。

统计策略的中间价滑点时，只对 `quote_mid_slippage_amount` 有值的行求和。同时报告有效笔数和全部成交笔数。用这批成交的 `quote_mid × quantity` 之和作分母，乘 10,000 得基准金额加权的 bp。CSV 的盘口滑点金额保留分以下精度，先加总再取整到分。相对中间价与相对对手一档的金额差，等于按快照计算的半价差金额。这个比较衡量成交相对当时盘口的成本，无法据此判断挂单是否本来就会成交。

### 查询资产 (Query Assets)
- **GET** `/assets`
- **SDK 方法**: `client.get_assets()`

**响应字段 (AssetResponse)**:
- `total_asset`: 总资产
- `cash`: 可用资金
- `market_value`: 持仓市值

> **不要假设 `total_asset == cash + market_value`。** 两者是不同口径：
> `total_asset` 直接取自 QMT 的 `m_dBalance`（终端权威总资产），`market_value` 是
> 从持仓明细算出来的。实测差额在观察窗口内**恒定**（2026-09-07 上午为 14,233.79，
> 五次连续读数完全一致），且 `total_asset` 与 `market_value` 同步变动 —— 说明是
> QMT 内部估值口径的固定加项（该账户持有两只债券 ETF 和一只可转债，应计利息是
> 最可能的来源），不是缺数据。
>
> 两个值各自都可信：要总资产用 `total_asset`，要持仓市值用 `market_value`
> （它与 `/positions` 一致）。**不要互相推算。**

### 查询持仓 (Query Positions)
- **GET** `/positions`
- **SDK 方法**: `client.get_positions()`

**响应字段**: `stock_code` `volume` `can_use_volume` `open_price` `market_value`

> **`volume` 与 `can_use_volume` 不是一回事。** A 股 T+1：当日买入的股票当天不能
> 卖，实测买回 100 股后 `volume=100` 而 `can_use_volume=0`。下卖单前请按
> `can_use_volume` 判断，否则会收到柜台的 `251005 证券可用数量不足`。

> `/assets` 的 `market_value` 与这里各项 `market_value` 之和在**同一时刻**是相等的，
> 但两个接口是两次独立查询，盘中会有几十元级别的漂移（实测差值在 0 到 66 元之间
> 随机跳动）。要精确对账请以单次 `/positions` 的返回为准，不要跨接口相减。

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
  - `fill_data`: bool（默认 True；取历史区间做回测请显式传 False，见下）
- **响应**: `stock_code`, `bars`, `dividend_type`, `fill_data`

> **周期只认这九个**：`1m` `5m` `15m` `30m` `60m` `1d` `2d` `1w` `1mon`，
> 其余一律 422。别的写法（`7m` / `1s` / `abc` / 空串）在桥上会**静默退化成日线** ——
> 根数、时间戳递增、OHLC 自洽全部通过，只有分辨率是错的，所以这里挡掉。
> `2d`/`1w`/`1mon` 是真聚合（2d 每两个交易日、1w 对齐周末、1mon 对齐月末）。

> **`count` 在日线和分钟线上语义不同。** 日线 `count=-1` 回全量（512720.SH 实测
> 1712 根，一直到 2019 上市日）；分钟线**光给 count 只取得到今天**（`1m count=500`
> 原本回 241 根，就是当天全部）。服务端现在会替分钟线折算一个够用的起点，让 count
> 真正生效；调用方显式给了 `start_time` 就以调用方为准。`count<=0`（要全量）的
> 分钟线仍然只回今天 —— 分钟线的"全量"是几十万根。

> **分别取回来的两条序列，只能按时间对齐，不能按下标比。** 每次请求都是对一份
> **仍在更新**的数据集的一次快照：跨日线定版的那一刻，先后两次请求会落在不同的
> 末根上。实测 2026-09-08 15:07，同一只票连着取三种复权，`none` 那次停在 09-07
> 而 `front` 那次已含 09-08 —— 比 `[-1]` 就会得出"前复权与不复权不一致"的错误
> 结论，而两条序列各自都是对的。要比就按 `time` 建索引取交集。
> 分钟线上这个窗口更宽，见前面的切换空窗。

> **`fill_data=true`（默认）会在标的还不存在的日子上编出 K 线。** 实测
> 512720.SH（上市日 20190816）：区间跨过上市日时，上市前那 11 天是
> **O=H=L=C=0、量 0**；区间完全在上市前时，回的是 **O=H=L=C=当天收盘价**、量 0。
> 价格为 0 的最危险 —— 算收益率会除零、均线全废，而结构性检查全过。
> **取历史区间做回测请传 `fill_data=false`**：实测它恰好剔掉伪造的部分而不丢真实
> 数据（有效区间两种都是 117 根）。服务端遇到这种前导伪造 K 线会打 WARNING。

**Bar 的 11 个字段**（字段名以下表为准，注意 `open_interest` 是下划线，其余保持
xtdata 的驼峰写法）：

| 字段 | 类型 | 说明 |
|:---|:---|:---|
| `time` | int | 毫秒时间戳（不是 YYYYMMDD） |
| `open` `high` `low` `close` | float | 开高低收 |
| `volume` `amount` | float | 成交量 / 成交额 |
| `preClose` | float | 昨收 |
| `suspendFlag` | int | 停牌标记 |
| `settle` | float\|null | 结算价，股票/ETF 恒为 `null` |
| `open_interest` | int | 持仓量，非期货品种为 0 |

- **注意**:
  - 盘中返回的最后一根日线**就是当日的未完成 K 线**（实测 09:55 取到 20260907 的
    bar，close 是当时的最新价），不需要等收盘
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

### 分红送转因子 (Dividend Factors)
- **GET** `/dividends`
- **Query Params**: `stock_code`
- **Returns**: XR/XD factors

### 批量行情 (Batch Market Data)
- **POST** `/market_data/batch`
- **Body参数说明**:
  - `stock_list` (必须): 股票代码列表，例如 `["600000.SH", "000001.SZ"]`
  - `field_list` (可选): 字段列表，例如 `["time", "open", "close"]`，不指定则返回所有字段
  - `period` (可选): K线周期，默认 "1d"。只认
    `1m` `5m` `15m` `30m` `60m` `1d` `2d` `1w` `1mon`，其余 422
  - `count` (可选): 返回条数，默认 -1 (全部)。**日线和分钟线语义不同**，见上节
  - `start_time` (可选): 开始时间 "YYYYMMDD"
  - `end_time` (可选): 结束时间 "YYYYMMDD"
  - `dividend_type` (可选): 复权类型，默认 "front"
  - `fill_data` (可选): 是否填充缺失数据，默认 true。
    **会在标的还不存在的日子上编出 K 线**，回测请传 false，见上节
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

---

## 5. WebSocket Events

- **URL**: `ws://<VM_IP>:8001/api/v1/ws/events`
- 每个连接有独立的事件缓冲，多个客户端各自收到**全部**事件（实测两个客户端
  8 条事件逐条一致）。消费太慢时丢弃该连接自己最老的事件，不影响别人。

| 事件 | 触发时机 | data 关键字段 |
|:---|:---|:---|
| `ORDER_UPDATE` | 委托状态变化 | `order_id` `status` `stock_code` `volume` `order_remark` |
| `TRADE_REPORT` | 成交回报 | `order_id` `traded_price` `traded_volume` `traded_time` |
| `ORDER_ERROR` | 柜台拒单 | `order_id` `error_id` `error_text` `error_msg` |
| `CANCEL_ERROR` | 撤单被拒 | 同上，另有 `order_sysid` |
| `ERROR` | 桥不可达等服务级异常 | `message` |
| `INFO` | 重连成功等提示 | `message` |
| `ASSET_UPDATE` | 资金变动（心跳轮询，非实时） | `cash` `market_value` `total_asset` |

**时序**：下单后 `ORDER_UPDATE`(50 已报) **早于 HTTP 响应到达**。按 `order_id`
关联事件的代码要能处理「事件比 `submit_order()` 的返回值先到」。

**错误码**：`error_id` 是柜台真实错误码（`251005` 证券可用数量不足、
`120158` 校验委托申报单位失败 等），`error_text` 是简短描述，`error_msg` 是含
参数明细的原文。底层桥给的 `error_id` 恒为 `2147483647`，服务端已从原文中解析
出真码 —— 解析不出来时才保留原值。

**拒单也会推 `ORDER_UPDATE`**：状态是 57（废单），紧跟一条 `ORDER_ERROR`。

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
