# QMT Bridge 部署策略与约束

**生效日期**: 2025-12-13  
**最后更新**: 2025-12-13  
**版本**: 1.0  

---

## 核心原则

### ⚠️ 强制约束

> **任何代码修改必须立即部署到生产VM，开发环境测试不代表生产可用。**

本项目采用 **Linux开发 + Windows VM生产** 的混合架构：
- **开发环境**: Linux主机 (`/home/sensen/dev/projects/QMT-bridge`)
- **生产环境**: Windows VM (`192.168.122.132`, `C:\qmt-bridge`)

**代码修改在开发环境通过编译和单元测试≠生产环境可用**，必须完成VM部署并验证后才算完成。

---

## 部署流程

### 1. 开发阶段
```bash
# 在Linux开发环境修改代码
cd /home/sensen/dev/projects/QMT-bridge
# 修改 src/qmt_bridge/*.py

# 更新版本号
echo "v2.X.Y" > VERSION
# 同步更新 pyproject.toml
```

### 2. 本地验证
```bash
# 编译检查
python -m compileall -q src

# Mock模式测试
export MOCK_MODE=true
python -m qmt_bridge.main &
sleep 3
curl http://localhost:8001/health
pkill -f qmt_bridge.main
```

### 3. 打包部署 (必须执行)
```bash
# 打包
tar czf /tmp/qmt-bridge-v2.X.Y.tar.gz \
    --exclude='.git' --exclude='__pycache__' --exclude='*.pyc' \
    --exclude='.venv' --exclude='logs' --exclude='tests' \
    src/ pyproject.toml VERSION README.md

# 上传到VM
scp /tmp/qmt-bridge-v2.X.Y.tar.gz zhang@192.168.122.132:C:/Users/zhang/

# 在VM上部署
ssh zhang@192.168.122.132 'powershell -Command "
    # 停止旧服务
    Get-Process | Where-Object {\$_.Name -like \"*python*\"} | Stop-Process -Force -ErrorAction SilentlyContinue;
    
    # 创建新版本目录
    New-Item -Path C:\\qmt-bridge\\releases\\v2.X.Y -ItemType Directory -Force;
    
    # 解压文件 (手动或使用临时脚本)
    # 注意：需要手动复制文件到 C:\\qmt-bridge\\releases\\v2.X.Y
"'

# 使用scp直接传输
mkdir -p /tmp/qmt-vX.X.Y-deploy
cp -r src pyproject.toml VERSION README.md /tmp/qmt-vX.X.Y-deploy/
find /tmp/qmt-vX.X.Y-deploy -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null
scp -r /tmp/qmt-vX.X.Y-deploy/* zhang@192.168.122.132:'C:/qmt-bridge/releases/vX.X.Y/'
```

### 4. 切换版本与重启
```bash
ssh zhang@192.168.122.132 'powershell -Command "
    # 删除旧symlink
    if (Test-Path C:\\qmt-bridge\\current) {
        Remove-Item C:\\qmt-bridge\\current -Force;
    }
    
    # 创建新symlink
    cmd /c mklink /D C:\\qmt-bridge\\current C:\\qmt-bridge\\releases\\v2.X.Y;
    
    # 显示版本确认
    Get-Content C:\\qmt-bridge\\current\\VERSION;
    
    # 启动服务
    Start-Process -FilePath python -ArgumentList \"-m\", \"qmt_bridge.main\" \
        -WorkingDirectory C:\\qmt-bridge\\current -WindowStyle Hidden;
"'
```

### 5. 验证部署 (必须执行)
```bash
# 等待服务启动
sleep 10

# 健康检查
curl http://192.168.122.132:8001/health
# 预期输出: {"status":"ok","connected":true,"mock_mode":false}

# 核心接口测试
curl http://192.168.122.132:8001/api/v1/assets
curl http://192.168.122.132:8001/api/v1/positions
curl http://192.168.122.132:8001/api/v1/orders

# 完整回归测试
cd /home/sensen/dev/projects/QMT-bridge
.venv/bin/python comprehensive_api_test.py
```

---

## 部署检查清单

### Pre-deployment Checklist
- [ ] 版本号已更新 (`VERSION` 和 `pyproject.toml` 同步)
- [ ] 代码编译无错误 (`python -m compileall -q src`)
- [ ] 本地Mock模式测试通过
- [ ] 所有import路径使用相对导入 (`from .app.xxx` 而非 `from app.xxx`)
- [ ] 文档已更新 (如果API有变化)
- [ ] 变更日志已记录

### Deployment Checklist  
- [ ] 文件已上传到VM (`releases/vX.X.Y/`)
- [ ] symlink已切换 (`current -> releases/vX.X.Y`)
- [ ] 服务已重启 (Python进程运行中)
- [ ] `/health` 接口返回200
- [ ] 至少3个核心业务接口测试通过
- [ ] `comprehensive_api_test.py` 通过率 >80%

