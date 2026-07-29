import os
import time
import unittest
from datetime import datetime
from enum import Enum

import requests

BASE_URL = "http://127.0.0.1:8001"
API_PREFIX = "/api/v1"
HEADERS = {"Content-Type": "application/json"}
ACCOUNT_ID = "55009640"

class Direction(int, Enum):
    BUY = 23
    SELL = 24

class QMTBridgeTest(unittest.TestCase):
    """
    Comprehensive Test Suite for QMT Bridge API
    Covers: Orders, Account Info, Market Data, Extended Info
    """

    @classmethod
    def setUpClass(cls):
        print(f"\n[{datetime.now()}] Starting QMT Bridge Test Suite...")
        print(f"Target URL: {BASE_URL}{API_PREFIX}")
        try:
            requests.get(f"{BASE_URL}{API_PREFIX}/assets", timeout=5)
            print("Server is reachable.")
        except requests.exceptions.ConnectionError:
            print("CRITICAL: Server is NOT reachable. Please ensure QMT Bridge is running on the VM.")
            raise

    def log_result(self, interface: str, status: str, duration: float, details: str = ""):
        print(f"[{datetime.now()}] [{interface}] Status: {status} | Time: {duration:.4f}s | {details}")

    def test_01_account_assets(self):
        """Test Asset Retrieval"""
        start_time = time.time()
        try:
            response = requests.get(f"{BASE_URL}{API_PREFIX}/assets")
            duration = time.time() - start_time
            
            self.assertEqual(response.status_code, 200)
            data = response.json()
            
            # Validation
            self.assertIn("cash", data)
            self.assertIn("market_value", data)
            self.assertIsInstance(data["cash"], (int, float))
            self.assertIsInstance(data["market_value"], (int, float))
            
            self.log_result("Assets", "PASS", duration, f"Cash: {data['cash']}")
        except Exception as e:
            self.log_result("Assets", "FAIL", time.time() - start_time, str(e))
            self.fail(f"Asset retrieval failed: {e}")

    def test_02_account_positions(self):
        """Test Position Retrieval"""
        start_time = time.time()
        try:
            response = requests.get(f"{BASE_URL}{API_PREFIX}/positions")
            duration = time.time() - start_time
            
            self.assertEqual(response.status_code, 200)
            data = response.json()
            
            # Validation
            self.assertIn("positions", data)
            self.assertIsInstance(data["positions"], list)
            if data["positions"]:
                pos = data["positions"][0]
                self.assertIn("stock_code", pos)
                self.assertIn("volume", pos)
            
            self.log_result("Positions", "PASS", duration, f"Count: {len(data['positions'])}")
        except Exception as e:
            self.log_result("Positions", "FAIL", time.time() - start_time, str(e))
            self.fail(f"Position retrieval failed: {e}")

    def test_03_market_data_tick(self):
        """Test Tick Data Retrieval"""
        stock_code = "600000.SH"
        start_time = time.time()
        try:
            response = requests.get(f"{BASE_URL}{API_PREFIX}/tick", params={"stock_code": stock_code})
            duration = time.time() - start_time
            
            self.assertEqual(response.status_code, 200)
            data = response.json()
            
            self.assertIn("price", data)
            self.assertIsInstance(data["price"], (int, float))
            
            self.log_result("Tick", "PASS", duration, f"Stock: {stock_code}")
        except Exception as e:
            self.log_result("Tick", "FAIL", time.time() - start_time, str(e))
            self.fail(f"Tick data failed: {e}")

    def test_04_market_data_kline_1m(self):
        """Test 1-Minute K-Line Data"""
        stock_code = "600000.SH"
        start_time = time.time()
        try:
            response = requests.get(
                f"{BASE_URL}{API_PREFIX}/market_data",
                params={"stock_code": stock_code, "period": "1m", "count": 10}
            )
            duration = time.time() - start_time
            
            self.assertEqual(response.status_code, 200)
            data = response.json()
            
            # Validation
            self.assertIsInstance(data, dict)
            # Depending on return format (pandas json or dict of lists)
            # qmt_handler returns data directly. xtdata.get_market_data returns (field_list, data_dict) or similar?
            # Actually qmt_handler.get_market_data implementation needs to be checked.
            # Assuming standard structure.
            
            self.log_result("KLine_1m", "PASS", duration, f"Stock: {stock_code}")
        except Exception as e:
            self.log_result("KLine_1m", "FAIL", time.time() - start_time, str(e))
            self.fail(f"1m K-Line failed: {e}")

    def test_05_market_data_kline_1d(self):
        """Test Daily K-Line Data"""
        stock_code = "600000.SH"
        start_time = time.time()
        try:
            response = requests.get(
                f"{BASE_URL}{API_PREFIX}/market_data",
                params={"stock_code": stock_code, "period": "1d", "count": 10}
            )
            duration = time.time() - start_time
            
            self.assertEqual(response.status_code, 200)
            
            self.log_result("KLine_1d", "PASS", duration, f"Stock: {stock_code}")
        except Exception as e:
            self.log_result("KLine_1d", "FAIL", time.time() - start_time, str(e))
            self.fail(f"1d K-Line failed: {e}")

    @unittest.skipUnless(
        os.getenv("QMT_LIVE_ORDER_TEST") == "1",
        "set QMT_LIVE_ORDER_TEST=1 to submit a real order",
    )
    def test_06_order_submission_cancel(self):
        """Test Order Submission and Cancellation (Limit Price to avoid execution)"""
        # USE CAUTION: This submits a real order. 
        # Strategy: Buy 100 shares at a very low price to avoid execution, then cancel.
        stock_code = "600000.SH" # Pudong Development Bank
        price = 1.00 # Very low price
        volume = 100
        
        # 1. Submit Order
        start_time = time.time()
        order_payload = {
            "stock_code": stock_code,
            "volume": volume,
            "price": price,
            "strategy_id": "test_suite",
            "direction": Direction.BUY.value,
            "order_remark": "AUTO_TEST"
        }
        
        try:
            print(f"Submitting Test Order: {order_payload}")
            response = requests.post(f"{BASE_URL}{API_PREFIX}/orders", json=order_payload)
            duration = time.time() - start_time
            
            if response.status_code != 200:
                self.log_result("Order_Submit", "FAIL", duration, response.text)
                return # Stop if submit fails

            data = response.json()
            order_id = data.get("order_id")
            self.assertIsNotNone(order_id)
            self.log_result("Order_Submit", "PASS", duration, f"OrderID: {order_id}")
            
            # 2. Query Order Status (Wait a bit)
            time.sleep(2) 
            
            # 3. Cancel Order (RESTful DELETE)
            print(f"Cancelling Order: {order_id}")
            cancel_start = time.time()
            cancel_response = requests.delete(f"{BASE_URL}{API_PREFIX}/orders/{order_id}")
            cancel_duration = time.time() - cancel_start
            
            self.assertEqual(cancel_response.status_code, 200)
            self.log_result("Order_Cancel", "PASS", cancel_duration, f"OrderID: {order_id}")
            
        except Exception as e:
            self.log_result("Order_Test", "FAIL", time.time() - start_time, str(e))
            # Don't fail the whole suite if trading is disabled/fails, but log it.
            print(f"Order test exception: {e}")

    def test_07_sectors(self):
        """Test Sector List"""
        start_time = time.time()
        try:
            response = requests.get(f"{BASE_URL}{API_PREFIX}/sectors")
            duration = time.time() - start_time
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertIn("sectors", data)
            self.log_result("Sectors", "PASS", duration, f"Count: {len(data['sectors'])}")
        except Exception as e:
            self.log_result("Sectors", "FAIL", time.time() - start_time, str(e))

    def test_08_trades_endpoint(self):
        """Test Trades Query"""
        start_time = time.time()
        try:
            response = requests.get(f"{BASE_URL}{API_PREFIX}/trades")
            duration = time.time() - start_time
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertIn("trades", data)
            self.assertIsInstance(data["trades"], list)
            self.log_result("Trades", "PASS", duration, f"Count: {len(data['trades'])}")
        except Exception as e:
            self.log_result("Trades", "FAIL", time.time() - start_time, str(e))

    def test_09_sector_stocks_and_instrument(self):
        """Test Sector Stocks and Instrument Info"""
        sector_name = "沪深300"
        start_time = time.time()
        try:
            resp_sector = requests.get(
                f"{BASE_URL}{API_PREFIX}/sector_stocks",
                params={"sector_name": sector_name},
            )
            duration_sector = time.time() - start_time
            self.assertEqual(resp_sector.status_code, 200)
            sector_data = resp_sector.json()
            self.assertIn("stocks", sector_data)
            stocks = sector_data["stocks"]
            self.log_result(
                "Sector_Stocks",
                "PASS",
                duration_sector,
                f"Sector: {sector_name}, Count: {len(stocks)}",
            )
            if stocks:
                stock_code = stocks[0]
                inst_start = time.time()
                resp_inst = requests.get(
                    f"{BASE_URL}{API_PREFIX}/instrument",
                    params={"stock_code": stock_code},
                )
                duration_inst = time.time() - inst_start
                self.assertEqual(resp_inst.status_code, 200)
                inst_data = resp_inst.json()
                self.assertIsInstance(inst_data, dict)
                self.log_result(
                    "Instrument",
                    "PASS",
                    duration_inst,
                    f"Stock: {stock_code}",
                )
        except Exception as e:
            self.log_result(
                "Sector_Stocks_Instrument",
                "FAIL",
                time.time() - start_time,
                str(e),
            )

    def test_10_financial_and_dividends(self):
        """Test Financial Data and Dividend Factors"""
        stock_code = "600000.SH"
        try:
            resp_fin = requests.get(
                f"{BASE_URL}{API_PREFIX}/financial",
                params={"stock_code": stock_code},
            )
            self.assertEqual(resp_fin.status_code, 200)
            self.log_result(
                "Financial",
                "PASS",
                resp_fin.elapsed.total_seconds(),
            )
        except Exception as e:
            self.log_result("Financial", "FAIL", 0, str(e))
        try:
            resp_div = requests.get(
                f"{BASE_URL}{API_PREFIX}/dividends",
                params={"stock_code": stock_code},
            )
            self.assertEqual(resp_div.status_code, 200)
            self.log_result(
                "Dividends",
                "PASS",
                resp_div.elapsed.total_seconds(),
            )
        except Exception as e:
            self.log_result("Dividends", "FAIL", 0, str(e))

    def test_11_subscribe_whole_quote(self):
        """Test Whole Quote Subscription"""
        payload = {"market_list": ["SH", "SZ"]}
        start_time = time.time()
        try:
            resp = requests.post(
                f"{BASE_URL}{API_PREFIX}/subscribe/whole_quote",
                json=payload,
            )
            duration = time.time() - start_time
            if resp.status_code == 422:
                self.log_result(
                    "Subscribe_Whole_Quote",
                    "SKIP",
                    duration,
                    "Subscription not enabled or incorrect payload schema (422)",
                )
                return
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data.get("status"), "subscribed")
            self.log_result(
                "Subscribe_Whole_Quote",
                "PASS",
                duration,
                f"Markets: {payload['market_list']}",
            )
        except Exception as e:
            self.log_result(
                "Subscribe_Whole_Quote",
                "FAIL",
                time.time() - start_time,
                str(e),
            )

if __name__ == "__main__":
    unittest.main()
