# QMT 数据桥接服务

> **接手请先读 [`HANDOFF.md`](HANDOFF.md)。**
> 下面这张架构图已经不准：`xtquant`（MiniQMT）在 2026-09-18 后不可用，
> 后端早已换成经 Redis RPC 调大 QMT 里的 `xtquant_big_convert` 桥接策略。
> **对外的 HTTP / SDK 契约没变**，所以其余章节仍然适用。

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
