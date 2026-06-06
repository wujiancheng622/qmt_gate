# VM 版本化发布与运维指南

- 不可变发布：每次版本打包到`C:\QMT-bridge\releases\vX.Y.Z`，`current`指向当前版本。
- 双通道：`stable`与`canary`可使用不同端口运行，对外由反向代理或DNS切换。
- 回滚：切换`current`至上一版本并重启服务。

## 构建与部署

- 构建：在Windows执行`powershell scripts/windows/build_release.ps1 v1.0.0`
- 安装服务：`powershell scripts/windows/install_service.ps1`
- 环境变量：通过系统环境或服务级环境变量配置`MINI_QMT_PATH`、`ACCOUNT_ID`、`TRADING_ENABLED`、`PORT`

> 当前实验 VM 环境中，服务直接运行于`C:\Users\zhang\src\qmt_bridge`，由计划任务`QMTBridgeTask`拉起。  
> 该环境等价于“开发/测试直连模式”，后续若切换为版本化发布目录，以版本化目录为准。

## 变更流程

- 所有修改以新版本发布进行，禁止直接改动`current`。（当前实验 VM 为开发直连例外）
- canary验证通过后，切换到stable通道。

### 在实验 VM 上同步代码的推荐方式（真实环境）

- 源代码根目录：`/home/sensen/dev/projects/QMT-bridge/src/qmt_bridge`
- 目标 VM 目录：`C:\Users\zhang\src\qmt_bridge`
- 同步方式（示例）：
  - `scp -r src/qmt_bridge/* zhang@192.168.122.132:src/qmt_bridge/`
- 同步完成后必须执行：
  - `schtasks /end /TN QMTBridgeTask`
  - `schtasks /run /TN QMTBridgeTask`

> 说明：计划任务启动时会重新导入`qmt_bridge.main:app`，只要代码已覆盖且`.pyc/__pycache__`不残留旧版本，就会加载最新逻辑。

## 运行与监控

- 健康检查：访问`http://<vm-host>:<port>/health`，检查`connected`与`mock_mode`
- 追踪：响应头`X-Trace-Id`与`X-Response-Time-ms`
- 故障处理：若`connected=false`，检查MiniQMT登录状态与网络，必要时重启服务。

### 常见排障要点（面向大模型/自动化助手）

- 端口与路由前缀：
  - 默认 HTTP 端口：`8001`
  - 所有业务接口前缀：`/api/v1`（例如：`/api/v1/sectors`）
- 服务侧自检（在 VM 内执行）：
  - `curl http://127.0.0.1:8001/health`
  - `curl http://127.0.0.1:8001/api/v1/sectors`
- 若看到`{"detail":"Not Found"}`：
  - 优先检查是否遗漏`/api/v1`前缀；
  - 再检查`api.py`中是否存在对应路由函数，且已通过`app.include_router(api.router, prefix="/api/v1")`挂载。
- 若端口占用或残留旧进程：
  - 在 VM 中执行：`taskkill /F /IM python.exe`
  - 再重新执行：`schtasks /run /TN QMTBridgeTask`
