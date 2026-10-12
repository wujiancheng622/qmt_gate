# 多策略共享 QMT：施工与定向验证结果

日期：2026-10-12。审计模式：DIFF。

识别模块：execution, live。

强制规则：QSA-08, QSA-09, QSA-10, QSA-11, QSA-14, QSA-15, QSA-16, QSA-17, QSA-18, QSA-35, QSA-36, QSA-37, QSA-40, QSA-60, QSA-61, QSA-62, QSA-63, QSA-64, QSA-65, QSA-66, QSA-67, QSA-68, QSA-69, QSA-70, QSA-71, QSA-72。

扩展规则：QSA-EXT-11, QSA-EXT-12, QSA-EXT-13, QSA-EXT-16, QSA-EXT-17, QSA-EXT-22, QSA-EXT-24, QSA-EXT-25, QSA-EXT-26, QSA-EXT-37, QSA-EXT-38, QSA-EXT-41, QSA-EXT-47, QSA-EXT-48。

规则来源：核心层 QSA-01..72（视频衍生，冻结）+ 扩展层 QSA-EXT-01..52（独立复核）。

未出现模块：本次施工没有 AI 生成信号、组合优化、历史撮合、参数搜索或绩效比较；检查对象为 shared_account.py、shared_execution.py、SDK 和 Policy 适配器。研究/数据/信号/回测/验证/实验义务未由本次工程验证替代。

审计者独立性声明：本会话参与设计、实施和验证，已看到双方评审意见；本报告是施工自检，不是对最终代码的独立盲审。

## 发现、结果与边界

**A/B/C 三组实现完成并通过直接功能验证，已经加载到用户确认的模拟终端。工程总评为 CONDITIONAL PASS。** 先前 F1—F4 的代码缺口已在本次范围闭合；下一交易日 T+1、完整轮动、股票全口径费税和正式 R5 等未完成项继续保留，不能把它们标成通过。

本轮没有修改 Policy 的投资决策、迁移经济历史或重建账户。原有五项投资规则差异沿用既有记录，本轮未重跑该组；本次 Policy 验证是相关的 51 项，不是完整 Policy 测试均通过。

## 实现与数据流

| 组 | 实际变化 | 关键证明 |
|---|---|---|
| A：F1＋F3 | record_broker_fills 在单 SQLite 事务接纳本批成交、去重、检查历史累计量并保存回放材料；GET 只读持久事实，三个出口同源；终态发布等待已接纳成交完整 | tests/test_shared_committed_events.py；Policy tests/test_shared_committed_consumer.py |
| B：F2 | 单位、停牌、现货交易所和当前连续交易状态共同检查；True 不再绕过，False/None 有完整证据仍可用 | test_common_native_evidence_cannot_be_bypassed_by_the_legacy_flag 等参数化场景 |
| C：F4 | SDK 策略ID及两个意图ID入口在 HTTP 前拒绝点段 | tests/test_shared_readonly_sdk.py；409/202 恢复保持 |

生产者为 Policy/ETF 持久请求，执行由现有协调器派发；显式 refresh 接纳券商观察，fills/children 的 event_json 与事实一起提交，作用域 GET 提供当日已接纳回报，再进入 Policy 原队列/状态机。未结费用不阻止实际成交回放，股票卖出未核实回款仍冻结。

新建库直接含回放列；旧库只能通过显式升级入口增加两列。旧 fill/child 材料补齐允许原身份重放，不允许给 DONE 添加新成交或重复扣款。低层账本测试所用不带回放材料的事实不可导出，生产入口使用完整身份、量价额和佣金规范化。对外成交价、金额和佣金保持原生数值类型，内部本金仍为整数分、费用保留原精度。

没有新增候选选择、参数搜索或收益筛选，故没有新的选择漏斗/训练数据复用。反例用于工程修复，修复后通过不是独立样本外收益证据。ETF 信号和每日一次规则未改，正式 R5 未接入。

## 已运行检查：实际执行记录

