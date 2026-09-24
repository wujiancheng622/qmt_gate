# QMT 数据桥接服务

> **接手请先读 [`HANDOFF.md`](HANDOFF.md)。**
> 下面这张架构图已经不准：`xtquant`（MiniQMT）在 2026-09-18 后不可用，
> 后端早已换成经 Redis RPC 调大 QMT 里的 `xtquant_big_convert` 桥接策略。
> **对外的 HTTP / SDK 契约没变**，所以其余章节仍然适用。

纯粹的**数据桥接服务**，把只能在 Windows/QMT 环境调用的 `xtquant` 能力，包装成标准 HTTP / WebSocket 服务，并额外提供 Python SDK。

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
