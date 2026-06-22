import asyncio
import json
from qmt_bridge import QMTClient, QMTClientConfig

async def main():
    # Configure client to connect to VM service
    config = QMTClientConfig(host="127.0.0.1", port=8001)
    client = QMTClient(config)
    
    print("=== QMT Full Interface Coverage Test ===\n")

    # 1. Trading Account Info
    print("--- 1. Account Assets & Positions ---")
    try:
        assets = await client.get_assets()
        print(f"Assets: {json.dumps(assets.model_dump(), indent=2, ensure_ascii=False)}")
        
        positions = await client.get_positions()
        print(f"Positions: {json.dumps([p.model_dump() for p in positions], indent=2, ensure_ascii=False)}")
        
        credit_detail = await client.get_credit_detail()
        print(f"Credit Detail: {json.dumps(credit_detail, indent=2, ensure_ascii=False)}")
        
        liabilities = await client.get_credit_liability()
        print(f"Credit Liabilities: {json.dumps(liabilities, indent=2, ensure_ascii=False)}")
        
        compacts = await client.get_credit_compacts()
        print(f"Credit Compacts: {json.dumps(compacts, indent=2, ensure_ascii=False)}")
        
        purchase_limit = await client.get_new_purchase_limit()
        print(f"New Purchase Limit: {json.dumps(purchase_limit, indent=2, ensure_ascii=False)}")
        
    except Exception as e:
        print(f"Error fetching account info: {e}")

    # 2. Market Data (Basic & Extended)
    print("\n--- 2. Market Data ---")
    stock_code = "600000.SH"
    try:
        # Tick
        tick = await client.get_tick(stock_code)
        print(f"Tick ({stock_code}): {tick.get('open', 'N/A')}")
        
        # K-line (Basic)
        kline = await client.get_kline(stock_code, period="1d", count=5)
        print(f"K-line ({stock_code}, last 5): {len(kline.get('bars', []))} bars")
        
        # Batch Market Data
        batch_data = await client.get_market_data_batch(
            stock_list=[stock_code, "000001.SZ"],
            field_list=["time", "close", "volume"],
            count=2
        )
        print(f"Batch Data: {json.dumps(batch_data, indent=2, ensure_ascii=False)}")
        
        # L2 Data (might be empty if no permission)
        l2_quote = await client.get_l2_quote(stock_code)
        print(f"L2 Quote: {l2_quote}")
        
        l2_order = await client.get_l2_order(stock_code)
        print(f"L2 Order: {l2_order}")
        
        l2_trans = await client.get_l2_transaction(stock_code)
        print(f"L2 Transaction: {l2_trans}")
        
    except Exception as e:
        print(f"Error fetching market data: {e}")

    # 3. Reference Data
    print("\n--- 3. Reference Data ---")
    try:
        ipo_data = await client.get_ipo_data()
        print(f"IPO Data (sample): {ipo_data[:1] if isinstance(ipo_data, list) and ipo_data else ipo_data}")
        
        financial = await client.get_financial_data(stock_code)
        print(f"Financial Data: {json.dumps(financial, indent=2, ensure_ascii=False)}")
        
        calendar = await client.get_trading_calendar("SH", start_time="20240101", end_time="20240110")
        print(f"Trading Calendar: {calendar}")
        
        dividends = await client.get_dividends(stock_code)
        print(f"Dividend Factors: {json.dumps(dividends, indent=2, ensure_ascii=False)}")
        
    except Exception as e:
        print(f"Error fetching reference data: {e}")

    # 4. Trading Operations (Safe Test - Cancelable Orders Only)
    print("\n--- 4. Order & Trade Query ---")
    try:
        orders = await client.get_orders(cancelable_only=False)
        print(f"Total Orders: {len(orders.get('orders', []))}")
        
        trades = await client.get_trades()
        print(f"Total Trades: {len(trades.get('trades', []))}")
        
    except Exception as e:
        print(f"Error querying orders/trades: {e}")

    print("\n=== Test Completed ===")

if __name__ == "__main__":
    asyncio.run(main())
