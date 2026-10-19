# 部署与运维

本文档涵盖服务端部署、稳定性保障和测试方案。

---

## 1. 服务端部署

### 1.1 环境要求

- **操作系统**：Windows（QMT 客户端依赖）
- **Python**：3.11+
- **依赖管理**：UV
- **QMT 终端**：需提前安装并登录 Mini QMT

### 1.1b 研发行情服务 8002（与 8001 并存）

- 配置：`runtime/service/market.env`（不进 git，含 `QMT_ROLE=market`、`PORT=8002`、核心 pipe/SDK/密钥路径、放宽的超时），模板见 `docs/guides/market.env.example`。
- 启动/停止/健康：`.un_market.ps1 start|stop|health`；开机自启与自动拉起靠计划任务 `QmtMarketSupervisor`（`service/qmt_market_supervisor.ps1`，不健康约 45 秒内重启）。
- 控制密钥只用于让 QMT 下载历史窗口，8002 不能下单。QMT 重启后 8002 会自己重连（实测约 9 秒），但 QMT 里的核心策略需要有人重新启动。
- 验收：`python scripts/query_smoke.py 127.0.0.1:8002`。

### 1.2 启动步骤

```bash
# 1. 安装依赖
uv sync

# 2. 配置环境变量（编辑 .env）
# 必须设置：ACCOUNT_ID、MINI_QMT_PATH
# 可选设置：TRADING_ENABLED、PORT、各种超时参数

# 3. 启动服务
.\run.ps1 start
# 或
uv run qmt-bridge
```

### 1.3 关键环境变量

| 变量 | 必填 | 默认值 | 说明 |
|------|------|--------|------|
| `ACCOUNT_ID` | 是 | - | QMT 交易账号 |
| `MINI_QMT_PATH` | 否 | `C:/国金证券QMT交易端/userdata_mini` | QMT 用户数据目录 |
| `XTQUANT_PATH` | 否 | - | xtquant 库目录（自动加到 sys.path） |
| `TRADING_ENABLED` | 否 | `False` | 交易开关，`True` 才能下单 |
| `HOST` | 否 | `0.0.0.0` | 监听地址 |
| `PORT` | 否 | `8001` | 服务端口 |
| `QMT_CONNECT_TIMEOUT` | 否 | `10` | 连接超时（秒） |
| `QMT_OPERATION_TIMEOUT` | 否 | `30` | 操作超时（秒） |
| `API_REQUEST_TIMEOUT` | 否 | `60` | 请求超时（秒） |
| `MAX_CONCURRENT_REQUESTS` | 否 | `100` | 最大并发数 |

### 1.4 连通性验证

```bash
# 健康检查
curl http://127.0.0.1:8001/health
# 预期: {"status":"ok","connected":true}

# 资产查询
curl http://127.0.0.1:8001/api/v1/assets
```

---

## 2. 稳定性保障

### 2.1 进程守护

建议使用 NSSM 或 Windows 计划任务将服务注册为系统服务，实现崩溃自动重启。

参考脚本：`scripts/windows/watchdog.ps1`

### 2.2 QMT 连接保活

当前实现：每次 API 调用前检查 `self.connected` 状态。

建议增强：增加后台定时心跳任务，每 60 秒检查 `trader.connect()` 返回值，若失效则自动重连。

### 2.3 异常兜底

所有 API 调用均被 `try-except` 包裹，单次请求异常不会导致服务崩溃。异常按类型映射为 HTTP 状态码（见 [架构文档](./architecture.md#44-错误码映射)）。

### 2.4 监控指标

| 指标 | 获取方式 |
|------|----------|
| QMT 连接状态 | `GET /health` 检查 `connected` 字段 |
| HTTP 响应时间 | 响应头 `X-Response-Time-ms` |
| 请求追踪 | 响应头 `X-Trace-Id` |
| WebSocket 延迟 | 比较 `event.timestamp` 与当前时间 |
| 错误率 | 统计非 200 响应数量 |

### 2.5 推荐实施

- [ ] 在 `qmt_handler.py` 中增加后台心跳线程
- [ ] 部署 Prometheus + Grafana（可选）监控 `/metrics`
- [ ] 编写监控脚本定期轮询 `/health`，失败时告警

---

## 3. 测试方案

### 3.1 测试类型

| 类型 | 范围 |
|------|------|
| 单元测试 | Service 层数据映射、路由层参数校验、SDK 层错误容错 |
| 集成测试 | 端到端：客户端 → HTTP → QMT → 返回 |
| 性能测试 | 延迟与并发 |
| 稳定性测试 | 长时间运行、断线重连 |

### 3.2 集成测试覆盖

| 分类 | 接口 | 验证点 |
|------|------|--------|
| 账户 | `/assets`、`/positions` | 数据结构正确、字段完整 |
| 行情 | `/tick`、`/market_data` | 1m/5m/1d 周期、复权类型 |
| 交易 | `/orders` → `DELETE /orders/{id}` → `/trades` | 深度价外测试单 + 撤单 |
| 板块 | `/sectors`、`/sector_stocks`、`/instrument` | 中文板块名 URL 编码 |
| 扩展 | `/dividends`、`/calendar` | 不支持的接口优雅降级 |
| WebSocket | `/ws/events` | ORDER_UPDATE、TRADE_REPORT 推送 |

### 3.3 性能标准

| 接口类型 | P50 延迟 | P90 延迟 |
|----------|----------|----------|
| 普通查询 | ≤ 50ms | ≤ 100ms |
| K线历史 | ≤ 300ms | ≤ 600ms |
| WebSocket 事件 | ≤ 200ms | - |

并发 50 请求：错误率 ≤ 0.1%，超时率 ≤ 0.5%。

### 3.4 稳定性测试计划

1. **长时间运行**：保持 WebSocket 连接 24 小时，记录断连次数
2. **QMT 重启**：手动重启 miniQMT 终端，验证服务能否自动恢复
3. **网络中断**：模拟断网 1 分钟，验证恢复后能否自动重连

### 3.5 测试脚本

```bash
# 全接口覆盖测试
python examples/full_coverage_test.py

# SDK 用法演示
python examples/client_usage.py
```
