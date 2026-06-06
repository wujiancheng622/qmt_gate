# QMT 数据桥接服务 - 安全指南

本文档说明了如何在使用本项目时保护敏感信息的安全。

## 🔒 重要原则

1. **绝不提交敏感信息到版本控制系统**
2. **使用环境变量或独立的配置文件存储敏感信息**
3. **定期检查提交历史，确保没有意外泄露**

## 📝 敏感信息清单

以下类型的信息被视为敏感信息，**绝不能**提交到GitHub：

### 账户和认证信息
- QMT账户ID（如：8884542315）
- 登录密码
- API密钥
- 访问令牌（Token）
- 证书和私钥文件

### 配置文件
- 包含真实路径的配置（如：`C:\国金证券QMT交易端`）
- 数据库连接字符串
- 第三方服务凭证

### 交易数据
- 真实交易记录
- 账户余额和持仓信息
- 交易策略参数
- 历史成交数据

## 🛡️ 安全实践

### 1. 使用环境变量

```bash
# 创建 .env 文件（已在 .gitignore 中）
cp .env.example .env

# 编辑 .env 文件
MINI_QMT_PATH=C:/国金证券QMT交易端/userdata_mini
ACCOUNT_ID=您的真实账户ID
MOCK_MODE=False
```

### 2. 配置文件隔离

- ✅ 可以上传：`.env.example`（示例配置）
- ❌ 不能上传：`.env`（包含真实配置）
- ✅ 可以上传：`config.py.example`（示例代码）
- ❌ 不能上传：包含真实信息的配置文件

### 3. 提交前检查

使用提供的安全检查脚本：

```bash
# 安装 pre-commit hook
cp scripts/security/pre-commit-security-check.sh .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit

# 手动运行检查
./scripts/security/pre-commit-security-check.sh
```

### 4. 定期审计

```bash
# 检查提交历史中是否有敏感文件
git log --name-only | grep -E "(password|secret|key|token|account)"

# 检查大文件
git rev-list --objects --all | git cat-file --batch-check='%(objecttype) %(objectname) %(objectsize) %(rest)' | sed -n 's/^blob //p' | sort --numeric-sort --key=2 | tail -10
```

## 🚨 应急措施

如果不慎提交了敏感信息：

1. **立即处理**
   ```bash
   # 删除敏感文件
   git rm --cached sensitive_file

   # 添加到 .gitignore
   echo "sensitive_file" >> .gitignore

   # 提交更改
   git commit -m "Remove sensitive file"

   # 强制推送（谨慎使用）
   git push --force
   ```

2. **改写历史（必要时）**
   ```bash
   # 使用 filter-branch 删除历史中的文件
   git filter-branch --force --index-filter \
   'git rm --cached --ignore-unmatch sensitive_file' \
   --prune-empty --tag-name-filter cat -- --all
   ```

3. **轮换密钥**
   - 更改所有暴露的密码和API密钥
   - 通知相关服务提供商
   - 监控异常活动

## 📋 安全检查清单

在提交代码前，请确认：

- [ ] 没有提交 .env 文件
- [ ] 没有硬编码的账户信息
- [ ] 没有包含真实路径的配置
- [ ] 所有敏感文件都在 .gitignore 中
- [ ] 运行了安全检查脚本
- [ ] 检查了提交的文件列表

## 📞 如有疑问

如果您不确定某些信息是否敏感，请遵循以下原则：

- **宁可过于谨慎，也不要泄露**
- **在提交前询问项目维护者**
- **使用加密工具分享敏感配置**

---

**记住：数据安全是每个人的责任！**