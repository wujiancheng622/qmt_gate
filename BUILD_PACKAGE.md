# QMT Bridge 客户端包构建指南

本文档说明如何构建和发布`qmt-data-bridge` Python包。

## 前置要求

```bash
pip install build twine
```

## 构建流程

### 1. 更新版本号

同步更新以下文件中的版本号：
- `pyproject.toml` → `version = "2.1.0"`
- `VERSION` → `v2.1.0`

### 2. 清理旧构建

```bash
rm -rf dist/ build/ *.egg-info
```

### 3. 构建包

```bash
python -m build
```

这会在`dist/`目录生成两个文件：
- `qmt_data_bridge-2.1.0-py3-none-any.whl` (wheel包)
- `qmt_data_bridge-2.1.0.tar.gz` (源码包)

### 4. 本地测试

```bash
# 创建测试环境
python -m venv test_env
source test_env/bin/activate

# 安装本地包
pip install dist/qmt_data_bridge-2.1.0-py3-none-any.whl

# 测试导入
python -c "from qmt_bridge import QMTClient, QMTClientConfig; print('OK')"

# 运行示例
python examples/client_usage.py
```

### 5. 检查包内容

```bash
# 查看wheel内容
unzip -l dist/qmt_data_bridge-2.1.0-py3-none-any.whl

# 查看源码包内容
tar -tzf dist/qmt_data_bridge-2.1.0.tar.gz
```

### 6. 上传到PyPI (可选)

#### 测试PyPI（推荐先测试）
```bash
python -m twine upload --repository testpypi dist/*
# 输入TestPyPI的用户名和密码

# 从TestPyPI安装测试
pip install --index-url https://test.pypi.org/simple/ qmt-data-bridge
```

#### 正式PyPI
```bash
python -m twine upload dist/*
# 输入PyPI的用户名和密码
```

## 仅用于内部项目

如果仅在内部使用，可以通过以下方式安装：

### 方式1: 从本地文件安装
```bash
pip install /path/to/QMT-bridge/dist/qmt_data_bridge-2.1.0-py3-none-any.whl
```

### 方式2: 从Git仓库安装
```bash
# SSH
pip install git+ssh://git@github.com/your-org/QMT-bridge.git

# HTTPS
pip install git+https://github.com/your-org/QMT-bridge.git

# 指定分支/标签
pip install git+https://github.com/your-org/QMT-bridge.git@v2.1.0
```

### 方式3: 可编辑模式安装（开发用）
```bash
cd /path/to/QMT-bridge
pip install -e .
```

## requirements.txt集成

在其他项目的`requirements.txt`中添加：

```txt
# 从PyPI安装（如果已发布）
qmt-data-bridge==2.1.0

# 从Git仓库安装
qmt-data-bridge @ git+https://github.com/your-org/QMT-bridge.git@v2.1.0

# 从本地路径安装
qmt-data-bridge @ file:///path/to/QMT-bridge/dist/qmt_data_bridge-2.1.0-py3-none-any.whl
```

## Docker集成

在Dockerfile中：

```dockerfile
FROM python:3.11-slim

# 方式1: 从PyPI安装
RUN pip install qmt-data-bridge==2.1.0

# 方式2: 从本地wheel安装
COPY dist/qmt_data_bridge-2.1.0-py3-none-any.whl /tmp/
RUN pip install /tmp/qmt_data_bridge-2.1.0-py3-none-any.whl
```

## 常见问题

### Q1: 如何只安装SDK，不安装服务端依赖？
**A**: 默认安装只包含SDK核心依赖（aiohttp, pydantic）。服务端依赖是可选的。

### Q2: 如何更新已安装的包？
**A**: 
```bash
pip install --upgrade qmt-data-bridge
```

### Q3: 如何卸载？
**A**: 
```bash
pip uninstall qmt-data-bridge
```

### Q4: 构建失败怎么办？
**A**: 检查：
1. pyproject.toml语法是否正确
2. 所有依赖是否可用
3. Python版本是否>=3.11
4. 执行`pip install --upgrade build`更新构建工具

### Q5: 如何验证包的完整性？
**A**: 
```bash
# 检查包元数据
python -m twine check dist/*

# 查看已安装包信息
pip show qmt-data-bridge
```

## 版本发布清单

- [ ] 更新`VERSION`文件
- [ ] 更新`pyproject.toml`中的version
- [ ] 更新`README_SDK.md`中的更新日志
- [ ] 清理旧构建: `rm -rf dist/ build/`
- [ ] 构建新包: `python -m build`
- [ ] 本地测试: `pip install dist/*.whl`
- [ ] 运行示例: `python examples/client_usage.py`
- [ ] 创建Git标签: `git tag v2.1.0`
- [ ] 推送标签: `git push origin v2.1.0`
- [ ] (可选) 上传PyPI: `twine upload dist/*`

## 自动化脚本

创建`scripts/build_and_test.sh`:

```bash
#!/bin/bash
set -e

echo "🔨 开始构建 QMT Data Bridge 客户端包..."

# 清理
echo "🧹 清理旧构建..."
rm -rf dist/ build/ *.egg-info

# 构建
echo "📦 构建包..."
python -m build

# 测试
echo "🧪 创建测试环境..."
rm -rf test_env
python -m venv test_env
source test_env/bin/activate

echo "📥 安装包..."
pip install dist/*.whl

echo "✅ 测试导入..."
python -c "from qmt_bridge import QMTClient; print('✅ 导入成功')"

echo "🎉 构建完成！"
ls -lh dist/
```

使用：
```bash
chmod +x scripts/build_and_test.sh
./scripts/build_and_test.sh
```

## 参考链接

- Python打包指南: https://packaging.python.org/
- PyPI: https://pypi.org/
- TestPyPI: https://test.pypi.org/
- Twine文档: https://twine.readthedocs.io/
