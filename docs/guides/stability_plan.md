# QMT Bridge 稳定性测试与监控方案

## 1. 稳定性保障机制

### 服务端 (Windows VM)
- **进程守护**: 建议使用 Supervisor 或 NSSM 将 HTTP 服务注册为系统服务，实现崩溃自动重启。
- **QMT 连接保活**: `qmt_handler.py` 在每次 API 调用前会检查连接状态，但建议增加后台定时心跳任务，每 60 秒检查一次 `trader.connect()` 返回值，若失效则自动重连。
- **异常捕获**: 所有 API 调用均有 `try-except` 包裹，防止单次请求异常导致服务崩溃。

### 客户端 (Linux Host)
- **自动重连**: `client_sdk.py` 中的 `listen_events` 已实现 WebSocket 断线重连机制（每 3 秒重试）。
- **超时重试**: HTTP 请求建议在业务层增加 `retry` 装饰器，处理网络抖动。

## 2. 监控指标

| 指标 | 说明 | 获取方式 |
| :--- | :--- | :--- |
| **QMT 连接状态** | QMT 终端是否连接正常 | `/api/v1/assets` 返回成功即正常 |
| **WebSocket 延迟** | 事件推送延迟 | 比较 `event.timestamp` 与当前系统时间 |
| **HTTP 响应时间** | API 调用耗时 | 客户端记录请求响应时间 |
| **错误率** | 失败请求占比 | 统计 HTTP 500/400 响应数量 |

## 3. 测试计划

1. **长时间运行测试**: 保持 WebSocket 连接 24 小时，记录断连次数。
2. **QMT 重启测试**: 手动重启 Windows 上的 miniQMT 终端，验证中间件是否能自动恢复连接。
3. **网络中断测试**: 模拟网络断开 1 分钟，验证恢复后是否能自动重连。

## 4. 推荐实施动作

- [ ] 在 `qmt_handler.py` 中增加后台心跳线程。
- [ ] 部署 Prometheus + Grafana (可选) 监控 `/metrics` (需引入 prometheus-client)。
- [ ] 编写 `monitor.py` 脚本定期轮询 `/assets` 接口并在失败时发送告警。