| 范围 | 结果 | 本地证据 |
|---|---|---|
| 最终 D 盘共享账本/执行/原生字段/SDK及直接旧路径 | **240 passed，0 failed、0 error** | docs/test-evidence/2026-10-12-implementation-gate-final.xml |
| 最终 D 盘 Policy 共享适配/拒单/真实消费/原执行恢复 | **51 passed，0 failed、0 error** | docs/test-evidence/2026-10-12-implementation-policy-final.xml |
| 本次一并提交的 ETF 服务合同 | **18 passed，0 failed、0 error**；与240项分开报告 | docs/test-evidence/2026-10-12-implementation-etf-service.xml |
| 部署路径新增场景确认 | gate 58、Policy 5 passed，含于上述集合，不相加 | implementation-installed-gate.xml / implementation-installed-policy.xml |
| 基础静态检查 | 新核心及新增用例 Ruff F/E4/E7/E9 通过，quant_static_audit 无命中；git diff --check 通过 | 实际命令输出；量化静态检查仅机械筛查 |
| 旧库升级及已有成交补齐 | 5 个 fills、2 个 children 材料齐全；升级/补齐期间原经济行全部不变 | implementation-live-backfill.json；data/shared_implementation_20261012/runtime_backup/economic_before.json |
| 两策略恢复观察 | 14:12:55—14:15:50，18 轮、185.3 秒，0失败/0错误，观察程序报单次数0 | implementation-live-observation.json |
| Policy 重启经济不变性 | 15 个已有策略快照的8个经济字段无变化，成交行数123→123 | implementation-policy-invariance.json |
| 最终接口类型 | Policy 4条成交、ETF 1条，数值类型正常 | implementation-live-wire.json |
| 最终数字输出加载后的观察 | 14:28:32—14:29:23，6轮、61.69秒，0失败/0错误 | implementation-final-observation.json |

最初验证中的失败已保留：7项主要来自新字段合同下旧桩缺少字段及旧出口测试需要先同步；Windows临时库清理因测试连接未关闭；Policy新链测试首次缺服务器原生依赖、随后恢复调用方法/参数不正确。已分别补齐合法桩、按新合同验证拒收、关闭连接、仅替换外部QMT输送层并纠正测试调用，未关闭真实网络/数据库保护。最终正常与异常链路均实际进入真实 SDK/ASGI 路由、协调器、账本、适配器及原引擎临时状态库。

Policy 的 URI 测试保护只允许 mode=rw 且解析后路径位于既有临时沙箱内；其它 URI 或沙箱外数据库仍拒绝。没有为了共享库连接关闭真实账户保护。

## 模拟运行事实

切换前核验模拟终端路径、原生账户身份、柜台在途为0、Policy执行 pending=0且safe_to_restart=true。Policy于审计期间已自然卖出2200股，形成4条成交：共享本金86262元进入待结收入，accounting_cash=586262、available_cash=500000，股票全费税仍未核实。该真实成交先于本次修复部署，不能冒称它是新代码首次派发的证据。

ETF早盘买入510300.SH 100股、440元＋0.13元已结，现金499559.87、当日可卖0。本次恢复保留同一持久请求及completed_days，没有第二笔买单。两策略回报中的委托身份无交集，Policy的4条股票成交与ETF的一条成交各自归属正确。

升级时先暂停Policy并关闭网关看门狗控制，使用SQLite backup保存两库。升级增加列，既有经济记录逐行比较不变。恢复时合并的“补齐＋启动”命令被自动审批拒绝（blocked by policy），未执行；随后采用有模拟身份核验的 GET-only 柜台读取，仅补齐已存在完整身份的成交/委托材料，验证经济行未变后独立恢复服务，操作成功。

回放价格和时间来自实际原生回报，没有用量价反推或当前时间填补。委托/成交发生时间保留了当时的09:48 ETF链及Policy卖出链，回放发生于14时之后，不将回放时刻当成成交时刻。盘口与估值变化不用于现金对账。

运行期间服务正常、原ETF超时停机已恢复；最终数字输出兼容补丁也经网关受控加载，Policy重新启动。最新状态与最后一分钟检查记入 verification-log.md。跨日验证沿用既有2026-10-13跟进，不新建重复自动任务。

