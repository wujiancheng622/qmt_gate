#!/usr/bin/env python3
"""
QMT Bridge SDK 使用示例

演示如何使用qmt-data-bridge包进行交易和数据查询
"""
import asyncio
from qmt_bridge import QMTClient, QMTClientConfig, OrderRequest, Direction


async def example_1_basic_query():
    """示例1: 基础查询 - 账户、持仓、订单"""
    print("=" * 60)
    print("示例1: 基础账户查询")
    print("=" * 60)
    
    # 配置客户端
    config = QMTClientConfig(
        host="127.0.0.1",
        port=8001,
        timeout=60,
        max_retries=3
    )
    client = QMTClient(config)
    
    # 查询资金
    assets = await client.get_assets()
    print(f"\n💰 账户资产:")
    print(f"  可用资金: ¥{assets.cash:,.2f}")
    print(f"  持仓市值: ¥{assets.market_value:,.2f}")
    print(f"  总资产: ¥{assets.cash + assets.market_value:,.2f}")
    
    # 查询持仓
    positions = await client.get_positions()
    print(f"\n📊 持仓情况 (共{len(positions)}只):")
    for pos in positions:
        print(f"  {pos.stock_code}: {pos.volume:,}股, "
              f"成本价¥{pos.open_price:.2f}, "
              f"市值¥{pos.market_value:,.2f}")
    
    # 查询委托
    orders_resp = await client.get_orders(cancelable_only=False)
    order_list = orders_resp.get("orders", [])
    print(f"\n📝 委托单 (共{len(order_list)}笔):")
    for order in order_list[:5]:  # 只显示前5笔
        status_map = {48: "未报", 49: "待报", 50: "已报", 51: "已报待撤",
                     52: "部成待撤", 53: "部撤", 54: "已撤", 55: "部成", 56: "已成"}
        print(f"  订单{order.get('order_id', 'N/A')}: {order.get('stock_code', 'N/A')}, "
              f"状态={status_map.get(order.get('order_status'), order.get('order_status'))}, "
              f"价格¥{order.get('price', 0)}")


async def example_2_market_data():
    """示例2: 行情数据 - K线、Tick、批量查询"""
    print("\n" + "=" * 60)
    print("示例2: 行情数据查询")
    print("=" * 60)
    
    config = QMTClientConfig(host="127.0.0.1")
    client = QMTClient(config)
    
    # 获取1分钟K线（指定最近几天，避免下载全量历史数据导致超时）
    print("\n📈 600000.SH 1分钟K线 (最近5条):")
    kline_1m = await client.get_kline(
        code="600000.SH",
        period="1m",
        count=5,
        dividend_type="front"
    )
    for bar in kline_1m["bars"][-3:]:  # 显示最近3条
        print(f"  时间: {bar['time']}, "
              f"开: {bar['open']:.2f}, "
              f"高: {bar['high']:.2f}, "
              f"低: {bar['low']:.2f}, "
              f"收: {bar['close']:.2f}, "
              f"量: {bar['volume']:,}")
    
    # 获取实时Tick
    print("\n⚡ 600000.SH 实时Tick:")
    tick = await client.get_tick("600000.SH")
    print(f"  最新价: ¥{tick.get('lastPrice', 0):.2f}")
    last_close = tick.get('lastClose', 0)
    if last_close and last_close > 0:
        change_pct = (tick.get('lastPrice', 0) - last_close) / last_close
        print(f"  涨跌幅: {change_pct:.2%}")
    else:
        print(f"  昨收: {last_close}")
    print(f"  成交量: {tick.get('volume', 0):,}")
    
    # 批量获取行情
    print("\n📊 批量获取日K线:")
    batch_data = await client.get_market_data_batch(
        stock_list=["600000.SH", "600036.SH"],
        period="1d",
        count=3,
        start_time="20251222",   # 最近半年
        end_time="20260622"
    )
    for code, bars in batch_data.items():
        if bars:
            latest = bars[-1]
            print(f"  {code}: 收盘¥{latest['close']:.2f}, "
                  f"涨跌幅{((latest['close']/latest['open']-1)*100):.2f}%")


