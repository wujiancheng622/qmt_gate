# 部署在 QMT 里的桥核心：构建基线

`QMT_CORE_BASE_071_settle15.py` 是当前部署核心（2026-10-26 起，上游 0.3.71，撤单/下单确认窗口 15 秒）的构建基线。
资金账号已替换成 `__QMT_ACCOUNT_ID__`，控制密钥不在基线里。构建时由 `scripts/build_qmt_core.py` 在本地注入账号和密钥。

构建出来的核心含账号和控制密钥，**不进 git**，只放在 `data/`（已忽略）。

```
PYTHONPATH=scripts python scripts/build_qmt_core.py --base core/QMT_CORE_BASE_071_settle15.py \
  --tools-dir data/upstream_0.3.71/tools --account-id <资金账号> --pipe-name qmt_gate_core \
  --controller-key-file data/qmt_core/controller-key.txt --output data/<新目录>/QMT_CORE.py
```

把输出目录里的 `QMT_CORE_COPY_UTF8.txt` 粘贴替换 QMT 策略 `QMT_RO_PIPE_DEMO`，然后完整重启 QMT。
2026-10-26 实测：用这份基线构建的结果与已部署核心逐字节一致（GBK 和 UTF-8 两份都一致）。

- 与 0.3.71 原核心的唯一区别：`BIGQMT_REDIS_CONFIG` 里的 `'order_settle_timeout_seconds': 15.0`。删掉这一项，构建出来就是原来 3 秒窗口的核心。
- 网关侧配套参数：`src/qmt_bridge/core_provider.py` 里的 `FINANCIAL_RPC_TIMEOUT_SECONDS = 20`。它必须大于核心的确认窗口。
- 部署后用核心的 `probe_capabilities` 接口读回 `order_settle_timeout_seconds`，用 `get_deployment_info` 读回 `python_version`，确认生效。
- 详细记录见 `docs/upgrade/qmt_python312_migration_20261025.md`。
