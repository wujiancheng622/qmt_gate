import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)


class _JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)

class Settings:
    """QMT Bridge 服务配置
    
    环境变量说明：
    - ACCOUNT_ID: (必需) QMT交易账号
    - MINI_QMT_PATH: QMT安装路径
    - TRADING_ENABLED: 是否启用交易（默认False，防止误操作）
    - MOCK_MODE: Mock模式（用于开发测试）
    - PORT: 服务端口（默认8001）
    - LOG_LEVEL: 日志级别（默认INFO）
    - QMT_CONNECT_TIMEOUT: QMT连接超时（秒，默认10）
    - QMT_OPERATION_TIMEOUT: QMT操作超时（秒，默认30）
    - API_REQUEST_TIMEOUT: API请求超时（秒，默认60）
    - MAX_RETRY_ATTEMPTS: 最大重试次数（默认3）
    """
    def __init__(self):
        # ============ 基础配置 ============
        self.MINI_QMT_PATH = os.getenv("MINI_QMT_PATH", r"C:/国金证券QMT交易端/userdata_mini")
        self.MOCK_MODE = str(os.getenv("MOCK_MODE", "False")).strip().lower() == "true"
        self.ACCOUNT_ID = os.getenv("ACCOUNT_ID")
        if not self.ACCOUNT_ID:
            if self.MOCK_MODE:
                self.ACCOUNT_ID = "MOCK"
            else:
                raise ValueError(
                    "ACCOUNT_ID environment variable is required. "
                    "Please set it in .env file or environment."
                )
        self.HOST = os.getenv("HOST", "0.0.0.0")
        self.PORT = int(os.getenv("PORT", "8001"))
        self.TRADING_ENABLED = str(os.getenv("TRADING_ENABLED", "False")).strip().lower() == "true"
        
        # ============ 超时配置 ============
        # QMT连接超时（启动时连接QMT终端）
        self.QMT_CONNECT_TIMEOUT = int(os.getenv("QMT_CONNECT_TIMEOUT", "10"))
        # QMT单次操作超时（下单、查询等）
        self.QMT_OPERATION_TIMEOUT = int(os.getenv("QMT_OPERATION_TIMEOUT", "30"))
        # API请求总超时（包含队列等待+执行）
        self.API_REQUEST_TIMEOUT = int(os.getenv("API_REQUEST_TIMEOUT", "60"))
        
        # ============ 重试配置 ============
        self.MAX_RETRY_ATTEMPTS = int(os.getenv("MAX_RETRY_ATTEMPTS", "3"))
        self.RETRY_DELAY = float(os.getenv("RETRY_DELAY", "1.0"))  # 秒
        
        # ============ 日志配置 ============
        self.LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
        self.LOG_DIR = os.getenv("LOG_DIR", "logs")
        self.LOG_TO_FILE = str(os.getenv("LOG_TO_FILE", "True")).strip().lower() == "true"
        
        # 确保日志目录存在
        if self.LOG_TO_FILE:
            Path(self.LOG_DIR).mkdir(parents=True, exist_ok=True)

            # Add JSON file handler (keep console logging format managed by uvicorn/default handlers)
            file_handler = logging.FileHandler(Path(self.LOG_DIR) / "service.log", encoding="utf-8")
            file_handler.setFormatter(_JsonLogFormatter())
            root_logger = logging.getLogger()
            root_logger.addHandler(file_handler)
        
        # ============ 安全配置 ============
        # 最大并发请求数（防止过载）
        self.MAX_CONCURRENT_REQUESTS = int(os.getenv("MAX_CONCURRENT_REQUESTS", "100"))
        # 是否在日志中隐藏敏感信息
        self.MASK_SENSITIVE_DATA = str(os.getenv("MASK_SENSITIVE_DATA", "True")).strip().lower() == "true"
        
        # ============ 性能配置 ============
        # 是否启用响应缓存
        self.ENABLE_CACHE = str(os.getenv("ENABLE_CACHE", "False")).strip().lower() == "true"
        self.CACHE_TTL = int(os.getenv("CACHE_TTL", "60"))  # 秒
        
        # ============ 健康检查配置 ============
        self.HEALTH_CHECK_INTERVAL = int(os.getenv("HEALTH_CHECK_INTERVAL", "30"))  # 秒

        # ============ 配置合法性校验 ============
        for name in ("QMT_CONNECT_TIMEOUT", "QMT_OPERATION_TIMEOUT", "API_REQUEST_TIMEOUT"):
            value = getattr(self, name)
            if value <= 0:
                raise ValueError(f"{name} must be a positive integer (got {value})")
        if self.MAX_RETRY_ATTEMPTS < 1:
            raise ValueError(f"MAX_RETRY_ATTEMPTS must be >= 1 (got {self.MAX_RETRY_ATTEMPTS})")
        if self.RETRY_DELAY <= 0:
            raise ValueError(f"RETRY_DELAY must be > 0 (got {self.RETRY_DELAY})")
        if self.MAX_CONCURRENT_REQUESTS < 1:
            raise ValueError(f"MAX_CONCURRENT_REQUESTS must be >= 1 (got {self.MAX_CONCURRENT_REQUESTS})")
        
        # 配置日志级别
        logging.getLogger().setLevel(getattr(logging, self.LOG_LEVEL))
        
        # 打印配置信息（隐藏敏感数据）
        if self.MASK_SENSITIVE_DATA:
            masked_account = self.ACCOUNT_ID[:4] + "***" if len(self.ACCOUNT_ID) > 4 else "***"
        else:
            masked_account = self.ACCOUNT_ID
        
        logging.info(f"QMT Bridge Configuration:")
        logging.info(f"  Account: {masked_account}")
        logging.info(f"  Mock Mode: {self.MOCK_MODE}")
        logging.info(f"  Trading Enabled: {self.TRADING_ENABLED}")
        logging.info(f"  Host: {self.HOST}:{self.PORT}")
        logging.info(f"  Connect Timeout: {self.QMT_CONNECT_TIMEOUT}s")
        logging.info(f"  Operation Timeout: {self.QMT_OPERATION_TIMEOUT}s")
        logging.info(f"  API Timeout: {self.API_REQUEST_TIMEOUT}s")
        logging.info(f"  Max Retries: {self.MAX_RETRY_ATTEMPTS}")


settings = Settings()