async def example_3_sector_data():
    """示例3: 板块数据 - 板块列表、成分股、合约详情"""
    print("\n" + "=" * 60)
    print("示例3: 板块与合约数据")
    print("=" * 60)
    
    config = QMTClientConfig(host="127.0.0.1")
    client = QMTClient(config)
    
    # 获取板块列表（返回 {"sectors": {板块名: 板块信息}}）
    sectors_resp = await client.get_sectors()
    sectors = sectors_resp.get("sectors", {})
    sector_names = list(sectors.keys()) if isinstance(sectors, dict) else sectors
    print(f"\n📁 板块列表 (共{len(sector_names)}个, 显示前10个):")
    for sector in sector_names[:10]:
        print(f"  - {sector}")
    
    # 获取成分股
    if sector_names:
        target_sector = "沪深A股" if "沪深A股" in sector_names else sector_names[0]
        print(f"\n🔍 '{target_sector}' 成分股 (显示前10只):")
        stocks_resp = await client.get_sector_stocks(target_sector)
        stocks = stocks_resp.get("stocks", [])
        for stock in stocks[:10]:
            print(f"  - {stock}")
    
    # 获取合约详情
    print(f"\n📋 600000.SH 合约详情:")
    instrument = await client.get_instrument_info("600000.SH")
    print(f"  名称: {instrument.get('InstrumentName', 'N/A')}")
    print(f"  涨停价: ¥{instrument.get('UpStopPrice', 0):.2f}")
    print(f"  跌停价: ¥{instrument.get('DownStopPrice', 0):.2f}")
    print(f"  昨收价: ¥{instrument.get('PreClose', 0):.2f}")
    print(f"  流通股本: {instrument.get('FloatVolume', 0):,.0f}股")


async def example_4_trading():
    """示例4: 交易操作 - 下单、查询、撤单"""
    print("\n" + "=" * 60)
    print("示例4: 交易操作 (演示，不实际下单)")
    print("=" * 60)
    
    config = QMTClientConfig(host="127.0.0.1")
    client = QMTClient(config)
    
    # 演示下单
    print("\n💡 下单示例:")
    order = OrderRequest(
        stock_code="600000.SH",
        volume=100,
        price=11.5,
        direction=Direction.BUY,  # 23=买入, 24=卖出
        strategy_id="demo_strategy",
        order_remark="SDK测试订单"
    )
    result = await client.submit_order(order)
    print(f"订单ID: {result.order_id}")

    
    # 查询可撤订单
    orders_resp = await client.get_orders(cancelable_only=True)
    orders = orders_resp.get("orders", [])
    print(f"\n📝 当前可撤单数量: {len(orders)}")

    # 演示撤单（注释掉实际执行）
    if orders:
        print(f"\n💡 撤单示例代码:")
        first_order = orders[0]
        # 订单可能是字典或对象，统一用字典取值
        oid = first_order.get("order_id", "?") if isinstance(first_order, dict) else getattr(first_order, "order_id", "?")
        print(f"""
    # 撤销第一个订单
    order_id = "{oid}"
    result = await client.cancel_order(order_id)
    print(f"撤单结果: {{result}}")
        """)
    else:
        print("\n✅ 当前无可撤订单")
        orders_resp = await client.get_orders()
        orders = orders_resp.get("orders", [])
        if orders:
            for order in orders:
                print(f"  {order.get('order_id', 'N/A')}: {order.get('stock_code', 'N/A')}, "
                      f"{order.get('direction', 'N/A')}, "
                      f"{order.get('volume', 0):,}股, "
                      f"价格¥{order.get('price', 0):.2f}")


