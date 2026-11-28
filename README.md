# QMT 数据桥接服务

> **接手请先读 [`HANDOFF.md`](HANDOFF.md)。**
> 当前本机部署：8001模拟账户、8002只读行情、8003实盘账户；模拟和实盘QMT及账本独立。
> 受控核心当前标识为 **pipe 0.3.78 / SDK 0.3.71**，两端核心均已实际核验。
> 当前链路：调用方 → HTTP/WS → CoreProvider → named pipe → QMT受控核心。

## 当前版本标识（2026-11-09）

|组件|实际版本|含义|
|---|---|---|
|管道传输|**0.3.78**|已回移连接回收、延迟应答和连接身份修复|
|业务SDK|0.3.71|既有业务接口与兼容性校验继续固定在该版|

`/health`分别返回`client_pipe_transport_version`、`server_pipe_transport_version`、
`client_sdk_version`、`server_sdk_version`，以及可直接阅读的`client_version_label`、
`server_version_label`（例如`pipe 0.3.78 / SDK 0.3.71`）。版本信息未报告时显示unknown，不猜测已升级。
旧字段`client_bridge_version`/`server_bridge_version`保留为业务SDK版本的兼容别名，
不能单凭它们的0.3.71判断管道还是旧版。`bridge_version_match`仍执行原SDK身份校验，
`pipe_transport_version_match`单独报告管道版本是否一致。

新的健康接口字段及启动日志在网关加载本次代码后生效；QMT核心已报告的
`pipe_transport_version=0.3.78`不需要为这项展示修改再次替换核心。

依赖目录`data/upstream_0.3.71`、SDK兼容常量、历史验收版本和HTTP SDK自身的包版本
各有实际含义，不统一改成管道版本。下面保留历史安装/角色示例；当前本机端口以本节为准。

## ⚠️ 现在是两个服务（2026-10-19 起）

同一个仓库、同一份代码，用启动参数 `QMT_ROLE` 区分角色，各自独立进程、独立端口：

| | **8002 研发行情服务** (`QMT_ROLE=market`) | **8001 实盘账户交易服务** (`QMT_ROLE=full`) |
|---|---|---|
| 给谁用 | **研发、回测、选股**：只查通用行情数据 | **实盘代码**（Policy、ETF 实盘）：账户、持仓、成交、下单撤单 |
| 接口 | 仅行情：`market_data`、`market_data/batch`、`tick`、`instrument`、`trading_calendar`、`trading_dates`、`dividends`、`sectors`、`sector_stocks`、`data/download` | 全部接口，行情接口也保留（Policy 要用分钟线） |
| 令牌/账本 | 不需要，不加载账本、不连事件通道 | 策略令牌、共享账户账本 |
| 能否下单 | **不能**：没有这些接口，`TRADING_ENABLED` 被强制为 False | 受写开关与账本控制 |
| 交易测试会打断吗 | 不会 | 会（重启、开关写开关） |
| 配置 | `runtime/service/market.env`（不进 git）+ `run_market.ps1` | `runtime/service/backend.env` + `run.ps1` |
| 守护 | 计划任务 `QmtMarketSupervisor` | 计划任务 `QmtGateSupervisor` |

**一句话：研发和回测连 `127.0.0.1:8002`；只有实盘代码连 8001。** 使用说明与数据特性（首次查询会自动让 QMT 准备历史、分钟线只有近一年、板块成分非时点名单等）见 [`docs/guides/research_query.md`](docs/guides/research_query.md)。
上线前自检：`python scripts/query_smoke.py [host:port]`（26 项）、`scripts/query_stress.py`（压测）、`scripts/query_integrity.py`（数据完整性）。

**通用QMT基础服务**，为多个策略、回测和日常研究提供统一的行情、历史数据及交易接口，支持多策略共享同一个QMT账户。Policy、ETF等是调用方；选股、信号、回测规则及各自的数据新鲜度要求留在调用方。

行情查询不按调用方用途限制“只能当天”“只取10根”或“最多半年”。证券、日期、周期、复权、填充及订阅由请求指定；服务负责参数校验、资源保护和后端适配。长历史在外部适配层按原生单次能力分页、检查重叠并合并，不能通过补价、换复权或丢掉缺失区间伪装完整。

新管道适配已提供上述通用读取；默认常驻服务的桥选择仍须显式迁移。交易权限、共享账户隔离和报单保护与行情读取分开，放宽历史查询不会开启交易。

```
业务项目 → QMTClient(SDK) → HTTP / WS → FastAPI 服务端 → QMTService → xtquant → QMT
```

---

## 快速开始

### 服务端（Windows）

```bash
# 1. 安装依赖
uv sync

# 2. 配置环境变量（编辑 .env）
#    必须设置 ACCOUNT_ID 和 MINI_QMT_PATH

# 3. 启动服务
.\run.ps1 start

# 4. 验证
curl http://127.0.0.1:8001/health
```

### Windows 开机自启与看门狗

首次在目标电脑执行一次：

```bat
install_qmt_gate_service.bat
```

它会注册 `QmtGateSupervisor` 与 `QmtRedisWarmup` 计划任务：开机、用户登录和每 5 分钟都会触发；
看门狗单实例运行，发现 HTTP 健康接口不可用或服务进程退出后会重启 qmt_gate。
若底层大 QMT 桥暂时断连，服务保留运行并报告 `connected=false`，看门狗不会盲目重启。
`QmtRedisWarmup` 会唤醒 `Ubuntu-24.04` 并确认其中的 `redis-server` 已运行。

### 客户端 SDK（任何平台）


```python
import asyncio
from qmt_bridge import QMTClient, QMTClientConfig

async def main():
    client = QMTClient(QMTClientConfig(host="127.0.0.1", port=8001))
    assets = await client.get_assets()
    print(f"总资产: ¥{assets.total_asset:,.2f}")

asyncio.run(main())
```

### 成交价格偏差

打开模拟盘 `http://127.0.0.1:8001/ops/` 或实盘 `http://127.0.0.1:8003/ops/`，进入「成交」。按策略、日期、方向或证券筛选后，可导出全部匹配的逐笔成交 CSV。查看全部历史时将起始日填为 `00000000`。[字段与计算口径](./docs/api/reference.md#策略成交价格偏差)

---

## 文档导航

| 文档 | 内容 |
|------|------|
| [架构与源码导读](./docs/guides/architecture.md) | 三层架构、数据流、超时设计、源码阅读路线 |
| [SDK 使用指南](./docs/guides/sdk_guide.md) | SDK 安装、配置、各功能用法、最佳实践 |
| [API 接口参考](./docs/api/reference.md) | 全部 HTTP 接口的参数和返回值说明 |
| [部署与运维](./docs/guides/deployment.md) | 部署步骤、稳定性保障、测试方案 |

---

## 项目结构

```
src/qmt_bridge/
├── main.py                # 服务入口
├── sdk.py                 # 客户端 SDK
└── app/
    ├── core/config.py     # 配置中心
    ├── routers/api.py     # API 路由
    ├── schemas/models.py  # 数据模型
    └── services/
        └── qmt_handler.py # QMT 适配层（核心）
```

---

## 安全提示

- 交易开关 `TRADING_ENABLED` 默认 `False`，开启后才能下单
- 服务默认无认证，仅在受控私有网络中使用
- `.env` 文件包含敏感信息，已在 `.gitignore` 中忽略
