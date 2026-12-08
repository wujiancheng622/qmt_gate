"""QMT Bridge 配置中心。

这个模块集中管理服务端运行所需的全部环境变量，并在导入阶段完成：

1. 读取环境变量
2. 进行默认值填充
3. 做基础合法性校验
4. 初始化日志系统

这样其他模块只需要 `from ..core.config import settings`，
就可以拿到一份已经完成校验和初始化的配置对象。
"""

import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).parent.parent.parent.parent.parent

# 仓库根目录必须在 sys.path 上。
#
# 桥的 Redis 凭据不在 .env 里，而在根目录的
# `bigqmt_signal_trader_client_config.py`（gitignore 掉的私有文件）里，
# 由 `load_client_config()` **按模块名 import**。所以根目录不在 sys.path 上
# 时它就静默返回空配置 —— 没有密码，Redis 回 `NOAUTH Authentication required`，
# 服务照常启动、进重连循环、`/health` 报 connected:false，**只字不提真正的原因**。
#
# 这取决于怎么启动：`python -m uvicorn ...` 会把 CWD 放进 sys.path（能用），
# 而 `uv run qmt-bridge` 走 console script，sys.path[0] 是 venv 的 Scripts
# 目录（不能用）—— 也就是仓库自带的 `run.ps1 start` 恰好是坏的那一种。
# 与其要求每种启动方式都自己设 PYTHONPATH，不如在这里自己补上。
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# 加载 .env 文件（如果存在）
try:
    from dotenv import load_dotenv
    _env_file = _REPO_ROOT / ".env"
    if _env_file.exists():
        load_dotenv(_env_file)
        logging.info(f"Loaded .env from: {_env_file}")
except ImportError:
    pass  # python-dotenv 未安装，忽略

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)