async def example_5_extended_data():
    """示例5: 扩展数据 - 财务、日历、分红"""
    print("\n" + "=" * 60)
    print("示例5: 扩展数据查询")
    print("=" * 60)
    
    config = QMTClientConfig(host="127.0.0.1")
    client = QMTClient(config)
    
    # 新股申购额度
    print("\n🆕 新股申购额度:")
    purchase_limit = await client.get_new_purchase_limit()
    print(f"  科创板: {purchase_limit.get('KCB', 0):,}股")
    print(f"  上交所: {purchase_limit.get('SH', 0):,}股")
    print(f"  深交所: {purchase_limit.get('SZ', 0):,}股")
    
    # 财务数据
    print("\n💼 600000.SH 财务数据:")
    financial = await client.get_financial_data("600000.SH")
    if isinstance(financial, dict) and "600000.SH" in financial:
        data = financial["600000.SH"]
        balance = data.get("Balance", {})
        income = data.get("Income", {})
        cashflow = data.get("CashFlow", {})
        print(f"  资产负债表: {balance.get('count', 0)} 条记录")
        print(f"  利润表: {income.get('count', 0)} 条记录")
        print(f"  现金流量表: {cashflow.get('count', 0)} 条记录")
    else:
        print("  (暂无数据)")
    
    # 交易日历
    print("\n📅 交易日历 (2024年12月):")
    try:
        calendar_resp = await client.get_trading_calendar(
            market="SH",
            start_time="20241201",
            end_time="20241231"
        )
        # 响应可能是 {"calendar": [...]} 或直接是 list
        cal_data = calendar_resp.get("calendar", calendar_resp) if isinstance(calendar_resp, dict) else calendar_resp
        if cal_data:
            print(f"  共{len(cal_data)}个交易日")
            print(f"  示例: {cal_data[:5] if len(cal_data) >= 5 else cal_data}")
        else:
            print("  (暂无数据)")
    except Exception as e:
        print(f"  查询失败: {e}")
    
    # 分红信息
    print("\n💰 600000.SH 分红信息:")
    try:
        dividends = await client.get_dividends("600000.SH")
        div_count = dividends.get("count", 0) if isinstance(dividends, dict) else 0
        print(f"  获取到 {div_count} 条记录")
        if div_count > 0:
            print(f"  列: {dividends.get('columns', [])}")
    except Exception as e:
        print(f"  查询失败: {e}")


async def example_6_websocket():
    """示例6: WebSocket事件流 - 订单、成交实时推送

    WebSocket 是长连接，适合独立运行监听事件。
    这里演示10秒后自动停止，实际使用时可去掉超时。
    """
    print("\n" + "=" * 60)
    print("示例6: WebSocket事件流")
    print("=" * 60)

    config = QMTClientConfig(host="127.0.0.1")
    client = QMTClient(config)

    # 设置事件回调（同步函数和异步函数都支持）
    def on_order_update(data):
        print(f"  📨 订单更新: {data}")

    def on_trade_report(data):
        print(f"  💸 成交回报: {data}")

    client.on_order_update = on_order_update
    client.on_trade_report = on_trade_report

    print("\n🔌 开始监听事件...")
    print("💡 如需测试，请在另一终端执行交易操作")
    print("⏹️  按 Ctrl+C 停止监听\n")

    listen_task = asyncio.create_task(client.listen_events())

    try:
        # 无限等待，直到用户按 Ctrl+C
        await listen_task
    except asyncio.CancelledError:
        pass
    finally:
        client.running = False
        listen_task.cancel()
        try:
            await listen_task
        except asyncio.CancelledError:
            pass

    print("\n✅ 事件监听已停止")


async def example_7_batch_operations():
    """示例7: 批量并发操作"""
    print("\n" + "=" * 60)
    print("示例7: 批量并发操作")
    print("=" * 60)
    
    config = QMTClientConfig(host="127.0.0.1")
    client = QMTClient(config)
    
    print("\n⚡ 并发查询多个接口:")
    import time
    start = time.time()
    
    # 并发执行多个查询
    results = await asyncio.gather(
        client.get_assets(),
        client.get_positions(),
        client.get_orders(),
        client.get_sectors(),
    )
    
    elapsed = time.time() - start
    print(f"  资产信息: ✅")
    print(f"  持仓数量: {len(results[1])}只")
    print(f"  订单数量: {len(results[2])}笔")
    print(f"  板块数量: {len(results[3])}个")
    print(f"  总耗时: {elapsed:.2f}秒")


async def main():
    """主函数 - 运行所有示例"""
    print("\n" + "=" * 60)
    print("QMT Bridge SDK 使用示例集")
    print("=" * 60)
    
    try:
        # 运行所有示例
        await example_1_basic_query()
        await example_2_market_data()
        await example_3_sector_data()
        await example_4_trading()
        await example_5_extended_data()
        await example_6_websocket()
        await example_7_batch_operations()
        
        print("\n" + "=" * 60)
        print("✅ 所有示例运行完成！")
        print("=" * 60)
        print("\n💡 提示:")
        print("  - 修改配置中的host/port以连接到您的QMT Bridge服务")
        print("  - 实际交易前请充分测试")
        print("  - 生产环境建议启用日志记录")
        print("\n📖 更多文档: README_SDK.md")
        
    except Exception as e:
        print(f"\n❌ 执行出错: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    # 运行示例
    asyncio.run(main())
