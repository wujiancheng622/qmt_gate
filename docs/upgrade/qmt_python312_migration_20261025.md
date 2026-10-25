# QMT 内置 Python 3.6 → 3.12：对新桥的影响与迁移步骤（2026-10-25，只做了静态/离线检查，未在 QMT 内实跑）

来源：迅投《QMT python 版本升级操作流程》PDF（14 页，本地副本 `data/py312_20261025/qmt_py312_upgrade.pdf`，文字 `.txt`）；QMT 客户端 2.1.33.0；`bin.x64/python312`（3.12.10）。

## 官方文档说了什么
- 3.12 是**可选库包**（`python312x64_2026-10-23.zip`，约 5 分钟下载），不是替换：`bin.x64` 里 3.6 的 `python36.dll/zip` 仍在，可在"系统设置→模型设置→Python库版本"选 `py36` 或 `py3.12`，**保存后必须完整重启 QMT 才生效**。
- 接口变化**只有一节**：`ContextInfo.get_market_data`、`get_financial_data`、`get_top10_share_holder` 在多股票多日期时，返回值由 `pandas.Panel` 改为二级列索引（股票/字段）的 `DataFrame`。`.items/.major_axis/.minor_axis/.major_xs/.minor_xs`、`isinstance(x, pd.Panel)` 失效。**没有提到任何接口参数变化**。

## 实际环境差异（比文档写的大）
3.12 环境：Python 3.12.10、**pandas 3.0.2、numpy 2.4.4**（3.6 环境是 pandas 0.22、numpy 1.x）、xtquant 250807、pyarrow 有、pytest/redis/zmq/msgpack/dbutils 无。

## 我们的核心/网关的检查结果
- 核心 `QMT_CORE`（13604 行）用 3.12.10 解析通过；没有 `imp/distutils/asyncio.coroutine/getargspec/collections.Mapping` 等 3.12 已移除用法。
- redis/zmq/msgpack/dbutils 都只在函数内/分支内 import（管道模式不走），3.12 缺这些模块不影响。
- 网关行情全走 `get_market_data_ex`（代码注释：大 QMT 上 `get_market_data()` 恒返回空表），网关没有财务/十大股东路由，所以**文档里 3 个变更接口不在我们的关键路径上**。
- 唯一需要留意：核心 `to_jsonable` 里 Panel 分支（`major_axis/minor_axis/items`）在 pandas 3 下不再触发；多股票 `get_market_data` 若被调用会走 DataFrame 分支，列变二级索引，JSON 形状与旧 Panel 不同（我们不调用，无影响）。
- pandas 3 / numpy 2 的行为变化（字符串默认 `str` dtype、copy-on-write、`np.float64` 的 `type(x) is float` 严格判断等）**没有实测**，需要在 QMT 内跑。

## 迁移步骤（建议）
1. 非交易时间（周末/盘后）：QMT 系统设置选 py3.12 → 保存 → 完整重启 QMT → 运行核心策略。**不要在这一步之前切换，也不要在开盘前一天晚上才做**。
2. 看策略日志无 `ModuleNotFoundError`；`/health`：8001/8002 `connected`、`bridge_version_match`；
3. 只读验证：`scripts/query_smoke.py`、`query_stress.py`、`query_integrity.py`（对照 3.6 下的基线）；账户/持仓/委托/成交查询；事件管道（ASSET/ORDER/TRADE）。
4. 写路径：下一个交易日盘中用模拟策略做买、卖、撤、部分成交、T+1 拒绝；Policy 全套；QMT 重启带在途单。
5. 全部通过后再作为默认；任何一步失败，切回 py36 并重启即可回退（今天已验证 py36 在 2.1.33.0 可用）。