class _JsonLogFormatter(logging.Formatter):
    """把日志格式化成 JSON 字符串，便于文件落盘和机器分析。"""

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
    """QMT Bridge 服务配置。

    这个类不是单纯的“字段容器”，它还承担了以下职责：

    - 从环境变量读取配置
    - 设置默认值
    - 对关键参数做合法性检查
    - 初始化日志落盘
    - 在启动时打印脱敏后的核心配置

    环境变量说明：
    - ACCOUNT_ID: (必需) QMT交易账号
    - MINI_QMT_PATH: QMT安装路径
    - TRADING_ENABLED: 是否启用交易（默认False，防止误操作）
    - PORT: 服务端口（默认8001）
    - LOG_LEVEL: 日志级别（默认INFO）
    - QMT_CONNECT_TIMEOUT: QMT连接超时（秒，默认10）
    - QMT_OPERATION_TIMEOUT: QMT操作超时（秒，默认30）
    - API_REQUEST_TIMEOUT: API请求超时（秒，默认60）
    - MAX_RETRY_ATTEMPTS: 最大重试次数（默认3）
    """

    @property
    def simulation_order_replacement_enabled(self) -> bool:
        return (self.PORT == 8001 and self.QMT_ROLE == "full"
                and self.SIMULATION_ORDER_REPLACEMENT_ENABLED
                and self.SHARED_ACCOUNT_MODE == "enforced"
                and self.SHARED_ACCOUNT_ORDER_WRITES_ENABLED and self.TRADING_ENABLED)

    @property
    def real_policy_order_replacement_enabled(self) -> bool:
        return (self.PORT == 8003 and self.QMT_ROLE == "full"
                and self.REAL_POLICY_ORDER_REPLACEMENT_ENABLED
                and self.SHARED_ACCOUNT_MODE == "enforced"
                and self.SHARED_ACCOUNT_ORDER_WRITES_ENABLED and self.TRADING_ENABLED)

    def order_replacement_enabled_for(self, strategy_id: str) -> bool:
        return (self.simulation_order_replacement_enabled
                or (strategy_id == "policy" and self.real_policy_order_replacement_enabled))

    def __init__(self):
        # ============ 基础配置 ============
        # XTQUANT_PATH: xtquant 接口库所在目录（包含 xtquant 子目录的父目录）
        # 例如: D:/src/etf/QMT-bridge/xtquant_250516
        # 如果设置了，会自动加到 sys.path，使 import xtquant 能正常工作
        self.XTQUANT_PATH = os.getenv("XTQUANT_PATH", "")
        if self.XTQUANT_PATH:
            xtquant_dir = Path(self.XTQUANT_PATH)
            if xtquant_dir.exists() and str(xtquant_dir) not in sys.path:
                sys.path.insert(0, str(xtquant_dir))
                logging.info(f"Added XTQUANT_PATH to sys.path: {xtquant_dir}")

        # ============ 后端选择 ============
        # legacy: 旧 0.3.53 Redis 桥（默认，行为不变）。
        # core_readonly: 固定 .65 单文件核心经 pipe 只读接入；金融方法永关。
        # core: 同一核心，带控制密钥；只允许经共享账户协调器报撤（须 enforced）。
        # 必须在导入 bigqmt_signal_trader 之前定下来：同一进程里已缓存的 .53
        # 模块不能半热切成 .65，所以这里把审过的 SDK 目录放到 sys.path 最前。
        self.QMT_BACKEND = os.getenv("QMT_BACKEND", "legacy").strip().lower()
        if self.QMT_BACKEND not in ("legacy", "core_readonly", "core"):
            raise ValueError("QMT_BACKEND must be legacy/core_readonly/core")
        self.QMT_CORE_SDK_PATH = os.getenv("QMT_CORE_SDK_PATH", "").strip()
        self.QMT_CORE_PIPE_NAME = os.getenv("QMT_CORE_PIPE_NAME", "").strip()
        self.QMT_CORE_KEY_FILE = os.getenv("QMT_CORE_KEY_FILE", "").strip()
        # full: account + trading + market queries (port 8001).
        # market: general market-data queries only (research/backtest, port 8002):
        # no ledger, no account routes, writes can never be enabled. The key (if
        # given) is only used to ask QMT to download history windows.
        self.QMT_ROLE = os.getenv("QMT_ROLE", "full").strip().lower()
        if self.QMT_ROLE not in ("full", "market"):
            raise ValueError("QMT_ROLE must be full/market")
        if self.QMT_ROLE == "market":
            os.environ["TRADING_ENABLED"] = "False"
            os.environ["SHARED_ACCOUNT_MODE"] = "off"
        if self.QMT_BACKEND == "core":
            if not self.QMT_CORE_KEY_FILE or not Path(self.QMT_CORE_KEY_FILE).is_file():
                raise ValueError("core backend requires an existing QMT_CORE_KEY_FILE")
            if self.QMT_ROLE == "full" and os.getenv("SHARED_ACCOUNT_MODE", "off").strip().lower() != "enforced":
                raise ValueError("core backend writes only through SHARED_ACCOUNT_MODE=enforced")
        if self.QMT_BACKEND in ("core_readonly", "core"):
            sdk_dir = Path(self.QMT_CORE_SDK_PATH) if self.QMT_CORE_SDK_PATH else None
            if sdk_dir is None or not (sdk_dir / "bigqmt_signal_trader" / "__init__.py").is_file():
                raise ValueError("core_readonly requires QMT_CORE_SDK_PATH containing bigqmt_signal_trader")
            if not self.QMT_CORE_PIPE_NAME:
                raise ValueError("core_readonly requires an explicit QMT_CORE_PIPE_NAME")
            # The SDK auto-loads a client config at import; never fall back to
            # the repo-root legacy Redis config for the pipe core.
            if not os.getenv("BIGQMT_CLIENT_CONFIG_MODULE", "").strip():
                raise ValueError("core_readonly requires an explicit BIGQMT_CLIENT_CONFIG_MODULE")
            if "bigqmt_signal_trader" in sys.modules:
                raise RuntimeError("bridge SDK already imported; select QMT_BACKEND before import")
            os.environ.update(BIGQMT_RPC_TRANSPORT="pipe", BIGQMT_REDIS_ENABLED="false",
                              BIGQMT_FORMULA_ENABLED="false", BIGQMT_LOCAL_CACHE_ENABLED="false",
                              BIGQMT_FULL_TICK_CACHE_ENABLED="false")
            sys.path.insert(0, str(sdk_dir.resolve()))

        # MINI_QMT_PATH 通常指向 mini QMT 的用户数据目录。
        # 这里给了一个常见默认值，方便在标准部署环境中直接启动。
        self.MINI_QMT_PATH = os.getenv("MINI_QMT_PATH", r"C:/国金证券QMT交易端/userdata_mini")

        self.ACCOUNT_ID = os.getenv("ACCOUNT_ID")
        if not self.ACCOUNT_ID:
            raise ValueError(
                "ACCOUNT_ID environment variable is required. "
                "Please set it in .env file or environment."
            )
        # 默认仅监听回环地址。需要跨主机访问时必须显式配置 HOST，
        # 并由部署层提供防火墙/访问控制。
        self.HOST = os.getenv("HOST", "127.0.0.1")
        self.PORT = int(os.getenv("PORT", "8001"))
        # Label on the read-only /ops/ page; empty uses 模拟盘/实盘 for 8001/8003, else the port.
        self.OPS_LABEL = os.getenv("OPS_LABEL", "").strip()

        # 交易开关是最重要的安全阀之一。
        # 即便服务已经连上真实 QMT，只要这里是 False，下单接口也会被路由层拒绝。
        self.TRADING_ENABLED = str(os.getenv("TRADING_ENABLED", "False")).strip().lower() == "true"
        # OFF preserves the current gateway. SHADOW disables shared writes only; ENFORCED
        # blocks all legacy direct orders/cancels and requires strategy-scoped
        # order submission. Neither mode is activated by merely importing code.
        self.SHARED_ACCOUNT_MODE = os.getenv("SHARED_ACCOUNT_MODE", "off").strip().lower()
        if self.SHARED_ACCOUNT_MODE not in ("off", "shadow", "enforced"):
            raise ValueError("SHARED_ACCOUNT_MODE must be off/shadow/enforced")
        self.SHARED_ACCOUNT_DB = os.getenv("SHARED_ACCOUNT_DB", "data/shared_account.sqlite3")
        self.SHARED_ACCOUNT_ORDER_WRITES_ENABLED = (
            os.getenv("SHARED_ACCOUNT_ORDER_WRITES_ENABLED", "False").strip().lower() == "true"
        )
        self.SIMULATION_ORDER_REPLACEMENT_ENABLED = (
            os.getenv("SIMULATION_ORDER_REPLACEMENT_ENABLED", "False").strip().lower() == "true"
        )
        self.REAL_POLICY_ORDER_REPLACEMENT_ENABLED = (
            os.getenv("REAL_POLICY_ORDER_REPLACEMENT_ENABLED", "False").strip().lower() == "true"
        )
        # Final fees from the fixed rule in services/fees.py instead of the counter's report.
        # False: the account-wide /ws/events (every strategy's orders, no token) is refused in enforced shared mode;
        # strategies use /strategy-accounts/{id}/ws instead.
        self.WS_GLOBAL_EVENTS_ENABLED = os.getenv("WS_GLOBAL_EVENTS_ENABLED", "True").strip().lower() == "true"
        # QMT datadir/Finance directory: when set, /financial/* serves the financial statements QMT stored there
        # (read-only; docs/guides/financial_data.md). Empty => those routes answer 503.
        self.QMT_FINANCIAL_ROOT = os.getenv("QMT_FINANCIAL_ROOT", "").strip()
        # Unlike the checks below, a bad value falls back instead of raising: this only tunes a research cache and
        # must never keep the trading services (same code, same config) from starting.
        try:
            self.QMT_FINANCIAL_CACHE_MB = max(16, int(os.getenv("QMT_FINANCIAL_CACHE_MB", "512")))
        except ValueError:
            logging.warning("QMT_FINANCIAL_CACHE_MB is not an integer; using 512")
            self.QMT_FINANCIAL_CACHE_MB = 512
        # QMT userdata/log directory; set => orders are refused while QMT is logged out of the broker counter.
        self.QMT_CLIENT_LOG_DIR = os.getenv("QMT_CLIENT_LOG_DIR", "").strip()
        self.SHARED_ACCOUNT_FEE_RULE = os.getenv("SHARED_ACCOUNT_FEE_RULE", "True").strip().lower() == "true"
        # Stock cash dividends: "credit" books them on the ex-date, "receivable" waits for an operator to confirm
        # (docs/upgrade/corporate_actions_design.md). ETF dividends are always receivable.
        self.SHARED_ACCOUNT_CA_CASH = os.getenv("SHARED_ACCOUNT_CA_CASH", "receivable").strip().lower()
        if self.SHARED_ACCOUNT_CA_CASH not in ("credit", "receivable"):
            raise ValueError("SHARED_ACCOUNT_CA_CASH must be credit/receivable")
        # Strategies allowed to take over hand-bought holdings (POST /strategy-accounts/{id}/holdings, used by
        # Policy's page when the user adds a symbol). Comma separated; empty string = nobody.
        self.SHARED_ACCOUNT_ADOPTERS = frozenset(
            s.strip() for s in os.getenv("SHARED_ACCOUNT_ADOPTERS", "policy").split(",") if s.strip())
        self.SHARED_ACCOUNT_TOKENS = {}
        if self.SHARED_ACCOUNT_MODE != "off":
            raw_tokens = os.getenv("SHARED_ACCOUNT_TOKENS_JSON", "")
            try:
                self.SHARED_ACCOUNT_TOKENS = json.loads(raw_tokens)
            except (ValueError, TypeError) as exc:
                raise ValueError("strategy tokens must be explicit JSON mapping") from exc
            if (not isinstance(self.SHARED_ACCOUNT_TOKENS, dict)
                    or not self.SHARED_ACCOUNT_TOKENS
                    or not all(isinstance(k, str) and k
                               and isinstance(v, str) and v.isascii() and len(v) >= 24
                               for k, v in self.SHARED_ACCOUNT_TOKENS.items())):
                raise ValueError("each strategy requires its own nonempty 24+ char token")
            if len(set(self.SHARED_ACCOUNT_TOKENS.values())) != len(self.SHARED_ACCOUNT_TOKENS):
                raise ValueError("strategy credentials must be distinct")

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

            # 文件日志采用 JSON 格式，方便后续做结构化检索或审计。
            # 控制台日志仍然交给 uvicorn / 默认 handler 处理，避免影响终端可读性。
            file_handler = logging.FileHandler(Path(self.LOG_DIR) / "service.log", encoding="utf-8")
            file_handler.setFormatter(_JsonLogFormatter())
            root_logger = logging.getLogger()
            root_logger.addHandler(file_handler)

        # ============ 安全配置 ============
        # 最大并发请求数（防止过载）
        self.MAX_CONCURRENT_REQUESTS = int(os.getenv("MAX_CONCURRENT_REQUESTS", "100"))

        # ============ 健康检查配置 ============
        self.HEALTH_CHECK_INTERVAL = int(os.getenv("HEALTH_CHECK_INTERVAL", "30"))  # 秒

        # ============ 配置合法性校验 ============
        # 这里尽量在启动阶段就把明显的错误配置拦下来，
        # 避免服务跑起来后才在运行时暴露问题。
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


        account = str(self.ACCOUNT_ID)
        masked_account = (
            f"{account[:2]}***{account[-2:]}" if len(account) >= 5 else "***"
        )

        logging.info("QMT Bridge Configuration:")
        logging.info("  Account: %s", masked_account)
        logging.info("  Trading Enabled: %s", self.TRADING_ENABLED)
        logging.info("  Backend: %s  Role: %s", self.QMT_BACKEND, self.QMT_ROLE)
        logging.info("  Host: %s:%s", self.HOST, self.PORT)
        if self.XTQUANT_PATH:
            logging.info("  Xtquant Path: %s", self.XTQUANT_PATH)
        logging.info("  Connect Timeout: %ss", self.QMT_CONNECT_TIMEOUT)
        logging.info("  Operation Timeout: %ss", self.QMT_OPERATION_TIMEOUT)
        logging.info("  API Timeout: %ss", self.API_REQUEST_TIMEOUT)
        logging.info("  Max Retries: %s", self.MAX_RETRY_ATTEMPTS)


# 在模块导入时立即创建全局配置对象。
# 这样所有使用方都共享同一份、已校验过的配置。
settings = Settings()