### Post-deployment Checklist
- [ ] 生产日志无ERROR级别错误 (`C:\qmt-bridge\logs\service.log`)
- [ ] QMT连接正常 (`"connected":true`)
- [ ] 性能符合预期 (响应时间<3s)
- [ ] 旧版本已标记 (`releases/v2.X.Y-old/`)

---

## 回滚流程

如果部署后发现严重问题，立即回滚：

```bash
ssh zhang@192.168.122.132 'powershell -Command "
    # 停止故障版本
    Get-Process | Where-Object {\$_.Name -like \"*python*\"} | Stop-Process -Force;
    
    # 切换回旧版本
    Remove-Item C:\\qmt-bridge\\current -Force;
    cmd /c mklink /D C:\\qmt-bridge\\current C:\\qmt-bridge\\releases\\v2.X.Y-old;
    
    # 重启服务
    Start-Process -FilePath python -ArgumentList \"-m\", \"qmt_bridge.main\" \
        -WorkingDirectory C:\\qmt-bridge\\current -WindowStyle Hidden;
"'

# 验证回滚
sleep 10
curl http://192.168.122.132:8001/health
```

---

## 版本管理规范

### 版本号规则
遵循语义化版本 (Semantic Versioning):
- **v2.X.0**: 主要功能升级或架构变更
- **v2.X.Y**: 次要功能添加或优化
- **v2.X.Y-hotfix**: 紧急修复

### 版本目录结构
```
C:\qmt-bridge\
├── current -> releases\v2.1.0 (symlink)
├── releases\
│   ├── v2.0.0\
│   ├── v2.0.1\
│   ├── v2.1.0\           ← 当前生产版本
│   └── v2.1.1\           ← 待发布版本
└── logs\
    └── service.log
```

---

## 常见错误与解决

### 问题1: "代码已改但生产未更新"
**原因**: 只在开发环境测试，未执行部署流程  
**解决**: 严格执行本文档的"部署流程"章节

### 问题2: "Import Error after deployment"
**原因**: 使用绝对导入 (`from app.xxx`)  
**解决**: 改为相对导入 (`from .app.xxx`)

### 问题3: "服务启动失败"
**原因**: Python环境路径错误或依赖缺失  
**检查**:
```powershell
cd C:\qmt-bridge\current
python --version  # 应返回 Python 3.x
python -m qmt_bridge.main  # 手动启动查看错误
```

### 问题4: "Symlink创建失败"
**原因**: Windows需要管理员权限创建符号链接  
**解决**: 使用 `cmd /c mklink /D` 而非PowerShell的 `New-Item -ItemType SymbolicLink`

---

## 监控与告警

### 日志位置
- **生产日志**: `C:\qmt-bridge\logs\service.log`
- **格式**: JSON结构化日志 (v2.1.0+)

### 监控指标
- **健康检查**: 每5分钟检查 `/health` 接口
- **QMT连接**: 监控 `"connected":true/false`
- **错误率**: 监控日志中ERROR级别的数量
- **响应时间**: API平均响应时间应<3秒

### 推荐工具
- **Cron定时检查**:
  ```bash
  */5 * * * * curl -f http://192.168.122.132:8001/health || echo "Service DOWN" | mail -s "QMT Bridge Alert" admin@example.com
  ```

---

## 项目记忆约束

> 本约束同时写入项目memory，确保所有AI助手都能遵守。

### 对后续所有LLM/AI的强制要求

1. **部署意识**: 每次修改代码后必须主动询问："是否需要立即部署到生产VM？"
2. **验证意识**: 部署后必须运行 `comprehensive_api_test.py` 验证
3. **文档同步**: API变更必须同步更新 `docs/api/reference.md`
4. **版本管理**: 修改代码必须同步更新 `VERSION` 文件
5. **检查清单**: 使用本文档的检查清单逐项确认

### 禁止行为
- ❌ 修改代码后仅在开发环境测试就认为完成
- ❌ 跳过部署流程直接告知用户"已完成"
- ❌ 不执行验证测试就关闭任务
- ❌ 修改API接口但不更新文档

---

## 历史教训

### 2025-12-13: v2.1.0首次部署
**背景**: 完成企业级稳定性升级 (timeout/retry/concurrency)  
**问题**: 修改完成后误以为影响生产，实际生产仍运行v2.0.1  
**教训**: 开发环境改动≠生产环境生效，必须完成部署流程  
**改进**: 创建本《部署策略与约束》文档

---

**维护人**: 开发团队  
**审批人**: 项目负责人  
**下次审查**: 2026-01-13