### 四时间与配置/引擎矩阵

| 时间维度 | 已取得证据 | 未取得范围 |
|---|---|---|
| 事件时间 | implementation-live-backfill.json 保留原生 order_time/traded_time | 不是用回放时刻替换成交时间 |
| 可用时间 | 本轮补齐前只读取柜台原始已发生回报，14时后补齐已接纳记录 | 每笔原始回报首次到达的完整时间日志未在本轮重建 |
| 信号完成 | 先前ETF首笔工程记录09:48:07，随后委托09:48:08、成交09:48:10 | Policy自然卖出信号的全部原始输入时间未新增审计 |
| 最早可交易 | 原时段/交易日历/新鲜度/发送屏障保留 | 未取得完整延迟分布或所有回报类型的时间链 |

| 配置/引擎 | 保留语义 | 验证证据 |
|---|---|---|
| Gate | 默认off；显式enforced，旧入口阻断，GET回放与refresh准入分开 | tests/test_shared_readonly_sdk.py |
| Policy | opt-in共享资金，原状态机/投资规则及持久去重 | tests/test_shared_committed_consumer.py |
| ETF服务 | 每日一次、100股、买入1000元上限，明日限定轮动，精确请求持久化 | shared_etf_service.py；implementation-live-observation.json |
| 中央费用/资源 | 原生本金按分，费用保留分笔精度、订单聚合；股票总费税未知冻结 | shared_account.py；586262记账/500000可用 |

## 未运行检查

本轮未执行下一交易日现场T+1与完整轮动、正式R5或真实资金联调、全市场行情压力、完整策略收益回测、全部Policy投资规则测试或公司行为/股票全费税验证。既有五条spec_review差异保留，不把51项定向通过改称全仓通过。

## 规则覆盖

