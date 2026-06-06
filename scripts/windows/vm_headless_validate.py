import time
import requests
import sys

BASE_URL = "http://192.168.122.132:8001"

def check_service_health():
    print(f"Checking service health at {BASE_URL}...")
    try:
        resp = requests.get(f"{BASE_URL}/")
        if resp.status_code == 200:
            print("Service is UP!")
            return True
    except Exception as e:
        print(f"Service check failed: {e}")
    return False

def test_get_sectors():
    print("\nTesting get_sectors()...")
    try:
        resp = requests.get(f"{BASE_URL}/api/sectors")
        print(f"Status: {resp.status_code}")
        if resp.status_code == 200:
            data = resp.json()
            print(f"Sectors count: {len(data)}")
            if len(data) > 0:
                print(f"Sample: {data[:3]}")
            return True
        else:
            print(f"Error: {resp.text}")
    except Exception as e:
        print(f"Exception: {e}")
    return False

def test_get_sector_stocks():
    print("\nTesting get_sector_stocks('上证50')...")
    try:
        resp = requests.get(f"{BASE_URL}/api/sector/000016.SH/stocks") # Assuming 000016.SH for 上证50 or use name if API supports
        # Let's try name first if API changed, but checking code I remember it might need code or name. 
        # Wait, the prompt said `get_sector_stocks(sector_name)`. Let's check api.py if needed, but assuming name works or mapping.
        # Actually standard QMT uses sector names like "上证50".
        resp = requests.get(f"{BASE_URL}/api/sector/上证50/stocks")
        print(f"Status: {resp.status_code}")
        if resp.status_code == 200:
            data = resp.json()
            print(f"Stocks count: {len(data)}")
            if len(data) > 0:
                print(f"Sample: {data[:3]}")
            return True
        else:
            print(f"Error: {resp.text}")
    except Exception as e:
        print(f"Exception: {e}")
    return False

def test_get_instrument_info():
    print("\nTesting get_instrument_info('600000.SH')...")
    try:
        resp = requests.get(f"{BASE_URL}/api/instrument/600000.SH")
        print(f"Status: {resp.status_code}")
        if resp.status_code == 200:
            data = resp.json()
            print(f"Info: {data}")
            return True
        else:
            print(f"Error: {resp.text}")
    except Exception as e:
        print(f"Exception: {e}")
    return False

def main():
    # Wait for service to be ready
    for i in range(10):
        if check_service_health():
            break
        print(f"Waiting for service... ({i+1}/10)")
        time.sleep(2)
    else:
        print("Service failed to start.")
        sys.exit(1)

    # Run tests
    success = True
    success &= test_get_sectors()
    success &= test_get_sector_stocks()
    success &= test_get_instrument_info()

    if success:
        print("\nAll tests PASSED!")
        sys.exit(0)
    else:
        print("\nSome tests FAILED!")
        sys.exit(1)

if __name__ == "__main__":
    main()
