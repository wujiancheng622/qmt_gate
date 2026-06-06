# Deployment Guide

## Architecture
This project uses a split architecture:
1. **Server (Windows VM)**: Runs the QMT Bridge Service. Accesses QMT Terminal directly via `xtquant`.
2. **Client (Linux Host)**: Runs your strategy/analysis code. Connects to Server via HTTP/WebSocket.

## Prerequisites

### Windows VM (Server)
- **OS**: Windows 10/11 or Server 2016+
- **Software**:
  - **QMT Terminal**: Must be installed and logged in (e.g., `C:\国金证券QMT交易端`).
  - **Python**: 3.10 or 3.11 (Recommended).
  - **Git**: For cloning the repo.
- **Network**: Port `8001` must be open and accessible from the Linux Host.

### Linux Host (Client)
- **Python**: 3.10+
- **Network**: Ability to ping the Windows VM IP.

---

## Installation Steps

### 1. Windows Side (Service Setup)

1. **Clone Repository**:
   ```powershell
   git clone https://github.com/your-repo/qmt-bridge.git
   cd qmt-bridge
   ```

2. **Install Dependencies**:
   ```powershell
   pip install -r src/qmt_bridge/requirements.txt
   ```

3. **Configure**:
   Edit `src/qmt_bridge/app/core/config.py`:
   - Set `MINI_QMT_PATH` to your QMT userdata path (e.g., `C:\国金证券QMT交易端\userdata_mini`).
   - Set `ACCOUNT_ID` to your QMT account ID.

4. **Copy `xtquant` (Important)**:
   Ensure `xtquant` package is available. Usually it's in QMT installation folder.
   You may need to add it to PYTHONPATH or copy it to `site-packages`.

5. **Run Service**:
   ```powershell
   cd src/qmt_bridge
   python main.py
   ```
   *Success Indicator: Console shows "QMT Connected successfully".*

### 2. Linux Side (Client Usage)

1. **Install Client SDK** (Recommended):
   Install via pip in your strategy project:
   ```bash
   pip install git+https://github.com/zhangsensen/QMT-bridge.git
   ```

2. **Test Connection**:
   ```bash
   curl http://<VM_IP>:8001/api/v1/assets
   ```
   Or from Python:
   ```python
   import asyncio
   from qmt_bridge import QMTClient, QMTClientConfig

   async def main():
       client = QMTClient(QMTClientConfig(host="<VM_IP>", port=8001))
       assets = await client.get_assets()
       print(assets)

   asyncio.run(main())
   ```

---

## Troubleshooting

- **QMT Not Connected**: Ensure QMT Terminal is running and logged in BEFORE starting the bridge service.
- **ImportError: No module named xtquant**: You must install or link the `xtquant` SDK provided by your broker on the Windows machine.
- **Connection Refused**: Check Windows Firewall settings for port 8001.