| 规则 | 状态 | 检查证据 | 边界 |
|---|---|---|---|
| QSA-08 | NOT APPLICABLE | shared_execution.py；本报告实现与数据流 | 本次没有历史撮合模型 |
| QSA-09 | UNCERTAIN | shared-account-implementation-design-20261012.md 七条不变量 | 工程命题事前明确，不冒充完整研究假设契约 |
| QSA-10 | PASS | tests/test_shared_committed_events.py | 用实际反例/对照而非架构名称支持结论 |
| QSA-11 | PASS | test_rejected_economics_never_enter_the_ledger_or_any_scoped_export | 主动否定非法路径，同时有合法恢复对照 |
| QSA-14 | UNCERTAIN | implementation-live-backfill.json；四时间表 | 已区分原事件与回放；完整原始可用/信号时间未重建 |
| QSA-15 | PASS | shared_execution.py::_market_buy_ceiling | 原报价日期、新鲜度与发送时段保护保留 |
| QSA-16 | NOT APPLICABLE | shared_account.py、shared_execution.py、sdk.py | 差异没有财报/公告输入 |
| QSA-17 | PASS | scripts/shared_etf_service.py；test_shared_etf_service.py | 沿用未修改的完结日线输入证据 |
| QSA-18 | PASS | implementation-live-backfill.json；order_time/traded_time | 已有柜台成交时间晚于原提交，补齐不是新撮合 |
| QSA-35 | NOT APPLICABLE | 本报告实现与数据流 | 本次没有改变回测底座比较收益 |
| QSA-36 | PASS | 本报告A/B/C范围；Policy policy_strategy.py 增量仅本地拒单清理 | 投资规则没有被重写 |
| QSA-37 | PASS | test_common_native_evidence_cannot_be_bypassed_by_the_legacy_flag | 收紧准入，不以收益放宽撮合 |
| QSA-40 | UNCERTAIN | 本报告范围；R5未接入 | 未验证完整绩效与容量 |
| QSA-60 | UNCERTAIN | 本报告独立性声明 | 施工自检非盲审 |
| QSA-61 | UNCERTAIN | 本报告DIFF路由、范围和逐行覆盖 | 非全策略研究审计 |
| QSA-62 | PASS | 本报告三组实现、执行记录和保留边界 | 问题与修复/验证可定位 |
| QSA-63 | PASS | test_historical_fills_cannot_disappear_from_cumulative_admission | 具体输入与中心/出口后果可复验 |
| QSA-64 | PASS | implementation-live-backfill.json；模拟身份核验 | 没有授予真实资金或R5许可 |
| QSA-65 | UNCERTAIN | implementation-live-observation.json 185.3秒 | 非完整延迟分布验证 |
| QSA-66 | UNCERTAIN | ETF一笔BUY及Policy2200股四条成交 | 有真实回报，非全部撮合/冲击场景 |
| QSA-67 | PASS | test_common_native_evidence_cannot_be_bypassed_by_the_legacy_flag | 本次True/False共同合同与直接旧限制通过 |
| QSA-68 | PASS | implementation-gate-final.xml；concurrent/terminal/SDK用例 | 本次故障与身份路径闭环；非任意故障穷尽 |
| QSA-69 | PASS | implementation-policy-invariance.json；真实消费用例 | 异常不改变消费者，重放不重复改变历史 |
| QSA-70 | PASS | shared_etf_service.json；test_dot_segments_are_rejected_before_http | 精确请求恢复，首笔未重发 |
| QSA-71 | UNCERTAIN | scripts/shared_etf_service.py；既有Policy五项规则差异 | 工程限额保留，未补齐完整投资风险规则 |
| QSA-72 | PASS | shared-account-implementation-results-20261012.md 总评与未完成项 | 未用数量或模型身份降低准入标准 |
| QSA-EXT-11 | UNCERTAIN | shared_etf_service.json STOPPED_FAULT→RUNNING | 停机与恢复有事实，非全故障演练 |
| QSA-EXT-12 | UNCERTAIN | _market_buy_ceiling；R5未接入 | 未做正式研究源与运行源全字段对齐 |
| QSA-EXT-13 | UNCERTAIN | Policy SELL_SETTLEMENT_PENDING；86262元收入冻结 | 股票全费税/公司行为仍未齐 |
| QSA-EXT-16 | PASS | 本报告独立性声明 | 参与编写及接触既有意见如实披露 |
| QSA-EXT-17 | PASS | 本报告execution/live路由和覆盖表 | A/B/D/F/G/H研究边界未冒充通过，C/E/I/J按差异覆盖 |
| QSA-EXT-22 | PASS | shared_execution.py；原生限价与精确报单 | 本金按原生额入账，不用估算重写价格 |
| QSA-EXT-24 | PASS | 本报告未出现模块与DIFF范围 | 未豁免整个项目的研究义务 |
| QSA-EXT-25 | PASS | 本表无FAIL，有UNCERTAIN；本报告总评 | 机械聚合为CONDITIONAL PASS |
| QSA-EXT-26 | PASS | 本表文件、函数、用例与原始结果 | 证据可定位 |
| QSA-EXT-37 | UNCERTAIN | scripts/shared_etf_service.py每日一次；本次未改信号 | 不以次数上限替代换手归因/消融 |
| QSA-EXT-38 | PASS | 原F1—F4为RED；本报告A/B/C实现 | 修正执行事实和边界，不靠减少参数搜索结案 |
| QSA-EXT-41 | UNCERTAIN | ETF当日可卖0；2026-10-13跟进 | T+1首次现场验证尚未发生 |
| QSA-EXT-47 | PASS | shared_account.py；test_historical_fills_cannot_disappear_from_cumulative_admission | 本次单账户数量/现金/预留及异常准入通过，不是收益容量证明 |
| QSA-EXT-48 | NOT APPLICABLE | shared_account.py现货BUY/SELL、自有可卖量 | 没有借券或多空绩效声明 |

**总评：CONDITIONAL PASS（本次工程修复及当日模拟恢复）。** 未完成/受限规则：QSA-09/14/40/60/61/65/66/71，QSA-EXT-11/12/13/37/41；尤其下一交易日T+1及完整轮动、股票总费税不能以本次离线通过替代。实际检查见执行记录；未重跑无关全市场行情、全部投资策略测试、完整收益回测或真实资金/R5联调。
