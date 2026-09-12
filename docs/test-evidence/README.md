# 本地验证证据

此目录的原始 JSON、JSONL、JUnit 和运行输出仅保留在本机，不提交 Git。
它们可能包含账户标识、持仓、资产或成交明细；这不影响本地保存和复查。
`../verification-log.md` 中指向这些文件的链接用于原验证机器上的取证，远程克隆不包含原始附件。

可复现的测试代码随各仓库提交：

- qmt_gate：`.venv\Scripts\python.exe -m pytest tests -q`
- policy：`.venv\Scripts\python.exe -m pytest tests -q -m "not spec_review"`
- policy 完整证据生成器：`scripts/run_migration_validation.py`，详见 policy 的 `tests/README.md`。

2026-09-12 提交前复验：qmt_gate 168项通过；policy 326项通过、5项旧规则差异未纳入功能通过数。

qmt_gate 的 `scripts/observe_close_interfaces.py` 与 `scripts/summarize_close_observation.py`
为2026-09-11现场观察留档脚本，时间、标的和文件名固定，不是常驻任务；其他日期使用前需调整。
这些脚本只查询接口及写本地证据，不提交或撤销委托。
