# QMT 数据桥接服务 Makefile
# 提供常用的命令快捷方式

.PHONY: help build up down restart logs status clean test security-check

# 默认目标
help:
	@echo "QMT 数据桥接服务 - 常用命令"
	@echo ""
	@echo "Docker 相关:"
	@echo "  make build      - 构建Docker镜像"
	@echo "  make up         - 启动服务"
	@echo "  make down       - 停止服务"
	@echo "  make restart    - 重启服务"
	@echo "  make logs       - 查看日志"
	@echo "  make status     - 查看服务状态"
	@echo "  make clean      - 清理Docker资源"
	@echo ""
	@echo "安全相关:"
	@echo "  make security-check - 运行安全检查"
	@echo "  make test       - 运行测试"
	@echo ""
	@echo "其他:"
	@echo "  make install    - 安装依赖"
	@echo "  make dev         - 开发模式启动"

# Docker 命令
build:
	@echo "构建Docker镜像..."
	docker-compose build

up:
	@echo "启动QMT桥接服务..."
	docker-compose up -d
	@echo "服务已启动，访问: http://localhost:8001"

down:
	@echo "停止QMT桥接服务..."
	docker-compose down

restart:
	@echo "重启QMT桥接服务..."
	docker-compose restart

logs:
	docker-compose logs -f

status:
	@echo "服务状态:"
	docker-compose ps

# 带监控启动
up-monitoring:
	@echo "启动服务（含监控）..."
	docker-compose --profile monitoring up -d
	@echo "服务已启动"
	@echo "API: http://localhost:8001"
	@echo "Prometheus: http://localhost:9090"
	@echo "Grafana: http://localhost:3000"

# 清理命令
clean:
	@echo "清理Docker资源..."
	docker-compose down -v
	docker system prune -f

# 开发相关
install:
	@echo "安装Python依赖..."
	pip install -r src/qmt_bridge/requirements.txt

dev:
	@echo "开发模式启动..."
	cd src/qmt_bridge && python -m uvicorn main:app --reload --host 0.0.0.0 --port 8001

# 测试
test:
	@echo "运行所有测试..."
	python -m pytest tests/ -v

test-unit:
	@echo "运行单元测试..."
	python -m pytest tests/unit/ -v

test-integration:
	@echo "运行集成测试..."
	python -m pytest tests/integration/ -v

# 安全检查
security-check:
	@echo "执行安全检查..."
	./scripts/security/pre-commit-security-check.sh

# 快速测试连接
test-api:
	@echo "测试API连接..."
	curl -f http://localhost:8001/api/v1/assets || (echo "服务未运行或连接失败" && exit 1)

# 更新服务
update:
	@echo "更新服务..."
	git pull
	docker-compose build --no-cache
	docker-compose up -d

# 查看资源使用
stats:
	docker stats --no-stream

# 进入容器调试
shell:
	docker-compose exec qmt-bridge bash

# 查看容器信息
inspect:
	docker inspect qmt-bridge | grep -A 10 "Mounts\|Env\|Ports"