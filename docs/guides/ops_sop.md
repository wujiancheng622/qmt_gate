# QMT Bridge 运维标准作业程序 (SOP)

## 1. 故障分级与响应
| 等级 | 现象 | 影响 | 响应时效 | 处理流程 |
| :--- | :--- | :--- | :--- | :--- |
| **P0 (Critical)** | MiniQMT 进程崩溃/未运行 | 无法交易，行情中断 | 立即 | [流程A：重启 MiniQMT](#流程a-重启-miniqmt) |
| **P1 (High)** | Bridge 服务 `connected: false` | 无法交易 | < 15分钟 | [流程B：检查连接与重启服务](#流程b-检查连接与重启服务) |
| **P2 (Medium)** | 偶发 WS 断连/API 超时 | 数据延迟 | < 2小时 | [流程C：网络与性能排查](#流程c-网络与性能排查) |

## 2. 常用检查命令 (VM PowerShell)
- **检查服务状态**:
  ```powershell
  Get-Service QMTBridge
  Invoke-RestMethod -Uri "http://localhost:8001/health"
  ```
- **检查 MiniQMT 进程**:
  ```powershell
  Get-Process XtMiniQmt
  ```
- **查看日志**:
  - Bridge 日志: `C:\QMT-bridge\logs\service.log` (或 stdout)
  - Watchdog 日志: `C:\QMT-bridge\logs\watchdog.log`

## 3. 故障处理流程

### 流程A: 重启 MiniQMT
1. 远程登录 VM (RDP/VNC)。
2. 检查是否有弹窗报错，截图留存。
3. 终止所有 `XtMiniQmt.exe` 进程。
4. 运行桌面的 `MiniQMT` 快捷方式。
5. **关键**: 确保勾选“独立交易”/“极简模式”，输入账号密码并登录。
6. 保持窗口运行（最小化即可，不可退出）。
7. 执行 [流程B](#流程b-检查连接与重启服务) 恢复 Bridge 连接。

### 流程B: 检查连接与重启服务
1. 访问健康接口 `http://localhost:8001/health`。
2. 若 `connected: false`:
   - 重启服务: `Restart-Service QMTBridge`
   - 等待 10 秒再次检查 health。
3. 若服务未运行 (`Get-Service` 显示 Stopped):
   - 启动服务: `Start-Service QMTBridge`

### 流程C: 网络与性能排查
1. 检查 VM 防火墙是否允许 8001 端口入站。
2. 检查宿主机到 VM 的网络连通性 (`ping`, `telnet`).
3. 检查 `service.log` 中的 `X-Response-Time-ms` 是否过高，排查资源占用。

## 4. 版本发布与回滚
- **发布**:
  1. 在宿主机生成构建包。
  2. 拷贝至 VM `C:\QMT-bridge\releases\vX.Y.Z`。
  3. 运行 `C:\QMT-bridge\scripts\switch_version.ps1 vX.Y.Z` (需编写此脚本或手动切换软链)。
  4. 重启服务。
- **回滚**:
  1. 将软链 `current` 指回上一版本目录。
  2. 重启服务 `Restart-Service QMTBridge`。

## 5. 定期维护
- **每日**: Watchdog 自动巡检（已配置）。
- **每周**: 检查磁盘空间（日志清理），手工登录 VM 确认弹窗/升级提示。
- **每月**: 在非交易时段重启 VM 与 MiniQMT，释放资源。
