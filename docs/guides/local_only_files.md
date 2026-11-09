# 只在本机、不在 GitHub 上的文件（换目录或换机器前必读）

**结论**：代码全在 GitHub 上，看板、账本读写逻辑、网关、测试都在。但网关**运行**还要用到下面这些本机文件。它们有的存着账本数据，有的含账号、令牌、密钥，所以按设计不进 git（`.gitignore` 忽略了 `data/`、`.env`、`runtime/`）。只在新目录里重新拉代码，网关跑不起来；要把下表里的东西一起拷过去。

| 路径 | 是什么 | 丢了会怎样 | 怎么恢复 |
|---|---|---|---|
| `data/shared_account.sqlite3`（模拟）<br>`data/real_rw/shared_account.sqlite3`（实盘） | **账本**：各策略的现金、持仓归属、委托、成交、流水。看板显示的数据全部来自这里 | 无法从 git 或柜台重建 | 只能从备份拷回，**务必定期备份** |
| `.env`、`runtime/service/backend.env`、`runtime/service/market.env` | 账号、策略令牌、交易开关、各种路径 | 8001/8002 起不来 | 从备份拷回；换目录后要改里面的绝对路径 |
| `data/real_rw/run_real_rw.ps1`、`data/real_rw/*-token.txt`、`data/real_rw/controller-key.txt`、`data/qmt_core/controller-key.txt` | 实盘 8003 的启动脚本、策略令牌、核心控制密钥 | 8003 起不来，也没法重新生成核心 | 从备份拷回 |
| `data/upstream_0.3.71/` | 钉死的上游 SDK：xtquant_big_convert 0.3.71，commit `07642cd67612c81f5e4501085a66bb362066a6ea` | core 后端起不来 | 从上游仓库按这个 commit 重新拉，或从备份拷回 |
| `data/demo_pipe_20261014/` | `backend.env` 里 `PYTHONPATH` 指向的客户端配置模块 | 8001 起不来 | 从备份拷回 |
| `data/hk_core_20261109/`、`data/qmt_core/` 等 | 装进 QMT 的核心成品，含账号和密钥 | 只影响重装 QMT 核心 | 可以用 `scripts/build_qmt_core.py` 重新生成（需要账号和控制密钥） |
| `runtime/alert/cash_drift_history.json` | 每日现金差额的历史 | 只是从新基准重新开始 | 不用管 |

**换目录或换机器时还要做的**

- **计划任务**：QmtGateSupervisor、QmtMarketSupervisor、QmtRealSupervisor 都写死了 `D:\src\qmt_gate` 路径。QmtGateSupervisor 可以用 `service/install_qmt_gate_service.ps1` 重新注册；另外两个仓库里没有安装脚本，要手动重建，或者改任务里的路径。
- **配置里的路径**：`runtime/service/backend.env` 和 `market.env` 里的 `QMT_CORE_SDK_PATH`、`PYTHONPATH` 都是绝对路径，要改成新目录。
- **Python 环境**：在新目录执行 `uv sync`。不要随手改 `pyproject.toml`，原因见 HANDOFF。
- **QMT 那一侧**：QMT 客户端里的核心策略（模拟 `QMT_RO_PIPE_DEMO`、实盘 `QMT_GATE_REAL_RW`）不受目录影响，不用动。

**备份建议（够用版）**

收盘后、两个账本都没有在途单时，把整个 `data/` 目录和 `.env`、`runtime/service/*.env` 拷到另一块盘或私有网盘。这些文件含账号和密钥，**不要传到 GitHub**。账本是 SQLite 文件，在网关停着或没有写入时直接复制就行。
