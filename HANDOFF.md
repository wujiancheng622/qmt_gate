# 交接说明（qmt_gate）

> **2026-11-03 8002 财务报表接口上线并加固（只读，读 QMT 本地财务文件）。** `/api/v1/financial/tables|status|query`，支持全部 8 张表、全部字段、多版本和 `as_of` 时点视图；用法、核对数字和已知局限见 `docs/guides/financial_data.md`，评审与施工记录见 `docs/analysis/financial_dat_review_20261103.md`。验证：2007–2026 全量对官方 Tushare，三大报表首版公告日一致 99.6–99.7%，无法解释的“早于公开”约 370 条/约 100 万版本；布局指纹、半截文件、文件被占用、超时并发都有守卫和测试；每日更新不丢旧版本（近期股本/股东户数会就地修订）。对账工具 `scripts/financial_tushare_recon.py`，字段表生成 `tools/financial_schema/`。**别改 `pyproject.toml`**（uv 会在启动时重装、exe 被另两个网关占用就起不来）。8001/8003 尚未重启到这份代码，财务接口在那里未配置（503）。

> **2026-10-22 15:05 收盘：第1步在0.3.71复测通过，第2步缺口补齐，第3步A段推进到"等数据集"。** ①开盘前模拟柜台又丢了10-21的2笔成交（无长时断线；588000 BUY、510300 SELL），账本自锁→方案A作废（`data/void_20261022/`）。**每天开盘前先核柜台与账本**。②测试持仓7只卖到0并核费；`reassign_security`（新，只许空仓无在途同资产类别、审计）把6只池内ETF改归`etf_r5`，etf_r5现有31只、100万、零单。③4482按用户决定用新函数`expire_past_day_order`结案（前日单+零成交+柜台持仓等于账本+书面证据，释放1380；`data/expire_4482_20261022/`），之后002236立即恢复交易。④Policy：写入冲突修复（日志与引擎共用可重入锁，`94aa446`）；停止标的每日维护（跨日处理/除权/收盘价，不产生决策，不计超时，`c30abd3`，午休合入），14只当天都记下了收盘价（含停止的600660）；601398的10-21除息（0.1511，系数8.43/8.58）停服务后手工按策略规则补调。Policy删除588000、000975（删前整库备份）。⑤盘中实测通过：两次Policy盘中重启无重复记账；8001在Policy在线时强杀26秒恢复无重复；第2步缺口`scripts/step2_gaps.py`（跨策略/重复/T+1/撤单抢跑）；etf_r5事件流隔离与视图稳定；8002冒烟26/26、压测10/10。8002浸泡10次失败全有解释（8次是10-21 17:12-18我跑R5测试把内存挤到95%，2次是零点换日重连）→8002可日常更新数据。⑥第3步A段：R5新驱动`GATE_STRATEGY_EOD_V1`（ETF分支`feat/r5-gate-strategy-reader-20261021`，未推送）；K4.5参照回放PASS（只跑K4.5，已发布Dataset，末日09-10）；隔离配置`data/step3_20261021/live_k45/`（verified=true仅为只读观察，不是账户验收）。Dataset更新要求Tushare**全历史**（近30天会被判MANUAL_REBASE），全历史正在抓（慢，约5–16分钟/只），完成后构建→`r5 signal observe`→与网关逐项对比。⑦未决：603259止损后T+1残股每分钟告警（太吵，建议每天一次，待用户定）；Policy邮件同一秒连发时偶发失败；600660（Policy记500/柜台200/账本未归属）保留排查；Policy尾盘撤单截止今天没有挂单可测。收盘对账：11只持仓逐只相等、0在途、费用全部最终确认。

> **2026-10-21 夜 完整Dataset工作流在隔离目录跑通。** 证据：东方财富+腾讯的2020-02-25原始日K（159915/159928/159995）支持QMT，Tushare偏低；8项QMT↔Tushare待审（10-12实现交叉校验时记录的未闭合案件，发布版构建于校验加入之前，对照组原始数据同样8项）由AI出具`PRIMARY_CORRECT`决定后`PASS stage=DONE`，交叉校验CLEAN。新Dataset `0245b81a…`与已发布`ed07c467…`对比：calendar/corporate_actions/instruments/market_states/trade_rules逐值相同，raw_bars/factor_bars只有`source_ref`列不同，内容一致（ID不同属预期）。记录与证据在`docs/upgrade/dataset_trial_20261021/`。ETF主目录20项未跟踪研究文档已按用户指示删除（先备份到WSL`/home/wjc/backups/etf_untracked_20261021/`，含`.claude`里worktree的4个研究目录）。"可日常使用"的两个条件：①Dataset重建已满足；②8002 14小时浸泡待明早检查。
> **2026-10-21 晚 8002 对照已发布R5 Dataset + OpenDate合并。** 用R5自己的采集函数通过8002按原快照`r5_data_20260924_final_v2`参数重抓：36只ETF、76,836根日线（不复权/复权因子价/成交量/成交额）与原快照逐位相同，已发布Dataset本体（31只、64,920行）与日历（SH/SZ各5250天）逐行一致；QMT重启后第一次拉取曾有约4%成交额被取整（<1元），复跑后消失（规则：重启后首拉复跑再入库）。完整`r5_dataset_workflow update`在隔离目录跑到人工审核关口（BASELINE、CHECK通过，8项QMT↔Tushare交叉校验待审，原始数据对照组同样8项，与8002无关），Dataset ID一致性待用户对这8项给出审核决定。ETF仓库：OpenDate修复已快进合并并推送（`68e353b`），`etf_data_fetcher/config.example.yaml`和README改为8002（本地`config.yaml`已改，未跟踪）；`scripts/push_wsl_repo.ps1`修复UNC路径。ETF主目录里的20项未跟踪研究文档**未删除**（不是测试文件）。8002 14小时浸泡已启动（`data/soak_20261021/soak.csv`），明早检查后才宣布"可日常使用"。
> **2026-10-21 15:10 收盘收尾。** 0.3.71 新核心盘中实盘验证全部通过（事件流隔离、19分钟压力、三策略并行卖出费用对账、QMT重启带在途单备注保留）；修复并发提交的现金观察重试（3→6次带退避，12/12同时提交通过）；8002静态完整性与基线一致。写开关已显式关（TRADING_ENABLED/SHARED_ACCOUNT_ORDER_WRITES_ENABLED=False），`WS_GLOBAL_EVENTS_ENABLED=False`，8001只读（write_ready=False，原因TRADING_ENABLED=False），Policy服务已停；未完结仅policy的4482。第3步准备见`docs/step3/r5_account_reading_gap.md`（R5读账户只能在专用账户里工作，需改读策略子账户；待用户决定身份/资金/ETF登记/是否恢复R5执行/OpenDate分支合并）。明早需先开写开关再启动Policy。
> **2026-10-21 14:15 已升级到上游 xtquant_big_convert 0.3.71（盘中）。** 核心`qmt-gate-core-pipe-v1`用仓库`scripts/build_qmt_core.py`在0.3.71上重建（同流程在0.3.65上重建与已部署核心逐字节一致），用户粘贴替换策略`QMT_RO_PIPE_DEMO`并重启QMT；网关`core_provider.SDK_VERSION/SOURCE_COMMIT`改为0.3.71/`07642cd6…`，`runtime/service/{backend,market}.env`的`QMT_CORE_SDK_PATH`指向`data/upstream_0.3.71/src`，8001/8002均已重启，`bridge_version_match=True`、8001`write_ready=True`（事件管道一次连上，无wintypes崩溃）。**QMT重启带在途单通过**（`scripts/step2_restart_inflight.py`：重启前后柜台订单2621/2622备注原样保留、账本仍ACTIVE、撤单干净预留0）。8002复测：自检26/26，压测预热后10/10（716,096行与基线一致），冷启动瞬时失败已如实记录，集成性检查盘中有5只复权差0.02的最后一根实时K线噪声，**收盘后用静态数据复核**。详细流程、回退办法、风险见`docs/upgrade/upstream_0.3.65_to_0.3.71_review.md`；旧0.3.65核心文本保留在`data/qmt_core/`。完整测试940+项通过。第2步全部完成（状态53仍只靠离线测试）。
> **2026-10-21 午 模拟柜台回退事件 + 账本对齐 + 卖出验证通过。** ①昨晚20:15起QMT与柜台断线，一直到今天11:26:20才恢复（在线闸全程正确拒单；核心`query_account_status`整段都是0，说明它不能反映断线，日志才是真信号；柜台`broker_account_status`只作辅助）。②恢复后网关对账发现券商持仓与账本不符，账本锁定（所有策略读账户409"broker/strategy owned shares differ"）。查证：QMT 11:26 重新登录从柜台拉的持仓与网关读到的一致；柜台现金比昨天14:52账本观察值高约4.8万；**模拟柜台丢了昨天的部分成交**（深圳股票/ETF全部、上海的下午成交，包括etf_probe昨天14:44卖的100股510300），Policy的持仓不受影响。判断与用户记忆中"模拟版QMT第二天丢前一天成交"一致，不是账本计算错误（柜台历史成交接口未绑定，无法逐笔核对）。③按用户批准的方案A：新增审计函数`SharedAccountLedger.void_lost_orders(intent_ids, evidence, broker_positions)`（冲销已结算订单的现金/持仓/可卖，写`transfers`审计行`void-lost:<intent>`，事后必须与券商持仓逐只相等才解锁，否则全部回滚），测试`test_void_lost_orders_…`；执行脚本`data/step2_20261020/void_lost_orders_run_20261021.py`（先dry-run核对数量，备份`shared_account_before_void_lost_20261021.sqlite3`），共冲销13只证券21笔订单，四个账户全部解锁、Policy账户一分未动（现金488648.81、预留1380、4482仍ACTIVE）。④开盘后卖出验证通过：sim_grid卖601288 100股成交729.00，最终费5.37=佣金5.00+过户费0.01+印花税0.36（规则一致）；sim_rot卖510050 100股成交286.50，费5.00；现金/持仓/可卖/预留均对上。⑤Policy 13:30重启（新SDK，按策略事件流，全量流已关），启动同步正常；各标的仍在rollover_guard手动启动状态（未启动任何标的）。⑥上游0.3.71升级评审见`docs/upgrade/upstream_0.3.65_to_0.3.71_review.md`（含8002影响和升级前基线），用户定收盘后升级。第2步仍未做：QMT重启带在途单（升级后明天盘中验证）、状态53离线覆盖。
> **2026-10-20 15:10 收盘收尾。** 写开关已显式关（TRADING_ENABLED=False、SHARED_ACCOUNT_ORDER_WRITES_ENABLED=False），`WS_GLOBAL_EVENTS_ENABLED=False`（全量`/ws/events`现在握手403；按策略流对policy令牌可连，坏令牌403）；8001已重启（write_ready=False，原因TRADING_ENABLED=False），Policy服务已停（service_off）。未完结仅policy的4482（002236 ACTIVE，预留1380）。当日补充：①第二轮压力（20分钟，173笔）部署快照重读后读账户409"retry query"0次（此前5%），审计干净；②盘中真实卖出（etf_probe卖100股510300）：成交421.20、最终费5.00=规则，现金/持仓/可卖/预留全对上；③Policy端到端测试`link_down`：在线闸拒单经真实路由→SDK→Policy引擎是干净失败（无单到柜台、无UNKNOWN、不锁股票），链路恢复后同股票正常下单。④明早：开写开关并启动Policy，跑`scripts/step2_sell.py`（sim_grid/sim_rot今天买的股票和ETF，含股票卖出的印花税/过户费核对）；午休QMT重启带在途单（需用户配合）。
> **2026-10-20 14:30 第2步长跑 + 事件流隔离已完成。** ①双策略随机压力（`scripts/step2_stress.py`，sim_grid/sim_rot 与真实Policy同时跑55分钟，476笔委托、约4600次请求）：无5xx/超时/UNKNOWN/越权泄漏，账本审计干净（成交=已成交量，无遗留未完结），两策略预留回0，Policy预留1380不变。唯一发现：读账户偶发409"local account changed during broker position observation; retry query"（5%）→`account_snapshot`内部重读最多3次（未对账成交仍拒绝），旧测试`test_review_snapshot_racing_a_fill…`改为期望自愈。大量撤单409"没有已验证的在途身份"是撤单时订单已成交/已在撤，属设计内。②事件流：Policy的全量`/ws/events`只当"提示"，真实数据走按策略令牌的REST；全量WS无鉴权、会广播所有策略订单，现新增`/strategy-accounts/{id}/ws`（令牌放请求头`x-strategy-token`，按账本里本策略的order_remark过滤，ASSET_UPDATE不转发），SDK`QMTClientConfig(strategy_id, strategy_token)`，Policy在共享模式自动用自己的流；配置`WS_GLOBAL_EVENTS_ENABLED=False`可在enforced模式拒绝全量流（Policy重启用新SDK之后再关）。实测`scripts/step2_events.py`：sim_grid 5条、sim_rot 5条、空闲etf_probe 0条，无他人订单，错误令牌被拒。③部分成交后撤单（状态53）：一次实测出现1700/2400部分成交，但剩余在<1秒内成交、撤单返回干净409，未能造出53；仍靠离线测试覆盖。④待明早：`scripts/step2_sell.py`（次日真实卖出，核对卖出佣金/过户费/印花税、现金、持仓）；QMT重启带在途单（建议午休做，需用户重启QMT）。
> **2026-10-20 午 柜台在线闸已实现并上线（8001）。** 下单前读QMT消息日志`XtClient_Message_<日期>.log`（登录成功=在线；登录失败/连接已断开/重连失败/存在未登录的账号=不在线）+核心`query_account_status`（只能关闸），任一不在线就拒单；拒单是**durable 409 NOT_SUBMITTED**（不是503）——Policy只把这种当干净失败，收到503会把该股票锁进UNKNOWN恢复流程；"写入未就绪"也改走此路径。真实日志回放：10-19 13:13:45关、13:29:05开；10-20 08:15–08:33关。说明`docs/guides/broker_link_gate.md`，测试`tests/test_broker_link.py`，`/health.broker_account_status`。QMT升级后要复查日志文字。
> **2026-10-20 手续费规则补充**：用户补充"场内基金（LOF/ETF/REITs）都是万0.5"，并给了8笔补充成交（510300/森马/中国通号/东方财富）；规则的基金费率由"假设"变为"确认"，识别范围扩大到上海50/51/52/56/58与深圳15/16/18。27笔真实成交26笔复现（25精确+2差0.01，1笔为旧费率万1）。

> **2026-10-20 手续费改用固定规则并自动最终确认（解决"费用永远未确认"）。** 依据用户提供的国金实盘截图（佣金设万0.85不免五）逐笔对账19笔，规则见`docs/guides/fee_rule.md`、`services/fees.py`、`scripts/check_fee_rule.py`（17精确+2差0.01）。网关：开关`SHARED_ACCOUNT_FEE_RULE`（backend.env已开）；订单终态后按规则算总费并经账本`settle`通道最终确认，预留上限按规则最坏值+10%（避免5.01元>5.00预留被误冻结）。历史22笔"未确认"已一次性补确认（备份`data/policy_step1_20261020/shared_account_before_fee_sweep.sqlite3`），现仅剩受保护的4482。现场验证：sim_grid买601288=501分、sim_rot买510050=500分，均自动final=规则值。影响：此前QMT暂记费用偏低，policy补扣91.01元、etf_probe 24.35元、sim_grid 13.11、sim_rot 4.91；之后策略间划拨不再被"未确认费用"阻塞。

> **2026-10-20 第2步（两个模拟策略并行共用一个QMT，真实Policy同时在跑）现场通过。** 脚本`scripts/step2_multi_strategy.py`（阶段：working/fill/sell_t1/inflight/inflight_after/partial2；需gateway令牌，证据在本地`data/step2_20261020/step2-*.json`）。策略：sim_grid(STOCK,5万,601288；另登记002215/002614/300205/300101/000048/300226作部分成交候选)、sim_rot(ETF,5万,510050)。结果：①并发报单两笔都202、各自预留(708/292)互不串，policy/etf_probe预留全程不变；②同证券重复→409"another unsettled intent owns this security"；跨所有权证券（含真实policy碰sim证券）→409"instrument is unowned or belongs to another strategy"；跨策略读404、跨策略撤409、坏令牌403；并发撤单后预留回0；③并发成交：sim_grid价格0对手方最优（同Policy方式）、sim_rot限价，各成交100股，持仓可卖0(T+1)，其他策略账户不变；④当日卖出被拒("broker position/sellable evidence is not ready for sell")且账户不变；⑤8001重启时有在途单：两单重启后仍ACTIVE、预留不变，撤单干净（不重发）；⑥真实部分成交：300205 800股先成交600(状态55部成)、账户持仓600、剩余预留按比例，之后剩余200也成交，最终持仓=成交800；⑦账本核对：fills合计=intents.filled（0不一致），未完结仅4482，Policy队列0无报错。同日修复：重复(日期,order_remark)原返回500，现返回明确409（"order_remark already used today"）。**未覆盖**：部分成交后撤掉剩余(状态53)未碰到（撤单与成交赛跑，剩余先成交了）、次日真实SELL（明日T+1验证）、手续费最终确认（仍UNCONFIRMED）、网关"柜台在线闸"（未实现）。

> **2026-10-20 上午QMT事件线程崩溃根因 + 第2步准备完成。** ①09:15 QMT自动重启时核心（QMT内Python3.6）的`bigqmt-quote-push-pipe-accept`线程崩溃：`AttributeError: module 'ctypes.wintypes' has no attribute 'HANDLE'`。根因：SDK `transports/pipe_transport.py::_kernel32()`在函数内懒加载`from ctypes import wintypes`，核心启动时管道服务线程与事件推送线程几乎同时首次调用，后到线程拿到未导入完的模块。事件管道没建→网关按设计拒绝开写（读不受影响）；之后在同一QMT会话重启策略被核心拒绝（`Core update requires a clean QMT session; no hot replacement`），只能完整重启QMT。近7天日志28次事件线程启动仅此1次崩溃。**未改核心**（待用户决定：A不改，出现就完整重启QMT；B在pipe_transport.py文件头提前`from ctypes import wintypes`并重新生成核心、收盘后重新部署）。网关已改：此情形下`write_block_reason`会写明"core event pipe not connected (known QMT-side startup race: fully restart QMT)"。②第2步准备：`.env`新增令牌sim_grid、sim_rot（用户授权，备份`data/policy_step1_20261020/env.backup`，不进git）；账本新增`add_strategy`（从未分配柜台资金分配，写入transfers审计，有测试），创建sim_grid(STOCK 5万,601288.SH)与sim_rot(ETF 5万,510050.SH)，备份`shared_account_before_add_strategies.sqlite3`；两策略证券与真实Policy/etf_probe不重叠，所以真实Policy无需暂停。8001已重启加载新令牌，四个策略账户视图均正常。③WSL网络根因：Clash TUN网卡MTU 9000被WSL镜像网络中Hyper-V交换机丢大包（TLS握手），已在Clash Verge设MTU=1400永久解决（WSL里git/curl恢复）。

> **2026-10-20 第1步判定通过；两笔UNKNOWN已结案；WSL推送改走Windows通道。** ①账本新增`SharedAccountLedger.resolve_unsent(intent_id, evidence)`（仅UNKNOWN、无子单无成交无临时单号才允许，必须附20字以上书面证据；释放预留、买单加回全局额度、写入local_rejection让策略当作被拒；有测试）。用它结案昨天13:24柜台断线期间的600875买800（19430.79元）与603259买100（15904.75元），证据：QMT日志Proxy client not logged 13:13–13:29、核心"order not found"、无子单无成交、柜台持仓=账本归属（3500/500）；操作前备份`data/policy_step1_20261020/shared_account_before_resolve_unsent.sqlite3`。结案后Policy认账、同步循环停止，可用资金512461.82。剩余未完结仅4482（002236，预留1380，受保护未动）。②WSL到外网（含GitHub、百度）从curl看全部卡住（连接阶段不通），但bash /dev/tcp直连真实IP可通，疑与Clash TUN+WSL镜像网络（假IP 198.18.x）有关，未查明；WSL内SSH与HTTPS都不稳，**推送WSL仓库统一用`scripts/push_wsl_repo.ps1`（Windows git走HTTPS）**。WSL里GitHub远端已全部改成https地址，并配置credential.helper借用Windows的Git Credential Manager。

> **2026-10-20 第1步（真实Policy单独接入新核心）主线通过。** 前置：09:15 QMT自动重启时核心的事件推送线程崩溃（`ctypes.wintypes 无 HANDLE`），8001写开关打不开；在同一QMT会话里重启策略被核心拒绝（"Core update requires a clean QMT session; no hot replacement"），**需完整重启QMT**后事件管道恢复、write_ready=True。账本已用`register_security`登记601398.SH给policy（备份`data/policy_step1_20261020/`，其余16条不变）。09:34 Policy**自己决策**open_probe BUY601398 500股→网关→柜台1008成交500→账本DONE预留0→Policy持仓500/成本8.64/冻结预算15680与账本一致，手续费91分UNCONFIRMED；重启Policy后持仓/成本/成交笔数不变（无重复记账）。Policy用正常代码（14:50截止未改）。
> - **未测到（无法在不改Policy规则下触发）**：Policy自己的撤单（仅在在途单超5分钟或14:50触发，而Policy用价格0的对手方最优单秒成交）、SELL与T+1（明日）、尾盘撤单、重启时有在途单。两笔昨天的UNKNOWN（600875买800、603259买100，柜台断线期间未送达）仍未结案，待用户批准结案方案。

> **2026-10-20 8002研发行情服务验收结论：可用于生产研究回测。** ①全市场数据检测：沪深A股5226只、10,525,492行十年日线，仅13只被标出且无任何数据不一致（OHLC/NaN/排序/非交易日/复权前后均通过）：2只无数据（皇冠新材001381、通则康威301718，终端OpenDate=19700101占位，新股未成交）、4只长期停牌（深深房A、盈方微、皇台酒业、沙钢股份）、7只最后一根早于日历（停牌/退市/合并）。②12小时浸泡：538个采样分钟、8064次请求仅1次失败（00:00:23交易日翻日时心跳断开约5秒后自动重连，该分钟1次503，属预期），同一进程全程，内存43–112MB无增长、句柄314–317平稳、线程40，p50从140ms降到约94ms，p95约115ms，最大单次3.7秒。③QMT重启后8002约9秒自动重连（10-19 19:46实测）。④36只R5 ETF完整性与back_ratio仅在分红日跳变均通过。限制见`docs/guides/research_query.md`（分钟线仅近一年、板块成分非时点、无财务数据（2026-11-03 起已有，见`docs/guides/financial_data.md`）、ETF上市日OpenDate=0需Tushare补）。以后改动行情相关代码须先跑`query_smoke.py`/`query_stress.py`/`query_integrity.py`。

> **2026-10-19 夜 文档已按"两个服务"更新**：README顶部、AGENTS.md、docs/guides/{architecture,deployment,sdk_guide,research_query}.md、`docs/guides/market.env.example`。研发/回测连8002，实盘连8001。验证：QMT重启后8002约9秒自动重连、自检26/26；沪深300/中证500/36只ETF（含back_ratio只在分红日跳变）数据质量通过；全市场检测（`data/integrity_20261019/full_market.txt`）与12小时浸泡（`data/soak_20261019/soak.csv`，`scripts/query_soak.py`）过夜运行，待次日汇总后给出正式生产可用结论。

> **2026-10-19 夜 8002研发行情服务加固（达到可用）。** ①发现终端未下载过的标的日线只回今天1根且不报错（000001/000002/600519等）→8002在每天第一次读某(股票,周期)时先`prepare_history`（5m等用1m、周/月用日线准备；用户随后也已在QMT手动下载沪深日线2014–2026）；仅market角色启用，8001行为不变。②非法代码/未来日期/不支持周期/超额count一律422，不再卡60秒；`API_REQUEST_TIMEOUT=1200`、`QMT_OPERATION_TIMEOUT=900`写在market.env供长窗口准备。③实测：自检26/26、压测10/10（300只×10年日线71.6万行首次160秒、12线程240次混合查询无失败、600519分钟线跨1.8年）；`scripts/query_integrity.py`对沪深300十年日线完整性仅2只被标出（均为被合并），中证500的9只被标出均为已退市/合并；进程67MB/311句柄稳定。④已知限制：分钟线只有终端权限内的近期数据且静默截断；板块成分是终端当前名单（含已退市），非时点名单；QMT重启后的重连未在8002实测（与8001同一套重连代码，10-16已验）。

> **2026-10-19 晚 研发行情服务拆出：8002（只读通用行情）与8001（实盘账户交易）分开。** 同一仓库同一份代码，`QMT_ROLE=market`只注册行情路由，强制TRADING_ENABLED=False、SHARED_ACCOUNT_MODE=off，无账户/委托/下单接口；配置`runtime/service/market.env`（不进git），`run_market.ps1`，计划任务`QmtMarketSupervisor`（小守护，杀进程后约45秒自动拉起已验证）。8001保持全功能（Policy要用分钟线）。8002通过`scripts/query_smoke.py`26/26；与8001同时连同一核心无冲突。使用说明见`docs/guides/research_query.md`：**研发/回测连8002，只有实盘代码连8001**。

> **2026-10-19 傍晚 基础只读查询（研发用）专项：现网8001 26/26项查询通过。** 脚本`scripts/query_smoke.py`（只读、不下单、不要令牌，`python scripts/query_smoke.py [host:port]`）覆盖tick/合约/交易日历/日线(none/front/back_ratio、3年、10年、16年)/分钟线(1m、5m、跨7周)/批量/分红(全量)/板块/板块成分/显式download。
> - **新增修复**：①板块列表原来500（大QMT无法枚举，网关又强制拒绝兜底）→核心后端现在返回实测有成员的31个常用板块名（沪深300/中证500/中证1000/创业板/科创板/ETF/转债/沪股通…），其它名字仍可直接查成分；②分钟线跨多页且本地未下载过的窗口原来500"overlapping bars disagree"（占位K线），现在有密钥的核心后端会自动准备一次该窗口并重试一次（新股票首次查约2–6秒），日线不受影响；仍可显式`download=true`。
> - 已知用法：分钟线任意标的首次查询可能慢几秒（在准备数据）；`fill_data=false`做回测取历史；默认复权`front`，跨页分钟数据准备好后各页一致。WSL（mirrored网络）可直接访问`127.0.0.1:8001`。

> **2026-10-19 收盘小结（第1步：真实Policy单独接新核心）——未通过，明天继续。** 写开关已关(显式False)、8001重启为只读(write_ready=false)、Policy服务已停(disabled)。
> - 已证实：Policy在新核心上连接/同步/重启/跨日保护手动Start/不重发UNKNOWN都正常；13:24柜台断线导致两笔UNKNOWN（见下条）；14:55 Policy自己决定open_probe并下单（601398 BUY500），到网关这段通，但被拒"instrument is unowned or belongs to another strategy"（证券须先`register_security`登记归属，601398是我临时新增的，未登记）。
> - **修了Policy的一个真缺陷（9a87c79已推）**：有UNKNOWN submit时EVENT分支每个事件都重同步、同步又回放事件→正反馈，队列涨到3.4万、行情基本停摆；现在两处共用5秒间隔`_resync_due()`，重启后队列为0。
> - 另修qmt_gate两处并发观察409（01f1ee5、d64ddfc已推）。
> - 未验证：Policy自己下单→成交→成本/持仓更新全链路、自撤、卖出、尾盘撤单、重启时在途恢复、两笔UNKNOWN（600875 买800预留19430.79、603259 买100预留15904.75，均未到柜台，按规矩未结案）。002236的ACTIVE就是4482（预留1380，受保护，未动）。
> - **明天计划（用户已同意）**：开盘后打开写开关、恢复Policy；用账本正式函数`register_security`给policy登记一只新测试股票(如601398)并留记录，让Policy自己开仓走完全链路；之后才进第2步（两个独立模拟策略并行，计划见data/intraday_20261019/step2-plan.md，需新增两个策略令牌并暂停真实Policy）。
> - 今天另有：QMT柜台13:13–13:29断线(柜台端"服务器信息初始化中")、本机Clash TUN+链式静态IP对Claude连接偶发超时（与QMT无关）。

> **2026-10-19 下午 第1步（真实Policy接新核心）首次恢复遇到QMT柜台断线，已查明原因。** 13:21恢复Policy（service_on，写开关开），7只被rollover_guard停的股票按文档手动Start；13:24 Policy发的600875买800、603259买100（价格0=对手方最优）都没到柜台，核心回报"报单后在系统里找不到订单"，网关记UNKNOWN（预留19430.79/15904.75，挡住这两只后续单，未重发未释放）。
> - **根因（QMT自己的日志`D:\国金QMT交易端模拟\userdata\log\XtClient_20261019.log`）：QMT客户端与券商柜台的连接断了。** 13:13:47–13:28:34每5秒一条`[LOGIN] Proxy client not logged`（约15分钟），13:23:27网络超时120秒，13:29:04才"账号登录成功"；早上08:15–08:39也断过。断线时QMT本地收下passorder但没送柜台；断线期间行情、持仓读取仍返回本地缓存，网关看不出来。13:30后我手发的市价单（含800股）全部正常成交，证明市价类(price_type 44)订单本身在新核心上可用。
> - 所以这不是Policy/网关/核心代码缺陷；UNKNOWN是正确的保守处理。**待决：** 网关尚无"柜台已登录"的可靠信号（核心query_account_status只看ACCOUNT行m_Enable，断线时是否变化未验证），断线期间仍会放行下单；可选改进是给write_ready加柜台在线闸。
> - 排查脚本在`data/intraday_20261019/`（market_probe.py、market_pair.py、watch*.py，本地）。13:41已再次恢复Policy观察。

> **2026-10-19 午前 多策略共用一个QMT现场通过（模拟policy+模拟etf_probe同时报单）。** 脚本`data/intraday_20261019/multi_test.py`，证据`multi-*-manifest.json`（本地，data被git忽略）。
> - **inflight**：两策略并发各挂BUY100（600875、510300）均ACTIVE，各自预留互不串；跨策略读对方订单404、用对方令牌撤单409、坏令牌403；并发撤单后双方DONE、成交0、预留0。
> - **fill**：两策略并发按ask+0.03买100，均DONE成交100，持仓和现金只动自己账户；手续费UNCONFIRMED（policy暂记47分、etf_probe 13分）。
> - **发现并修复两处真实并发问题**（01f1ee5及后续）：两策略几乎同时报单时，一方在协调器"观察券商现金/持仓"途中账本被另一方改动，被409 NOT_SUBMITTED拒绝（"retry query"）。现在这两步各自最多重观察3次（报单前尚未预留、未下发，重试安全）。离线测试修复前失败、修复后通过，全量通过。
> - 另一个测试脚本教训：账本对(日期, order_remark)唯一，备注必须带唯一tid；demo `shared_etf_service.py`用固定备注，依赖"每天每方向只试一次"。重复备注目前会返回500而不是409（未改，只是边缘情况）。
> - 未验证：部分成交、断线、Policy实际消费、手续费最终确认。测试后写开关已写显式False并重启，write_ready=false。

> **2026-10-19 盘中模拟账号现场测试（常驻8001、新核心可写、修复ceb2edc后）。** 证据在`data/intraday_20261019/`（working/fill-manifest.json、precheck.json）。
> - **working通过**：600875 BUY100@20.98（现价22.09），ACTIVE预留21.18元→撤单→DONE、成交0、预留0、券商状态54。
> - **fill通过**：BUY100@22.11，订单988先挂着（报单前后卖一上移，脚本60秒后停手未重发），随后价格回落自己成交；状态DONE、成交100、预留0、券商状态56。**手续费仍UNCONFIRMED（账上暂记46分，不猜最终费用）。**
> - 现场发现并修复一个真实bug：网关把核心get_instrument的`code`参数改名`stock_code`被核心拒收，协调器每笔报单前都要查合约，所以会拒绝所有报单。离线假管道原先不校验参数名，已补。
> - **Policy实际消费这笔成交未现场验证**（Policy暂停，未恢复）。
> - 测试后已把`backend.env`写开关改回**显式`False`**（留空无效：run.ps1对空值会删环境变量，`.env`里的True就生效）。现health：core、connected、write_ready=false。
> - 测试单共2笔：976（撤单零成交）、988（成交100）。4482、费用、hold保护未动。

> **2026-10-16 21:25 常驻8001已切到新核心（用户执行taskkill，QmtGateSupervisor按新配置拉起）。** 配置在`runtime/service/backend.env`（不进git，run.ps1 start加载；删除该文件再重启8001即回legacy）：QMT_BACKEND=core、.65 SDK/pipe qmt_gate_core/控制密钥文件/客户端配置模块、SHARED_ACCOUNT_MODE=enforced，**TRADING_ENABLED与SHARED_ACCOUNT_ORDER_WRITES_ENABLED均False**。health：backend=core、connected、0.3.65/0aca一致、write_ready False（TRADING_ENABLED=False; core writes not armed）。8001只读核对：资产/8持仓（600875 3300可卖3200、002236 3700）/委托3037=54、3060=56/100、4526=54/成交1、Tick、全量分红14条均正常；Policy原样日线请求下600875仍64根0值（待盘中显式准备），002236正常；中央4482仍ACTIVE/filled0/预留138000分。0金融动作。提交：qmt_gate 31b8297、166e5cc（全量分红放行）、85f790b（run.ps1）；Policy 195ac25，均已推送。下一步：交易时段用户发话后在模拟账号上测（用户已授权直接测，保护见memory）。

> **2026-10-16 晚 用户同意继续编码（要求：个人项目，够用即可，不加哈希/版本审批类辅助）。本轮完成P3可写核心、P4 Policy加载前提、P2数据准备与Tick，均离线通过；可写路径未做现场（需盘中且用户授权）。均未commit。**
> - **可写核心后端**：`QMT_BACKEND=core`，比core_readonly多要`QMT_CORE_KEY_FILE`，且强制`SHARED_ACCOUNT_MODE=enforced`（旧直连报撤入口因此全拒，只能经协调器）。`QMTService.for_core_writable`：provider带key、启动/重连核身份后等事件管道就绪再`arm_writes`（TRADING_ENABLED=False则不开写）；`write_ready`跟随provider实时armed/latched，下单前再刷新一次。回调仍只发CORE_EXEC_HINT，经济事实仍靠协调器refresh查原单接纳。未加额外对账步骤：协调器本就不重发已记录请求、不释放未决预留（4482不受影响）。
> - **协调器前提补齐**：盘中报任何单都要`get_trading_calendar`和`get_tick_data`，新核心原先两者都缺。现映射`get_full_tick→get_ticks`（只显式代码、不扩读全市场）和`get_trading_calendar`。普通HTTP现场只读：510300/600875/002236 Tick 200，盘后openInt15/stockStatus5（协调器要求13/3，盘后会正确拒单；盘中取值未验）；当日日历返回20261016。
> - **显式数据准备**：调用方显式`download=True`（含`/data/download`）时，keyed核心按1d≤3660天/1m≤7天分窗调签名`prepare_history`，每窗一次不重试，然后照常读；只读后端仍501；普通读取不会暗中下载。5m等其他周期核心不支持，明确501。
> - **发现P4真实阻塞**：按Policy原样请求（批量/front/1d count65/不传subscribe）读600875，65根里前64根close=0、仅今天有值——终端没有600875历史日线，fill_data=True用0填了。Policy会因prev_close/MA60≤0跳过该股（不会误交易，但做不了）。002236正常。**修法**：Policy预热从只预热1m改为1m+1d（1d count65），走上面的显式准备。需在core后端下首次启动时执行才会真正补齐，尚未现场执行（会写终端缓存）。
> - **Policy跨日补接**：connect()原来只回放当天；现在共享模式连接后再自动回放最近5个交易日的中央事件（引擎去重已验，重复连接不重复记账；单日失败只告警）。只在Policy下次启动时生效。
> - 测试：qmt_gate全量897、Policy全量501离线通过；新增`tests/test_core_service_writable.py`、`tests/test_core_writable_sdk_wire.py`（真实.65 SDK+假pipe，核实线上只有1次签名submit、1次签名cancel，Tick走get_ticks）、provider准备分窗/拒绝例、Policy `tests/test_gateway_prefetch.py`及补接2例。证据C15。

> **2026-10-16 16:40后接手续做P1：普通常驻服务可选新provider（只读）已开发、离线全过、现场样本通过；8001未切换。** 先只读核实：qmt_gate 2a41e48、Policy eb203d6与交接一致；8001仍.53/connectedFalse；QMT PID19128；Policy controlFalse/task Disabled；ETF本地9cef0f7落后远端5提交未动。改动：`config.py`新增`QMT_BACKEND`（legacy默认/core_readonly），core模式要求显式`QMT_CORE_SDK_PATH`、`QMT_CORE_PIPE_NAME`、`BIGQMT_CLIENT_CONFIG_MODULE`（否则.65导入时会自动加载仓库根旧.53 Redis配置），在导入SDK前插路径、强制Redis/formula/cache关；`qmt_handler.py`先读配置再导入SDK，`_build_service()`核0.3.65及目录，不符即失败不回落，构造keyless read_only provider；health加`backend`；`NotImplementedError`→HTTP501（原被当500），SDK不重试501。新`tests/test_backend_selection.py`8例＋501路由回归1例；qmt全量878、Policy定向100通过。现场：普通uvicorn 18031只读GET全部正确、Tick/download为明确501、CTRL_BREAK优雅停止；0金融0准备。证据C14。
> **切换8001需要用户决定：** 只读后端会让8001的旧报单入口永久拒绝（本来.53也是write_readyFalse），Policy预热download会得501并只记warning。切换方法是改8001启动环境的上述4个变量后重启该HTTP进程（不重启QMT）。可写共享网关（P3）、Policy连续消费（P4）、显式数据准备/Tick（P2）仍未做；原4482/1380、9费用pending、hold/timer暂停均未动。本轮修改尚未commit/push。

> **2026-10-16跨项目交接已整理，待提交通用代码已选择性推送：** 完整交接见[Policy qmt_gate与新桥开发和验收交接](docs/test-evidence/cross-project-handoff-20261016.md)。qmt_gate新2a41e48（day事件/API/SDK与非法bar参数422）、Policy新eb203d6（day显式补接/分钟freshness及测试fixture清理）已推各自origin同历史分支，ls-remote核HEAD一致；当前源无本轮泛用代码漏提交。qmt413目标、Policy100目标通过；保留BarQueryError先被RuntimeError捕获导致500的修前失败和旧Policy模块fixture污染19失败，修后同组合通过，不用旧350覆盖新缺口。三个私有部署脚本、私有证据/HANDOFF/logs及他人monitor/AGENTS改动明确留本地，不整体gitadd。
> **真实运行与后续：** 16:05普通8001health仍client0.3.53/connectedFalse/write_readyFalse，PolicycontrolFalse/taskDisabled、t-1 PAUSED；没有切常驻服务/启业务/重启QMT或发金融。开发约80%、工程验收约65—70%仅工程粗估；38项为16有限现场/5继承+副本/9部分/3能力缺项/5未完，不能按行数算整体成熟度。P0先核状态、P1普通新provider只读接线，之后正常可写/Policy连续消费、双策略在途/自然部成/真在途故障、费用/T+1/4482/旧归属仍待；详细条件在交接。
> **ETF远端漂移需先审：** 本地9cef0f7，远端6cf3f63新5提交；仅fetch元数据，没有合并/覆盖本地AGENTS或运行远端代码。远端虽新增准备/交叉校验，downloadTrue/无日期全因子/OpenDate覆盖时序缺口静态仍在；新account reader要求专用ETF账户，不能直接视为共享中央账户已接入。旧D:/src/xtquant_big_convert仍干净.53 checkout，实际.65固定0aca与适配补丁/构建器在qmt_gate，不看错目录升级。审阅、运行、提交、远端漂移证据在data/cross_project_handoff_20261016。

> **2026-10-16 15:51用户明确纠正公共基础服务定位，并要求常用10/15年历史，已完成通用查询改造0047695：** qmt_gate供Policy/ETF/研究/回测及未来开发共享，查询不能按用途写死当天/10根/半年或SHSZ。上轮2b73f34的research查询分叉已替换：通用bar_queries只参数/当前core资源能力，无保留期假设；read_only只金融权限，旧research_readonly仅兼容权限alias、没有不同查询范围。9现有周期/5复权、caller日期/count/fill/subscribe原义；Optional subscribe从SDK→HTTP→service→原SDK贯通，None省略。原生代码范围只约束金融提交，公共数据代码为opaque非空标识，实际可用性仍由原生行情决定。
> **长逻辑区间不被单页cap拒：** count=-1明确起止后，在QMT外按部署core的20码/正count5000/-1单页4码和7/3660日能力分日期/证券页；可配置预算收紧，不能配置越过实际cap。逻辑10/15年可一次请求，自动分页、边界重叠一天、同值才去重；冲突明确失败，含单页重复也检查。不暗中加count/早起点/改fill/订阅/复权，不自动准备。计划请求数128、累计行数100000为独立可配置资源预算，累计跨证券和overlap；-1回复不谎称最多5000。准备/全范围因子等实际后端缺能力仍明确拒，不借通用设计冒称已实现；正常常驻HTTP/业务未迁移，QMT核心未改/不用复制。
> **真实10/15年结果：** 600036.SH/20111016..20261015初缓存仅378条，保留为partial未判通过；根按2原生日线窗各仅一次签名prepare(不在读路径自动做)，再经原SDK→原HTTP路由ASGI→同新service→真实pipe，五复权各3630条、2页，20111017..20261015，无重复、OHLC有限有序、量额/停牌字段跨模式同。沪市calendar3642缺12日：6有交易所托管配股停牌公告、5有发行人编号复牌公告（法定披露报纸托管），20120530只有AGM事实仍缺直接停牌证据，保留1日未证。不把十五年查询可用等同数据全齐。原生等差front853根负OHLC保留，不套策略全价>0或补价；其他4模式全正，不宣称公司行为全局算法全证。
> **重复/子窗真证：** 另10年20161016..20261015 none/back_ratio各2428、与calendar逐日齐且全字段是15年结果子序列；另把页跨度收紧3650，让真实20211013交易日重叠，2417+1214=3631原生行，边界全字段相同去重为3630，整份front_ratio与默认3660页法逐字段一致。350目标测试过，后续单页dup补例97定向再过，独审234＋5mergedelta（重叠不相加）。13通用源码/测试/README/guide选择性推自有origin0047695；api/sdk原dayhistory未提交hunk、shared_execution、monitor/其他untracked与私有证据不动。入口data/public_query_20261016/summary.json、long-history-validation及清单C12。
> **收尾保护仍保持：** root15:51原生3委托1成交/cash9190219.81/冻结0，原4482 ACTIVE/1380，Policy controlFalse、t-1 PAUSED；9费pending/ETFhold/R5/正常业务不恢复，不新增报撤或重启QMT/金融sender。

> **2026-10-16 15:28用户新增通用研究需求，覆盖此前“不测分钟历史”的范围：** qmt_gate还供日常研究，需五种日线复权、偶尔半年内分钟，以及R5实际价格口径。新外部显式research_readonly=True无key禁arm，1d单窗<=3660日、1m/5m在近六日历月且单窗跨度<=7日，count-1或1..5000、最多4明确SH/SZ；强制subscribeFalse/fillFalse/noheal/formula/合成/隐式扩窗，downloadTrue拒。原默认当前1m/count1..10保护不放宽。QMT核心未改、不需复制；只是显式研究service，默认常驻HTTP未自动迁移。源码2文件＋新测试＋SDKguide共4文件已选择性推自有origin2b73f34；240目标测试通过、独审131通过（重叠不相加）。
> **真实研究读完成：** 昨1m已有3根；510300三月前20260716和半年前边界20260416原缓存空，根各持久单日manifest后各只一次prepare_history(period1m)，均返回True；随后每个日完整241根、半年前back_ratio也241，labels/epoch/OHLC/量额原样核验，7月有1零成交原生行保留。5m同半年前样本原生空，未通过，不为它变更QMT准备口径或合成。600036现金窗五模式、ETF51030020260115..21五模式有效；2025 ETFnone/back_ratio各243条。实际固定SDK→新service→原HTTP路由ASGI→原qmt_gate SDK读半年分钟/五模式日线/R5全年back_ratio通过，所有值与保存原wire一致；ASGI是隔离路由接线，不冒充普通常驻HTTP已切换，selfRPC/EXEC句柄/订阅0。
> **R5口径与边界：** ETF源代码研究因子/标签实际back_ratio（等比后复权），成交估值none，现金/份额另入accounting；CURRENT_VINTAGE不是历史PIT。新native510300 Jan分红窗none/back_ratio共40OHLC与既有R5源快照精确同值、接受baseline factor另20值同；现金0.123/record20260116/ex0119来自既有verified RESEARCH_ACCEPTED企业行为，SSE官方HTML另证日期。native dr1.026565匹配native乘子跳变，但不等股票现金市价简式4.859/4.736=1.02597128；不推定NAV锚点、不改供应商价，不宣称独立全算法证明。R5完整fetch的downloadTrue、无日期全分红、OpenDate0及默认常驻研究接入尚未完成，不恢复R5/Policy/ETF。
> **收尾不变：** 0新报撤，native3委托1成交/cash9190219.81/冻结0；原4482中央ACTIVE/1380、9费用pending、ETFhold/正常业务及timer暂停不动。私人数据/账户/证据和其他脏文件不提交。清单C11；完整data/research_data_20261016/summary.json及research-read-validation、live-research-gateway、各oncepreparation manifests、R5review。

> **2026-10-16 15:08用户要求重点分钟复查，当前日取数通过本次样本，保留量额及业务前提边界：** root在15:04后仅无key只读同core，510300/600875各查开盘09:30..35、午休末11:28..30、13:03窗口11:29/30→13:01/02/03、尾盘14:58/59/15:00；36返回行（含重叠）time与stime同沪时、OHLC有效。另按实际Policy六字段/front/count1/start=end空/subscribeTrue读取，两码原生最后15:00；这项为盘后已有内置订阅样本，盘中更新仍引用14:57/58独立证据。fillFalse下两码14:59原生价正/量额0，不合成成交；60087514:58价22.02/volume284/amount624941，按100因子隐含22.00496未落OHLC，原因未定，不把舍入/集合竞价假说当已证，不宣称所有单位关系通过。ETF今日收盘日K与15:00价同；600875今日日线缓存空，不为此补download，完整Policy输出仍缺该前提及默认常驻迁移。官方Bar页未明确单位/结束标签；原生日志14:35:45已返14:36证明forming可提前结束标签，不能认已完成。
> **外部Policy修复：** 原freshness缺/坏time仍True、未来4分钟True已复现；只改外部xt_client时间为AsiaShanghai/缺坏拒/仅交易时段下一整分形成中标签可作价格代理，非已完成K。21新例＋既有共78通过，独立43重跑及午休/开盘边界审阅通过；未启动Policy/engine/真实库写，源码尚未提交/加载，不需用户复制QMT。保存原wire经SDK/service/API/Policy链离线逐值核验另列，不能冒充新现场。证据data/minute_focus_20261016及清单C10。现场仍3委托1成交/cash9190219.81/冻结0，0新报撤/0显式历史准备；原4482/1380和9费pending、ETFhold/R5、正常业务/timer暂停不变。

> **分钟专项通用修复已推7f2c526：** 真实wire链检查复现仅time/volume整型列经SDK迭代产生np.int64被日期守卫误拒；最小改numbers.Real兼容且拒bool/非有限，新增8例、provider67/service31共98过、根独立67过。六组原wire经实际SDK/service/API/HTTP SDK/Policy mapper逐值一致；SDK按stime还原time的优先级未改。两公共文件提交自有origin，Policy修复仍本地，私有证据及其他脏文件不提交；未热换QMT或恢复业务。完整入口data/minute_focus_20261016/summary.json。

> **2026-10-16 14:58临收盘按用户要求补唯一仍有盘中价值的查询样本，已过：** 同一显式只读QMTService、无key/无金融/无数据准备，在14:57:39及14:58:03分别读510300与600875各3根已完成1m，last原生time从14:56推进14:57；两根重叠已完成bar逐字段完全相同，日期/时间不晚于指定边界、正OHLC关系及新鲜度都核实。证明此样本当前分钟能更新，非只读固定旧缓存；不扩展为所有时段或分钟历史范围。前后仍3委托/1成交/冻结0，无新报撤；ownRPC/exec订阅关闭0，内置gmd生命周期边界按前记录，不称全部行情订阅取消。证据data/final_intraday_read_20261016/rolling-minute-read.json。收盘最终日K/尾盘15:00bar还需收盘后核；正常业务/timer仍暂停，原4482/1380及9费用待证不动。

> **2026-10-16 14:52收盘前只读核对已做：** 用户问还有可测遗漏；按既有14:50后不启新金融实验，0新报撤/0数据准备，仅读取既有缓存（subscribeFalse）。仍3037=54/0、3060=56/100、4526=54/0、当日3委托1成交、cash9190219.81/冻结0、6008753300/可卖3200/冻结股0；原4482 ACTIVE/1380保留。ETF今日20261016日K缓存有值，但当前未收盘不能提前验收最终收盘K；分钟缓存最新14:49/50/51。还可于15:00后只读核最终快照/已完成K线，最终费用若有可信资料再确认；无新资料不猜账。双策略准入/自然部成/真实在途故障/原生错误/默认可写常驻接入/T+1/旧归属及数据原生缺能力仍按清单前提，不能临近收盘强造样本。t-1仍PAUSED、Policy/ETF/R5业务仍暂停。证据data/closing_precheck_20261016/preclose-summary.json及rawpreclose.json。

> **2026-10-16 14:46继续补测完成：复杂复权真实样本、当前分钟与单日因子新服务能力已过本次样本，0新报撤；用户消息页面另补重要边界证据。** 根以公司官网2023-037原PDF核CATL实际除权日20230426（不是最初记忆5/5）、每10派25.20/转8；单证券300750.SZ 20230420—28，baseline空保留，根唯一manifest后只一次原生down_history_data补7交易日日线，未全市场/分钟下载。none/front/back/front_ratio/back_ratio实得全部7原生日期/OHLC/正量额；factor单日[2.52,0,.8,0,0,0,1.811822]匹配公告，raw385.90→参考(385.90−2.52)/1.8=212.9888889/native212.99，前后等差/等比局部跳变全过、8负例过，不泛称所有配股/股改/全局锚点算法已证。
> **新只读服务查询与代码：** core_provider/QMTService补当前日1m（count1..10、最多10代码、禁止跨日/填充/SDK heal/download/formula/合成、不加count/不倒推旧起点）及显式精确单日因子date。root实际service读取510300/600875各14:33/34/35三根有效OHLCVA/原生time，查询当时最后bar年龄84s、均不晚于指定完成边界；非分钟历史范围验收。单日CATL因子经实际SDK/service还原一致；5个旧日/超count/填充/缺因子日/范围请求在SDK层拒且0RPC。service对1m主动强制fillFalse，初次探针错以为它应拒fillTrue的脚本断言失败保留，改测provider直接拒padding而非改数据。独立评审、实际SDK/单日server分支检查通过，联合260目标测试通过，选择性4通用文件已推自有origin c0bab0f；正常全局HTTP/Policy/ETF/R5未切换，QMT核心未改，不需用户复制。
> **权限提示与清理范围必须如实：** 用户消息页14:35:45提示最大起始20251016/type3001；3001在本机同时用于日K(period86400000)和分钟(period60000)，不能仅类型认分钟限制。恰同秒首次两证券nativegmdSubscribe，外层今日count3/返回3不约束终端内层INTMAX/今日217条流，且510300回补昨缓存；SDK没有显式分钟prepare/heal，但不能宣称QMT内置subscribe无历史回补。告警日期与可见今日/昨日请求不一致，亦有先前CATL2023日线异步数据准备，具体触发子请求和权限范围尚未证，未点含私有签名产品URL、未改安全/权限。ownedRPC/exec订阅已关0不代表终端ContextInfo内置gmd订阅已取消（由同QMT策略管理）；已修publicdocstring准确表述。用户页10:00/10:07终端交易服务断开后自动恢复属真实空闲样本，但在当日3037/3060已终态之后，不当有在途故障通过；“撤单”UI消息仅请求证据，4526成功仍由独立54证。
> **经济和剩余：** 仍当日3委托/1成交，cash9190219.81/冻结0、6008753300/可卖3200、原4482 ACTIVE/1380与9最终费用待证保留。t-1继续PAUSED、正常业务不恢复，无本轮测试进程残留；原生错误回调/双策略同时在途/自然部成竞争/真实桥柜台在途故障、费用/旧归属、OpenDate/全板块/历史交易缺能力仍未过。证据data/afternoon_completion_20261016/afternoon-summary.json和原始queries/validator/manifest/source/GUI脱敏消息相关日志。

> **2026-10-16 14:18重启后用户明确继续，已直接只读续测并修复两项源码，t-1仍PAUSED：** 新QMT PID19128/13:56:23，当前qmt_gate_core/.65/固定0aca/actual nativeFalse正常。旧boot授权仅用control_probe实测拒、新boot探针通过/native_calls0；未报撤。原4526仍54/0、3037=54/0、3060=56/100，今天3委托1成交、冻结0/cash9190219.81、6008753300/可卖3200；实际Policy130/3300/cost77712及原4482 ACTIVE/1380、9费pending、正常Policy/ETFhold/R5暂停均不变。
> **R06正式服务类只读接线已推进：** 新QMTService.for_core_readonly(factory,account)独立实例，初始化/重连/行情共用keyless CoreProvider；默认全局HTTP/旧.53路径未替换，金融永关（即使write_ready误设True亦拒）；全部exec/order_error/cancel_error及backfill只CORE_EXEC_HINT，不作经济入账。独立复核发现并修了error误发业务拒绝、停机后迟到候选重连复活两问题；lifecycle锁/stop检查保留ownercleanup。实际独立进程无key服务start后读资产/8持仓/3委托/1成交/3根ETF已完成日线通过；仅停止此服务自有provider，临时probe进程heartbeat5s检测并同factory新建第二provider重连，原3/1一致；stop后两provider句柄/订阅0、心跳/重连线程全停。首次smoke把CompatObject误当model_dump、首次22s观察短于默认心跳的脚本失败均保留，已纠正，不当生产故障；正常持久心跳配置未改。
> **E08撤单未派发恢复源码修复：** 新CancelNotDispatched typed只在provider金融sender前本地检查失败产生，带account/day/contract；原Coordinator仅全child匹配且仍pending时经ledger CAS恢复ACTIVE，不放现金/份额/费用、不自动重撤；普通Assertion/Timeout/错身份/混合结果或终态不回退。20ledger/coordinator及8provider前置拒绝新例通过，真实未知旧4482绝不追认或重置。此项现场金融恢复未造新单验证，仍列离线源码通过。联合231目标测试全部过，独立评审通过；选择性只提交8通用源码/测试，已推自有origin43d2b96；shared_execution原指定日history未提交hunk及api/sdk等其他改动保留未动，私有证据未提交。
> **尚未完成边界：** 默认常驻/可写网关及正常Policy连续运行尚未迁移（当前仅显式只读且日线等窄接口，Policy当前分钟等未接）；双策略真实同时在途、自然部成/撤成竞争、原生错误回调、真正桥柜台在途故障、最终费及历史归属仍待证。定时触发原因未明，本轮为用户交互直接执行，不宣称自动执行或擅恢复timer。证据data/reboot_resume_20261016/resume-summary.json、boot-authorization-check、live-readonly-service、economic-invariance-and-tests及combined-target-tests.xml；只读/维护测试进程均退出。

> **2026-10-16 用户明确暂停工作、准备重启电脑：** 已实际将t-1置PAUSED；不自动恢复测试、Policy/ETF/R5或新报撤。暂停时检查18022—18027无监听、本轮shared_open/morning_sell_retry/shared_sell测试Python进程无残留。今日已确认3037/4526零成撤销54、3060全成56；昨日4482仍未证终态、1380预留保留，9费pending不动。等用户重启完成并明确继续后，先只读核新boot/账户/桥身份及原单状态，不能假设会话/旧sender可复用。

> **2026-10-16 11:19用户要求立即补做上午任务，本轮主动补测完成，非定时触发：** 新唯一SELL core16-working-sell2-e572a2179e464455/intent157265176646407e928fa6533ceb9bcb，11:07:01柜台4526、600875卖100限23.80已ACTIVE50/0。初查外部helper错误沿BUY原生字段，已按实际raw校正为m_nOpType24/m_nOffsetFlag49/m_nDirection48（SDK规范方向49）；9个原生记录身份负例通过。取消专用维护入口不含新报单能力，首次因旧event prefix误指qmt_ro_demo而callback未就绪，在真正RPC前拒，manifest cancel0/nativeREQ0，中央已CANCEL_PENDING未放份额；不重置状态，完整原单再查后修正prefix为qmt_gate_core，仅第一次nativecancel于11:09:26.646发出，原生日志REQ计1、.768已撤/撤量100，原生54/0及SDK撤销回调，原Coordinator最终DONE、份额3200恢复/总3300、冻结0。原4482仍ACTIVE/1380；只有今日3037/3060/4526三委托与3060一成交，无新增买入/实际卖出。CANCEL_PENDING但未派发的正常恢复合同仍需改进，不把本次人工可证第一次nativecancel补救当通用恢复API已修。
> **原消费者与并行结果：** 原认证只读事件HTTP18027/原SDK/原engine在正常监督器disabled及原Global mutex下补接4526SELL54，重复/重建仍Policy130/6008753300/cost77712，日期/side正确，正常业务未启；18026/18027及仅取消维护自有句柄/线程均关闭。11现场只读调用：可撤终态过滤、policy委托2/成交1筛选、5227唯一沪深A股成员及8持仓覆盖均过；未来一周SH/SZ日历只返今天，记录覆盖不足，不称未来日历通过；OpenDate异常保留。并行新增11保存wire/临时账本错误/乱序/真实Policy时间只读例证、2个ACTIVE4526可撤过滤正例均过，非现场柜台错误/自然部成。
> **最小常驻接入模块有进展但尚未迁移：** 新显式可选core_provider及38测试，经独立评审修正未start读绕验、无效/死线程eventready、原生身份/旧日事件门，合计93目标测试通过。实际无key/未arm连接当前core读资产及3根真实日线成功、event pipe接通，stop后ownedRPC/subscribers皆0；回调明确hint_only/boot_authenticatedFalse，中央仍需权威查询/receipt。只此两通用代码文件按既有授权选择性提交并推自有origin9b50103，私有Demo/账户/日志/其他人改动未提交。正常QMTService选择/初始化重连/全局xtdata尚未接线，provider当前仅日线等窄接口，不把正常Policy持续运行称通过，不升SDK或热替QMT。最终费用9项/ETFhold/R5/业务暂停保持。清单C6和data/morning_makeup_20261016/morning-makeup-summary.json为入口。t-1仍ACTIVE但10:40触发无证，调度根因尚未定位；本轮不能冒充自动补跑，后续不能只凭配置保存声称已执行。

> **2026-10-16 11:00用户询问早上两轮是否执行，已核对不能称定时通过：** t-1约10:30才启用，因此09:40没有追溯执行；10:40在当前线程没有找到heartbeat执行turn/待处理队列，HANDOFF/测试产物均无10:40后新增测试证据，不能认定已执行或已通过。配置仍ACTIVE、带Asia/Shanghai的规则被工具保存，仅本地dateutil算出下一次不等于App实际派发；未证调度根因，不武断归为交易功能失败。之前早上3037/3060和并行离线通过是用户对话主动执行，不能冒充这两次定时结果。当前无新报撤。证据data/shared_parallel_20261016/morning-scheduled-run-audit.json。下一步需要核对调度触发而非继续声称排期可靠，避免盲改时区造成额外误发。

> **2026-10-16 10:31覆盖完整性再次核对并强化定时任务：** 用户要求尽量覆盖全部未测项。现有38个稳定ID逐项核对，全部映射到14组剩余执行队列，无漏ID；这是安排覆盖，不是38项全通过。清单新增“逐项覆盖核对与每轮批量推进”，逐项保留已过/继承和待补边界，列空错/超时、字段单位日期、跨账号策略日复用、乱序重复倒退、并发预算/份额、回调查询先后、boot/日变更与资源清理、消费者重建等失败子场景。t-1已实际update/ACTIVE，原北京时间09:40/10:40/13:40/14:40不变，新增要求每轮扫描全部未完项、可行开发/离线/只读并行批量推进，不是每轮仅做一项；缺前提转做其他项，不反复空查或造额外单。金融仍root串行及原限量，正常业务/ETFhold/R5/原4482预留保护不变；自然场景、可信费用、历史归属等不能保证定时产生。证据data/shared_parallel_20261016/coverage-map.json，38/38有去向；定时配置已核实保存。

> **2026-10-16 10:30用户要求整理全部剩余项并定时、允许并行，已实际启用同线程t-1：** 名称“共享QMT交易时段补测”、ACTIVE，显式Asia/Shanghai工作日09:40/10:40/13:40/14:40，实际配置及本地递推核验下一轮今天10:40。不是另开sender或恢复旧盘后跟进；原到期t-1已完整更新为本次授权与最新事实。38行主清单的“剩余项目与交易时段执行队列”重整为14组，区分现场可测、外部适配开发、离线并行、自然场景/可信资料前提；已通过3037/3060不重复造单。真实交易日历再核、14:50停止新实验、午休/盘后/休市不报撤；仅模拟、root串行、每必要场景100股、每日新增BUY100/本金3000，今日3060已用满BUY100，不再新买；SELL只已有可卖100股零成挂撤，意外成交停止新增。原4482/1380、9费pending、ETFhold/正常Policy/R5暂停不变，不伪版本或擅重启QMT。
> **本轮并行与卖侧结果：** 隔离分支真实账本只读一致副本16GET/峰值12并发、18既有＋2新临时库测试通过；恢复42既有＋6新真实保存wire/副本回放通过，跨日空查/ID复用/错日/状态与成交量倒退都不释放旧预留；常驻接入109既有目标测试通过但R06尚未迁移，确认需要统一trader/xtdata/events provider（CoreRpcClient缺transport_name/pipe_config会让SDK默认Redis，不能仅替client）。这些均非双策略真实同时在途或自然部成/真实故障现场验收。卖侧data/shared_sell_20261016唯一core16-working-sell-f8b1e2c6f5914085拟SELL100600875限23.80，preflight通过，但10:22POST在外部预派发断言409，真实intent查0/原生派发0，未通过，尚需定位具体断言；其18025 parent26660/child21156已确认自有并关闭，不重置原attempt计数/不把此当未知柜台单。下一轮先离线定位再按明确无派发证据处理。证据data/shared_parallel_20261016/schedule-summary.json和3分支报告，主清单C5；本轮未新增实际柜台单，早上真实仍仅3037/3060。

> **2026-10-16 09:54正常盘中报撤、成交及实际Policy消费已通过本次样本：** 用户授权将昨日4482登记为模拟盘盘后异常、保留原1380预留并继续盘中受限测试。新002236请求core16-working-878c73c87d914e94被原账本同证券在途保护明确本地拒，柜台发送0，非UNKNOWN重试。改用已有Policyowner的600875，唯一core16-working-47f70e8b339545f0/intent790a0af61a574c65a90735fa5749b3ff，柜台3037 BUY100限20.00，ACTIVE同键无重复，原单撤一次后原生54/filled0、中央DONE/本单预留0。唯一core16-fill-bc47261909684d40/intenta4c87e75d8c54a2c9e48f0c877b80ae1，09:50:33柜台3060 BUY100限22.08，实际22.01/gross2201全成56、成交50015217；raw native完整身份/价量额与实际SDK50→trade→56均保存。初次refresh误用严格Decimal比较native限价22.080000000000002，外部查询guard改<1e-9且错一分拒；原成交仅经无key只读适配器和原Coordinator入账，不重发、不手改成本。中央重复refresh及DONE同键重放不重复。
> **上层及剩余边界：** 原认证指定日HTTP18024、原SDK/原callback/原engine在监督器control/task disabled及原Global mutex独占下，真实Policy129→130条，6008753200股/成本75511→3300/77712；重复和重建消费不重复，时间仅归一化一次95033，已备份。native6008753300/可卖3200、0022363700/可卖3700、冻结0；原4482仍ACTIVE/1380预留，ETF经济/hold、Policy自动业务及R5保持不动。3060原生commission0.46221仅暂记0.46，最终费用原8+新1共9项待证，不按现金变化猜费。QMT42224/core未换；本轮18023金融及18024只读维护自有parent/child均已关闭，旧18022未重开。55既有core/control目标测试、10边界和2浮点例证通过；常驻正常网关迁移、双策略同时真实在途、自然部成竞争、真实桥柜台在途故障仍未完成。client finally保存覆盖了server的信息性pipe_dispatch_attempts字段，submit_attempts始终1，实际native两单及内存guard防重保持；不因字段缺失重启sender。证据data/shared_open_20261016/intraday-summary.json、两manifest/raw events、native收据、fill-central-committed.json及maintenance-intraday-consumer-result.json。

> **2026-10-16 09:39历史核对入口确认受限：** 用户明确终端只能查当天委托、无法查昨天，不再要求用户找昨日页面。当前boot实际probe_capabilities再次确认qmt_globals.get_history_trade_detail_data=False，而原生日线下载绑定True；这是历史交易查询未暴露，不与日线绑定混淆。原4482中央1380预留仍保留；原日终态待证，冻结0与当前空单不替代。发现实际跨日缺口：需权威历史/结算来源及持久终态恢复，不能称仅手工查一下即可解决。未新报撤/未恢复业务/未重启spent helper。证据data/shared_open_20261016/history-access-limitation.json及capabilities.json。

> **2026-10-16 09:35开盘只读检查：** 用户称重启正常并要求续测；实际QMT PID42224/09:15:15，当前core family/protocol/source/nativeFalse/businessFalse均匹配，新boot/session可查询，账户status0，SH/SZ今日历通过。原生冻结0，现金9192426.33，002236仍3700/可卖3700，今日orders/trades空，按4482原生查询空。终端旧日志独立找到4482原20261015最后于今天08:36:40仍51/filled0，未找到54等终态；昨日20:30真实pipe事件也仅51。**不能把跨日空查及冻结0当原单已撤；中央ACTIVE/1380预留保持，不新报撤。** 历史ORDER20261015桥调用仍拒，已一次请求用户在终端历史委托查4482最终状态，不要求重撤或重启。继续完成510300已结束20261013/14/15三日none/front/back读取，日期/正OHLC关系/正量额全部过，无download/Tick/分钟/金融调用，不恢复Policy/ETF/R5。spent18022当前无监听，未重启。证据data/shared_open_20261016/opening-summary.json及原始查询/log-matches。

> **2026-10-15 测试状态固定入口已建立：** 用户要求明确哪些旧桥已测、哪些当前新桥已测、哪些待补。请优先读[多策略共享QMT测试清单](docs/test-evidence/shared-account-test-checklist.md)，38个稳定编号分旧Redis／固定0.65管道／当前解耦核心三阶段，现场、样本、离线、可继承、未确认和未通过分列，带真实证据入口与补齐顺序；后续有新证据时更新对应行，不因换桥抹除旧上层验收，也不把旧结果冒充当前已跑。最新原4482仍按已保存证据50/0、1380预留未释放，当前成交回调链未补，不恢复Policy/ETF/R5、不新增调度；新query日线样本通过与尚不可用接口分别记录。Tick／分钟历史按用户要求不补测，必要报单风控仍保留。单证券唯一owner是现有设计，同证券多策略分仓不属于已支持功能。清单含真实合同及本地证据，位于现有忽略目录，只本地维护；本次仅整理文档，未发任何金融或行情RPC。

> **2026-10-15 晚上按用户新范围完成日线历史查询验证：** 用户明确以日频/周频为主，Tick及分钟历史不纳入当前验收，不再为其补测（不删除未来报单所需的行情风控检查）；Policy当前分钟读取既有证据保留。此次全部在外部跑，QMT核心/生产SDK未修改、不重启，0报撤/0Tick/0分钟历史/0经济账操作。唯一新原生数据准备共3次（逐窗口manifest先记attempt、不重试）：510300日线20161010—20261015、600036日线20250708—15、600036上市三日20020409—11，仍只两证券，非全市场。初始旧窗为空保留；准备后510300十年none/front/back各2433条，日期逐条恰等QMT SH交易日历、OHLC关系/有限正价格/正量额通过；2016首周5条独立窗口匹配。600036真实现金事件20250711原生单日及范围因子完全相同[2,0,0,0,0,0,1.043252]，与公司2025-037公告每股2元税前、零送转一致；原7/10close48.24→7/11preClose46.24独立算术正确。none/front/back/front_ratio/back_ratio六天均有效OHLC，局部仿射/比例跳变符合现金事件；front及front_ratio在最新20261015与raw OHLC相等，back及back_ratio在公司官方上市日20020409起三天与raw相等，均为本机经验锚点观察，不冒称厂商完整算法定义或dr方向已证；相同日跨不同请求窗及多证券请求值一致，IPO补数后旧日back值不变。15外部validator负例通过；另8组本轮真实日线wire经过实际0.65 BigQmtXtData/get_market_data_ex与原还原器离线消费，pandas日期索引/7请求字段/2433行及多证券价量逐值完全相同，无隐藏RPC/download/heal/cache/formula或网络；这是保存wire消费验证，不算额外现场8组。未执行外部策略。
> **数据边界及未通过保留：** 最新日线subscribeFalse初读到20261014，subscribeTrue取到20261015，所以外部必须核末根日期/覆盖率，不能把RPC200当及时/完整。只验证一ETF十年与一股票现金事件，送转/配股/股改复杂事件未覆盖。原生get_sector_list(allow_fallbackFalse)明确NotImplemented；历史ORDER/DEAL20261014查询明确get_history_trade_detail_data未绑定，两类均未过，不用硬编码板块或中央持久事件冒充柜台历史。另600036原生合约OpenDate返回0，与公司官方20020409上市日矛盾，单列元数据异常；没有手改原生值，不用它决定日线起点。最终只读账户仍原4457=56/100、4464=54/0、4482=50/0、成交唯一4457、0022363700，原4482预留/暂停状态未动，正常业务/ETFhold/R5不恢复，t-1仍PAUSED。结果data/daily_history_validation_20261015/daily-validation-summary.json及全部rawcase/manifest/post-query-financial-invariance.json；数据/私有脚本仅本地，未提交。

> **2026-10-15 晚上上游新提交只读评估完成，未升级/未动在途：** 用户要求看上游更新是否有用。GitHub API实查litaolemo/xtquant_big_convert main=ffcb2065eb4d2d84594ff60ea55a3feaddedc7d4/0.3.68，相比当前固定0aca9d5共10commit/21files。主要001c412缓存窄字段合并/跨进程锁与subscribe透传；ecfee3d(#414)原生空备注精确恢复依赖Redis，当前RedisFalse不直接受益；13b8391重启策略归属新增pipe内磁盘journal，思路相关但需本机FileIO适配，不能替中央账本；dda291c Redis响应兼容当前纯pipe无直接效益。实际下载固定head源仅静态AST，_handle_cancel_order/_apply_cancel_lookup/_apply_cancel_lookup_as_requested/_settle_cancel_from_status与原0.65全部相同，**没有4482撤单未确认的直接修复**，没有最终费用核对修复。最新源码未执行/安装/部署，不自动合入其QMT内文件写入、不启Redis，不覆盖本机签名门/解耦/nativeFalse/原生globals补丁。原4482未终态及1380预留、业务暂停、t-1PAUSED仍保持。完整API diff/静态结论data/upstream_review_20261015/compare.json及summary.json。

> **2026-10-15 19:00最终复核仍未终态，本轮只读跟进按约暂停：** 原4482全部身份匹配，native仍50/filled0/冻结1360.2856，中央ACTIVE/execution_pendingTrue/reserve1380，账户0022363700/可卖3600、今日成交仍仅4457一条，fill阶段submit0。本次未报撤/确认费/释放预算/恢复业务，不能称撤单闭环通过。t-1按约PAUSED、未新增次日交易排期；下一交易日盘前必须核原20261015意图5db12d36e6a54f34bbb95c8ded9f389f及账户/日/证券/remark和权威终态，4482空查或ID复用不可释放预留，不可按新日仅凭4482再撤或换key重发。18022 spent helper parent46604/child42780暂保留原单查询/事件记录（单发/单撤均耗用，新发窗已截止；不得重启发送者），仅原单真实终态后清理自有helper。正常Policy/ETF/R5及8费pending/ETF hold保持；已明确通知用户未完成和下个窗口。证据data/qmt_core_execution_20261015/followup-1900.json。

> **2026-10-15 18:30只读复核仍未终态：** 原4482全身份匹配，native50/filled0，中央ACTIVE/reserve1380/execution_pendingTrue；fill阶段submit0，无新报撤或费用确认，正常业务仍暂停。原helper保留，19:00最后只读复核；不重复撤，不猜终态或释放预算。证据data/qmt_core_execution_20261015/followup-1830.json。

> **2026-10-15 18:00只读复核无新变化：** 原4482账户/日/证券/数量/remark及limit全身份相符，native仍50/filled0，中央ACTIVE/reserve1380/execution_pendingTrue，fill阶段submit0。无报撤、无费用结算、无业务恢复，helper与原预留保留，仅18:30/19:00继续原单只读。证据data/qmt_core_execution_20261015/followup-1800.json。

> **2026-10-15 17:43用户GUI对照：4482手动撤单被柜台251013“不能重复撤单”拒，原API撤单已进入柜台待终态，不再请求重复撤：** 用户截图/实际日志17:40:25.342手工REQ、.378RESP[COUNTER][251013]/UI-61；初次API17:30:04REQ/.210RESP无error。17:42:37原意图仍ACTIVE50/filled0/reserve1380，不能当已撤或原生首次拒单，也不能仅据此断定17点后不撮合。已停止所有新增试单，fill阶段仍submit0；不再让用户撤/重启、不改QMT核心。后续只读核对原4482账户/日/意图/原生终态及冻结，不重复原cancel，不用换key重发；无可信终态不释放预留，不猜费用；一旦真实成交只接纳事实不再加单。可沿用18022 spent helper parent46604/child42780只refresh/记录，所有写fence已耗用，若终态则关闭自有helper；正常Policy/ETF/R5保持暂停/hold。源级外部修正4021789/150tests已推，当前helper未加载新源，不把源码修复当现场解决。证据manual-duplicate-cancel-proof.json。

> **2026-10-15 17:32关键：新core工作单4482未终态，停止任何新增单，等待用户手动仅撤原单对照：** 唯一core15-working-ee46a16da1bf/intent5db12d36e6a54f34bbb95c8ded9f389f，17:29:39 BUY10000223613.60已ACTIVE50/filled0/reserve1380；samekey重放无派发；17:30只关自有2RPC句柄，新transport0→查询同ACTIVE，独立events保持。17:30:04实际native日志CTradeClient.cancel4482/[REQ]、.210[RESP]error空(ACK)；3秒未见54，桥settlement合成cancel_error“not confirmed after63 lookups/stillstatus50”，SDK返-1让中央显示CANCEL_REJECTED但实际仍ACTIVE并保留预留；不是原生明确拒单。17:31:22只读仍50/0。根已请求用户一次GUI仅撤4482并告知提示，不重启QMT、不新下单，不重复请求。原helper18022 parent46604/child42780仍用于记录/原单查询；server金融单发/单撤均已耗用，不重启sender、不尝试新key重发。fill阶段submit0且blocked，只有4482可信DONE0/execution_pendingFalse才可继续；意外成交停止新增。外部facade已修三类合成超时/查询失败/未找到均抛不确定而不重发，25facade/合计150项通过并推4021789；运行helper仍旧模块，未热换，不算4482现场修复。暂未证新NativeBridgeAdapters有取消函数/原始ContextInfo回归，两版cancel调用四参相同，根因待GUI与native终态。费用/正常Policy/ETF/R5仍暂停/hold，不手改经济账。

> **2026-10-15 用户最新明确授权继续今天盘后所有可做补测，覆盖上一轮只读范围：** 根唯一金融helper18022，工作phase parent46604/child42780，复用原真实ledger/SharedOrderCoordinator，正常.53/Policy/ETF/R5不恢复，不清ETF业务hold。新唯一core15-working-ee46a16da1bf BUY100002236×13.60/fee20，外部固定manifest，17:25—18:00新发窗，submit0/cancel0尚未发送，实际只读SDK映射/HTTPpreflight200已过。计划同单ACTIVE同key→只关自有RPC句柄→原单撤；仅若权威DONE/filled0/无执行在途，才可另启新fill100×15.01阶段，合计新增成交上限100，任何意外部成/全成/UNKNOWN停止新增，只查原意图/原柜台。闭市报价明确同日收盘参考、不是伪新鲜；仅此模拟实例require_market_sessionFalse，原正常保护不改。QMT核心保持qmt_gate_core/原43900，不需用户换码。代码及审阅在data/qmt_core_execution_20261015；费用待证不猜账，不为双策略覆盖绕ETFhold。

> **2026-10-15 17时核心解耦版现场只读/鉴权验证通过；通用源码已选择性推送自有origin 6981169：** 用户已替换冷重启，模拟QMT新PID43900/16:56:10，同Demo16:56:27启动37模块。实际新qmt_gate_core返回family=qmt-gate-core-pipe-v1/core_protocol1/source0aca/.65/Python3.6.8/business_in_qmtFalse；用户启动日志实际RPC与App native均False；实际ping allow_order_methods=True（截图曾误读已向用户纠正），只是接口具备认证能力，正常业务未启。control_probe实测签名通过/native_calls0，错误key和已用nonce重放均拒；证明当前QMT允许HMAC及安全随机。外部15查询均正常回包，但初次两分钟subscribeFalse为空单独保留；更改**外部JSON** subscribeTrue/fillTrue后510300/002236均返回今天14:58/59/15:00三条有有效OHLC及至少一条正量额，含零成交填充分钟，不能把每条当真实成交。ETF10-09/12/13日线none/front均三日期有效OHLCVA；此窗口未跨分红，不证明复权算法边界或十年覆盖。收盘Tick/五档有效但非新鲜盘中。独立events pipe连接成功，单ETF有界订阅ACK/keepalive/原owner unsubscribe/自有线程join与句柄关闭均过，盘后未观察到新quote/trade帧，不冒称重构后新成交回调通过。已有4457=56/100和4464=54/0、成交仅1010000434557985，cash9192425.83/冻结0/8持仓(0022363700/可卖3600)前后相同，未新增报撤/历史准备。Policycontrol仍False、ETF hold/R5未恢复；8最终费pending。最后125离线检查通过（额外补原生accountkey不落查询结果的外部清理测试，不改QMT候选）。证据data/qmt_core/live-*及live-verification-summary-20261015.json。核心替换完成，当前不再让用户复制/重启；后续仅修改外部业务/参数/测试不需替换。原生适配/协议修复仍需新核心；正常.53生产/SDK未迁移，新核心真实新金融派发/新trade/error/部成回调尚未重测。所有本轮transport/订阅已自身清理，QMT继续运行。t-1已显式PAUSED，不另开跟进。

> **2026-10-15 核心解耦候选已冻结、等待用户一次换码冷启动：** 用户再次澄清目标是职责分离，不是行数。scripts/build_qmt_core.py已把原fixed-working底层改成稳定qmt-gate-core-pipe-v1，独立长期前缀qmt_gate_core；内仅原生适配/查询/委托回调/管道/RPC与必要准入，NativeBridgeAdapters不含信号源/SignalTradingApp/策略账本/分配/选价；adjust仅drain及执行事件flush，18个无用模块从嵌入表移除。日期/证券/复权/条数/测试流程均外传JSON，旧固定DAY/价格/manifest/request已删除。外部pipe_control一写一读、无自动retry，HMAC绑定account/boot/session/完整参数/requestID/短TTL/single nonce，在request cache claim前验，handler消费后才原生；普通读无key，金融仍只能原中央Coordinator。prepare_history仅显式签名单证券有界日/分钟，绑定down_history_data一次，调用成功不认证数据完整。只读CLI qmt_core_readonly默认不连、--live才查询、绝不报撤；正常.53生产/SDK版本保护未改，Policy/ETF/R5继续暂停，不能将此适配器直接放给策略或声称已迁移SDK。候选data/qmt_core/QMT_CORE.py与QMT_CORE_COPY_UTF8.txt/私有controller-key.txt已生成且冻结，GBK/UTF8逐字同源、Py36语法通过；124项离线含真实生成loader/init、实际handler/service+PipeControl到fake native单次提交/撤销/准备、鉴权/错误路径均过。**尚未实际部署/未证明QMT允许hmac/安全随机**。已仅请求用户一次：停止同Demo→保存此新copy→正常退出重登模拟8880656477→自动/手动同策略运行，回复“核心解耦版已运行”；勿重复问。收到后先严格family/core_protocol1/source0aca/nativeFalse/businessFalse/bootmetadata，再只读CLI无key查询和带keycontrol_probe(native_calls0)，不发新单/撤单/历史准备、不恢复业务。当前未确认前同Demo仍耗尽fixed-policy-afterhours-working100，旧qmt_ro_demo_20261014；不要向新管道先试或把旧metadata误当新通过。候选包含私有key/账号，不提交；代码与README未提交/未推送。t-1到期，不增加跟进。

> **2026-10-15 15:32新工作单恢复/撤销闭环完成，当前转入用户新授权“QMT最小核心、外部业务/测试解耦”代码任务：** 新work15-16d88d0cd13c4028/intent85d5ec4741954401b651d7a1df49e05e，15:22:40实际单4464 BUY100×13.60低限挂单，原生50/filled0；客户端受控丢弃HTTP响应体后lookup找回同一单，refresh ACTIVE，Policy预留1380；同键重放sent_againFalse。根仅停并替换自有helper RPC transport，关2客户端句柄→新transport0句柄，事件pipe保持，GuardClient submit_count1/cancel_count0保留，随后真实refresh重连仍同4464/ACTIVE。15:23:16原单撤单ACK后15:23:18权威DONE/54/filled0/reserve0；原生push50→54无本单成交。前后Policycash550115.41/预留398.29/可用549717.12及ETFcash499991.24不变，nativecash在本单发前15:22:39及撤后均9192425.83/冻结0；相对4457刚成时9192431.33的−5.50已在本单发前出现，不归给撤单费、不猜最终费，8费pending保持。已通过原认证HTTP/原consumer把4464终态补入实际Policy订单历史，重复/重建无新增成交或经济变化，仍129/3700/cost57493。新维护脚本maintenance_working_consumer_candidate.py结果通过、备份正常；根已关闭18020与18021自有helper，不停QMT、不恢复Policy/ETF/R5。当前同一Demo是已耗用fixed-policy-afterhours-working100、过15:25新提交截止，不按旧afterhours100身份操作。此项证明调用者响应体丢失及自有RPC客户端在途连接恢复，不等于QMTserver/券商断线/真实网络丢包；双策略真实在途及自然部成竞争仍未测。证据working-terminal-receipt.json与working-*、maintenance-working-consumer-result.json；t-1已按15:31到期无后续新发单。

> **当前解耦任务要求：** 用户明确让QMT内仅保留必须的桥核心基础功能，账本/策略/测试控制尽量外置，避免每轮复制。旧磁盘壳加载器曾FileIO被拒，不能恢复外部文件exec/import依赖或绕限制。主任务正评估稳定pipe/RPC/events核心，移除内联固定测试日期/价格/manifest，保留权限/单次写保护；不能只删固定guard后开放裸pipe写。只读评审发现现pipe缺应用鉴权，应使用一次可信部署的控制密钥、每boot会话nonce、完整请求MAC/短有效期/单次nonce，授权只传数据、不远程exec。需实测标准hmac/安全随机在QMT是否允许。裁剪依赖报告data/shared_resume_20261015/decouple-modules.json给54→36→31静态候选，尚未构建实证。不要将研究报告当部署完成；不触碰已暂停正常业务/实际资金历史。其他monitor/AGENTS改动仍不动。

> **2026-10-15 15:18用户新增授权继续盘后测试，根准备下一笔单一低限工作单：** 最新直接用户消息覆盖上一条“4457后不再新增本轮单”的范围：用户表示交易日模拟盘后仍可做测试并要求继续。根仅准备独立work15-16d88d0cd13c4028/Policy BUY100002236×13.60/fee20，窗口15:15—15:25，未复用已成4457/旧recover15身份；不动ETF hold、不恢复自动业务。新候选QMT_WORKING_20261015_COPY_UTF8.txt/phase fixed-policy-afterhours-working100/18020已生成并实际17guard检查、认证RPC重连路由fake句柄检查通过，根已请求用户先保存新代码再正常冷重启运行，回复待定。只能由根这一个发送者控制；拟同一单做HTTP响应体丢弃→原请求查询/同键重放不重复→只关闭并替换此helper独占RPC客户端transport（保留单发计数、事件pipe和QMTserver）→原单撤销与冻结释放。实际新order目前未发送，不能当这些通过；意外全成不撤/不反向，UNKNOWN只补查。心跳只观察不接管、不重复启动helper或发单。新manifest路径data/shared_resume_20261015/working-manifest.json。旧4457及Policy129/3700真实完成状态保持；8费待证。双策略同时在途仍缺ETF hold例外授权，不能因API技术可发绕暂停。

> **2026-10-15 15:11盘后实测全成与真实Policy补接均已完成，禁止再发单：** 用户明确授权盘后模拟试验后，根另持久唯一after15-b342162c667f416f/BUY100002236/固定限价15.01/fee20，与此前未派发recover15不是同一经济请求。用户先保存再正常冷重启，当前QMT PID51844/15:04:14，同一Demo真实phase fixed-policy-afterhours100/orderTrue、实际RPC/App nativeFalse。专用窗口15:05—15:30，仅隔离固定请求的Coordinator实例require_market_session=False，正常生产源码盘后规则没改；真实closing tick15:00、stockStatus5/openInt15明确非实时参考，日期/限价/tick/账户/预算/事件句柄保护保留。15:05:58订单4457实买100×14.83/gross1483全成56，trade1010000434557985，intent80223fb212834e289053742edad25a77；raw native回报账户/日/amount匹配，实际SDK50→成交→56及用户截图一致，submit1/cancel0。15:08同键重放sent_againFalse，无第二柜台单。原生成交佣金0.31143暂记0.31，fee仍UNCONFIRMED/剩19.69，当前8项费pending，不按5元猜结。原生cash9192431.33/冻结0、0022363700/可卖3600；中央同量，ETF经济量/hold不变。根另在原监督器control=false/任务Disabled/无engine并持原Global mutex下，通过真实认证历史HTTP(中央RO)+原callback/engine，将14日3819和15日4457分别正常消费到**实际Policy库**：127/3500/cost54509→128/3600/56010→129/3700/57493，重复补读和重建后仍129；probe15.85/grid2/其他标的经济字段不变，正常checkpoint，未造Task/手改成本/恢复业务。维护会话不是正常Policy业务重启，Strategy.loop/下单/邮件均禁，实际监督器仍disabled。自有金融18018(PID72904/53972)和维护18017/18019(PID50696/9924、8544/78140)均已关闭，QMT保留已耗用固定候选，不擅热换。证据data/shared_resume_20261015/afterhours-real-fill-receipt.json、afterhours-native-push-proof.json、maintenance*-result.json、afterhours-final-invariance.json；见docs/verification-log.md#afterhours-fill-and-real-consumer-20261015。t-1仅剩15:20/30只读收尾至15:31，不再发送，不重复通知。真实双策略同时在途、部成撤单竞争、在途桥/柜台丢回包仍未测，不能把本次单笔全成算这些通过。原恢复4457之外无新单，14:57cutoff试验仍派发0。资金容错方案未实施/ETF业务和R5不恢复。

> **2026-10-15 14:57现场恢复测试未赶上截止，柜台无新单；当前桥已换成当日固定恢复候选，不能按旧history V3身份读取。** 用户明确要求现在测试并授权并行；根唯一新意图recover15-e5153f41ace24f05，Policy BUY100002236×13.60/fee20，14:55硬截止，非14日旧单。3个子任务分别检查消费者、并发读取、候选审阅，均不发金融。候选实际17个guard/冷启动检查＋5个helper边界检查通过，固定0aca/原独立pipe，严格拒旧模块。14:50旧Demo自动启动导致热切拒绝；14:51:42用户再重启新PID67964，14:52:14根新冷检查返回False却被CORE['stopped']读取，报bool错误（根代码缺陷，未加载桥/未发单）；已修为{'stopped':False}并补成功返回契约验证，用户同会话重复制运行。实际新源phase fixed-policy-recovery100/orderTrue但server和helper均14:55后硬拒新提交，RPC/App native实际False。14:55:01认证预检成功但已过截止。用户14:57坚持试一次，根用同一受限认证HTTP请求一次，409 submit cutoff14:55，lookupNone，**HTTP尝试1/柜台派发0/撤0**；14:57:41实际native今日委托[]/成交[]/冻结0/cash9193914.33。原manifest持久HTTP_REJECTED_CUTOFF_NO_BROKER_DISPATCH，不换key/改截止重发。独立helper18016自有PID28056/15708已停止，QMT67964保留当前已截止固定候选，不擅热切/恢复业务。详见data/shared_resume_20261015/late-http-attempt.json、late-final-native.json及docs/verification-log.md#late-recovery-window-20261015。并发只读另25GET/10峰值通过、Policy补接5项通过，均不能称双策略真实在途或实际Policy已消费。Policy仍127/3500未补接；根已让子任务只准备盘后维护消费者和检查监督器互斥，尚未实际apply。费用7pending/ETF hold/R5保持。

> **2026-10-15 历史费用按最低5元思路复核：** 用户补10-07至15日完整截图15行，原8日至13日14行已有GB18030导出，本轮加14日2742。按日期/方向/成交额候选对应真实Policy历史及中央fills，Decimal复核：8笔费用正好5元（仅金额现象，不证明原生费率下均触发最低；588000成交31640若套后来ETF回报万3应9.492，须保留最终费率差异）；3笔沪市小额BUY为5.16/5.25/5.05，数值精确吻合“5元+成交额×0.00001按分舍入”的假设；4笔大额股票SELL费用54.07/54.05/51.91/52.22，不能仅用最低5元解释。尝试原有万1.05佣金+万5卖出税+沪市万0.1过户的诊断假设仍差0.03/0.04/0.04/0.03，不改费率凑精确值，不把残差擅归分笔舍入。002738回报61.24602高于流水候选总费52.22，证明“全部只是漏最低5元”解释不足。15流水14个余额连续检查全过；10-09本地600660买10858/5430两记录仍未匹配截图。所有合同归属仍为候选，未新报单/确认费/改经济账，7pending和ETF hold/Policy暂停保留。证据data/fee_review_20261015/historical-min5-recheck.json；见docs/verification-log.md#historical-min5-recheck-20261015。

> **2026-10-15 14:00费用复查：新增14日流水可见，仍缺合同绑定，未结费/未新发单。** 用户提供资金流水并允许必要时再做模拟订单测试；本轮优先核查已有3819，无新请求/发送者/报撤单。用户截图及Computer Use实际读到14日18:13:40流水2742证券买入-1506.000、余9193914.330；3819真实gross1501/原生commission0.31521/中心暂记0.32，若2742对应3819则总费用5.00、待补差4.68。流水证券/合同/数量身份仍空，不能制造最终结算receipt或按差额改账。0.50盘中至结算现金变化可与该净额算术对应，仍不认定具体退款项目。用户确认普通成交查询查不到昨天，不再要求反复找旧成交/交割菜单；后续所需GUI操作直接向用户说明，本轮输入未能切页面不继续试点。费用7项待证/原预留/ETF hold及Policy暂停均保持。新订单不是本轮必需，最终流水有结算滞后，不为核差加仓。证据data/fee_review_20261015/yesterday-cashflow-candidate.json；见docs/verification-log.md#fee-cashflow-2742-20261015。新增模拟测试授权保留为可选，任何后续真正发单仍须新唯一意图/明确受限候选/新鲜行情及原共享保护，不能重用3453/3819。

> **2026-10-15 共享账户恢复排查第一批完成，Policy继续暂停：** 用户要求按旧问题和缺项逐项测试，未恢复Policy/ETF/R5。真实pipe只读ping/部署身份history-readonly-v3/orderFalse/资产/持仓/今日委托成交通过，今日0委托0成交/冻结0；中央前后表相同，Policy实际127成交/11529快照不变。发现正常events HTTP/SDK只有当天读取、暂停跨日可漏已DONE成交；已在源码补可选day=YYYYMMDD和event_day回显校验，并在Policy加显式replay_shared_day，经原callback单次时间归一化和原engine去重，不自动启动/回放/refresh。279网关与81Policy定向用例通过。另2项私有真实SQLite副本验证通过：3819完整可信receipt经认证SDK/ASGI读取进入真实引擎，3500/54509→3600/56010、127→128，重复读取及引擎恢复后不重复；新桥实读可卖3600在中央副本正常T+1更新3500→3600，费用/现金/归属不变。**仅源码/副本验证，尚未加载运行网关SDK或实际消费Policy，不宣称线上补接完成**。新桥当前金融写仍禁；不重发14日3453/3819或历史补充。7项最终费未证、ETF hold、600660 UNASSIGNED及原启动告警根因保持。两策略同时真实在途、自然部成竞争、桥/柜台在途丢包仍未覆盖。结果data/shared_resume_20261015；见docs/verification-log.md#shared-resume-paused-20261015。其他monitor/AGENTS改动保留，源码本轮未提交/推送。

> **2026-10-15 09:21当前时段完整重启对照通过：** 用户正常重启，新模拟PID9136/09:19:52；QMT native18028请求09:20:13.311，同一只读Demo09:20:14.240自动运行。根09:21真实pipe身份history-readonly-v3/orderFalse及资产读取成功，未见本次新非法IP，未发金融或历史准备。证据data/demo_pipe_20261015/restart-0920-readonly-check.json。本次只增加‘09:20完整重启成功’样本，不证明08点维护/时段根因，不宣称08:52复发已修，不认定用户已改持久重启时间（未检查）。原计划启动根因/费用/消费者待验及Policy/ETF/R5未恢复保持；当前桥运行，不再循环重启。

> **2026-10-15 09:17临时恢复：延后手动启动同一只读桥成功，计划启动问题未根治。** 用户09:16:18在同一模拟PID64816手动运行，无新告警；根09:17真实pipe ping/部署身份history-readonly-v3/资金/8持仓/当日委托成交通过，今天委托0/成交0/冻结0；未调用金融或历史补充。原生cash9193914.33比昨晚多0.50，归属未证，不据此结清费用或改中央账；Policy/ETF/R5仍未恢复。证据data/demo_pipe_20261015/manual-delayed-start-readonly-check.json。只能确认延后手动运行可恢复，08:52真实IP18028告警且首告早于桥执行的事实保留；不能把手动成功说成自动重启修好，不循环重启、不更改安全限制、不要重发14日原单或历史准备。

> **2026-10-15 09:15重要纠正：08:52计划重启再次18028告警，Fake-IP不是充分根因。** 新模拟PID64816/08:52:26，Clash排除仍生效、DNS真实101.200.85.37；QMT自己的CAITokenManager08:52:33请求xuntou.net:18028。原生FIRST onIllegalIPFind08:52:40已告真实IP，桥到08:52:45才执行，08:52:50被停；两个native开关与order仍False。首告早于桥执行5秒，不据此称管道被封或桥发TCP。昨天Fake-IP主因判断应撤回，昨晚单次正常重启仅为单次通过，不是根因修复；当前更支持终端自身启动网络与检查器冲突，内部归属/时序机制未定。当前检查未见该18028活动连接，根已请求用户关闭告警后只手动运行同一Demo，等待回复；不循环重启、不更换源、不改Clash/QMT限制、不自行报撤单或恢复业务。证据data/demo_pipe_20261015/restart-0852-invalid-ip.json。下方14日晚已恢复是历史，不能当今天健康。原经济单/费用待证/Policy消费与R5限制保留。

> **2026-10-14 22:04完整重启对照通过：Fake-IP域排除后同一只读桥冷启动及查询正常。** 用户正常重启模拟QMT，新PID74516/22:02:15，当日模拟账号登录成功，同一Demo22:02:39自动运行（owned cleanupFalse符合干净会话，nativeFalse/orderFalse）。QMT自己的CAITokenManager22:02:27再次请求xuntou.net:18028，DNS已是101.200.85.37；本次观察未见新非法IP事件。根22:03真实ping/身份/资金/持仓/当天委托成交只读成功，仍3453撤0、3819全成100、cash9193913.83/冻结0，无新金融或历史准备请求。证据dns-fix-full-restart-readonly-check.json。此对照进一步支持此前Fake-IP兼容冲突，只证明一次完整重启，不认证所有未来定时重启、在途/跨日恢复或检查器内部归属；上层/费用/R5约束保持，不重发历史数据准备或原单。当前QMT/桥运行，不循环重启。

> **2026-10-14 21:57恢复：用户保存Clash域名Fake-IP排除后，同会话只读桥已实际恢复。** runtime/check配置均含xuntou.net/+.xuntou.net，DNS返回真实101.200.85.37。用户21:55:52运行同一Demo无新告警，日志owned cleanupTrue/orderFalse/RPC和App nativeFalse；根capabilities、ping/身份/资产/当日委托成交实际通过，3453已撤0、3819全成100，cash9193913.83/冻结0，无新订单或历史准备。当前模拟QMT85144保持运行，不重启；Policy/ETF/R5不恢复。只证明本会话恢复与DNS修复生效，完整计划重启对照未做，不称重启稳定性已全验或checker内部误判已彻底证明。看dns-fix-readonly-startup-check.json及core-progress最新；下方20:51已停描述是历史，不据此循环重新启动。

> **2026-10-14 21:40新异常：20:50计划重启后，QMT自身18028请求与Fake-IP冲突待对照。** 新模拟PID85144/20:50:39，原生日志slotSetTime client restart证明按计划重启，不是已证崩溃。终端保存startupAutorun=true，同一Demo20:50:58自动启动，实际orderFalse及RPC/App nativeFalse；20:51:03原生onIllegalIPFind198.18.0.10:18028停止策略。20:50:57.455 QMT自己的CAITokenManager请求xuntou.net:18028，Mihomo20:50:57.500记录同域端口DIRECT；当前Clash TUN/DNS hijack/fake-ip198.18.0.1/16启用，xuntou无Fake-IP排除，系统现解析198.18.0.14（不冒充原.10映射）。强证据支持终端自身启动网络/Fake-IP与策略检查冲突，尚无内部调用栈或真实DNS对照，不称管道被封或根因已彻底修好。当前策略已停，不发RPC、不循环启动、不改终端安全/网络配置；后续最小对照为仅该域返回真实DNS，DIRECT路由本身不取消Fake-IP。保存core-parity/restart-2050-invalid-ip.json；原金融单不重发、费用待证和上层暂停保持。终端保存.py非明文，不能据其AST宣称源一致。

> **2026-10-14 16:07关键完成：ETF近期历史日线已通过，桥漏捕获历史补充全局函数已修。** V1同主线程有界订阅读到510300/002236今日收盘3分钟；V2当天日线有效，多日仅当天派生复核为PARTIAL不作历史成功。V3把手抄函数名单改为runtime统一capture；16:04真实QMT注入download_history_data/down_history_data为_PyContextInfo的Boost.Python.function，入口/strategy/handler/provider同一对象，SDK禁用未变。根持久manifest后仅调用一次down_history_data(510300.SH,1d,20261009,20261013)，原生返回True；随后真实桥get_market_data_ex False/True取得10-09/12/13全3条有效OHLCVA/正量额，legacyget_market_data也过，绝非外部价格或前值padding。固定窗口已完成，不重发补充；handler history_completeFalse仅表示它自身不认证完成，root实读结果/manifest才是证据。原生get_local_data仍{}、长日线/更早分钟/批量未测，不泛称所有历史接口已过。当前QMT同一Demo实际V3/history-readonly-v3，金融写/外部SDK/自动download仍关闭，无交易helper，Policy/ETF/R5不恢复；费用/Policy真实成交补接仍待验。已选择性推送origin cf21eeb（flat-global-capture通用补丁及README，私人Demo/经济记录仍本地），前提交bd0f393保留native守卫。看core-progress/下方V3结果，别按旧‘等待只读重载/日线还空’描述行事。

> **2026-10-14 15:15接续：收盘无工作单，下一步仅通过桥验证K线；等待同一Demo只读更新。** 15:01实际原生3453=54/0、3819=56/100、无冻结/执行在途，3819可信同日receipt已保存，费用/Policy消费仍待验。根已关闭自身两个交易helper（18014/98094、18015/99715），QMT62724保持运行，禁止重开sender或任何新单。用户明确不找行情图、不用新浪替代QMT验证；根已准备QMT_HISTORY_READ_DEMO_COPY_UTF8.txt，22只读RPC/orderFalse/nativeFalse、16单码count3日/分钟有界参数组合、实际servant/kwargs/线程取证，39项离线拒绝与19项完成阶段清理检查通过。以根实收3819全成凭证＋已耗尽固定守卫证明旧阶段完结，不再顶层调用原生查询；根已验实收receipt和delivered7函数逐AST相等。已请求用户一次只停止当前Demo全量换该新文件并原模拟实盘模式运行，不需重启QMT；回复待定。未重载不跑新cases或称K线已过。真实终端签名支持subscribe，当前code/count3并非heavy读取，不能将全零归因worker；历史日/分钟仍FAIL，盘后继续。测试通过的通用native隔离源码patch＋README已选择性推送origin bd0f393；包含账户/账务的Demo、HANDOFF和验收日志未提交。先读core-progress最新，别按下方helper仍running旧描述行事。

> **2026-10-14 14:55当前：新增实际成交测试已通过，停止新增报单、继续历史行情只读排查。** 用户明确新增授权一手成交测试后，唯一新request core-fill-9d8496fbc35147c6，经认证真实中心报一次，柜台3819于14:51:54 BUY100×15.01全成/gross1501，成交1010000032422034；raw原生与实际SDK成交/委托推送及权威查询一致。中央3819 DONE/filled100/execution_pendingFalse，但最终费UNCONFIRMED，暂记0.32、仍预留19.68，不猜最终费。原生0022363600/可卖3500、冻结0；Policy账面551598.72/总费预留378.60/可用551220.12，真实同日accepted_events完整receipt已保存。Policy上层未重连，仍基线3500/成本54509，正常消费者补接验收前禁止恢复业务，不手改成本历史。当前同一Demo是新fixed-policy-fill100阶段（nativeFalse），helper18015/session99715；旧3453零成已撤不重发。14:43热切检查顶层nativequery缺上下文报None.request_id，未发新单；用户允许正常重启，实际新PID62724/14:48:23；当前源仅允许干净会话启动、任何已有local bridge模块立即拒，原warm transition15项不代表当前已支持热切。新会话14:50:50正常启动后才发送。14:54:40分钟/日线仍全零，已请求一次用户打开510300日K作本地来源对照，待回复。用户硬截止14:55后不新报单。详见下方新记录、core-progress及fill-committed-receipt-native；旧费用/ETF hold/R5/不接上层约束保持。

> **2026-10-14 14:27当前：新桥单笔下单/零成撤销闭环已通过，禁止重复试单。** 冷会话只读v3两native旗标False且不再58610告警；当前同一QMT_RO_PIPE_DEMO已是固定交易候选（不是只读CORE）。唯一请求core-buy-82372c0d6252410f，经认证真实共享账本入口买002236100股×13.79，柜台3453：原生及实际SDK推送50→54，ACTIVE同键重放不再派发，撤单ACK后查询确认DONE/成交0/该单预留0；原生冻结0、Policy可用552741.12恢复。14:25原生按3453查询核实模拟账户/当日/来源QMT_RO_PIPE_DEMO/原remark；14:27仅关闭专用RPC连接再连1→0→1仍查询一致，无新报撤单。用户当前截图实际是模型交易“成交”页，已请求一次手切左邻“委托”，工具点击未切换；别因此重复下单。真实成交/成交回报、错误回报、部成竞争、在途断连、跨日、完整历史与有效K线仍未覆盖/失败；旧六笔最终费/ETF hold保留，Policy/ETF业务未接新桥、R5不接。接续[新桥实际闭环](docs/verification-log.md#pipe-fixed-buy-cancel-20261014)、core-progress及唯一manifest；不要按下方13:45身份待确认或未运行旧描述行事。

> **2026-10-14 13:45终端目录变化，账号身份待重新确认：** 13:39:52短诊断已实际完成、无桥/行情/清理调用，仍58610告警；日志old_service_running=False/native_flag=False/native_module_cached=False、heavy引用False、RPC句柄0，SDK module/CLIENT仍存在及一旧quote accept线程，存在不等于已证告警源。用户只问了“43行与完整桥”的区别，根已解释，未代替用户重启。13:45只读进程核验旧模拟进程已不在；新PID49952/13:43:54启动，exe为D:/国金证券QMT交易端/bin.x64/XtItClient.exe（不同于旧模拟目录）。不能按目录推定真/模拟；已向用户请求确认仍是模拟8880656477，回复待定。在确认前**不连接/查询任何账户/运行桥/报单**，不读取新终端账户日志、不操作新进程。短诊断与重启对照结果尚待新会话，旧last-log13:39不能当新会话结果。看core-progress最新phase。

> **2026-10-14 13:36源码已核实，当前先做短只读诊断：** 用户附件与v3 UTF8文本完全一致，不能归咎复制错。13:24新截图/原生日志栈为顶层194→owned cleanup171→旧RPC.stop heavy.join(1s)→KeyboardInterrupt；新init标记未执行。只证等待中被中断，不证无限死锁/人类操作者。上游stop会在join前丢heavy引用且不验存活，6个无券商真实方法/独立线程检查复现风险。根已请求用户将**同一Demo临时替换QMT_BOOT_STATE_ONLY.txt**只打印旧对象/线程栈；不启动桥、不清理、不行情/网络/RPC/报单，回复待定。此刻不要再运行v3或尝试读管道。新main6e2b571已只读核对：今天合缓存/备注修复，无58610/pipe.stop/join/flatloader修复，当前CORE仍旧固定基线加隔离补丁，未升级生产。接续core-progress当前phase及新附件比较/停止审计记录；需干净会话时须先讨论此前不停止QMT的约束，不跳过旧线程来凑启动。

> **2026-10-14 12:23第二次58610告警仍未解释，v3只启动定位待用户：** 用户12:13/12:15重跑后仍非法IP127.0.0.1:58610，本轮根任务发送RPC0；旧日志仍有自动startup tick与财务warmup，不能假称前一处provider漏传已解释全部原因。根已去掉init自动行情/财务调用并打印core-no-native-v3及实际RPC/App两False，实际对象核验提前到service.start前；完整init三场景离线通过（False无data/native/file/socket/thread，unsafe服务启动0并抛错），不宣称原生已修复。用户被请求重新打开最新版UTF8文本复制同一Demo、**只启动不查询**，回复待定；未看到v3+两个False及无新告警前不发RPC/订单、不反复启动、不重装/停止QMT终端。最新progress/core-build/full-init-before-start-checks与下方补记接续；旧自动SDK缓存/后台等均只是待证假设。

> **2026-10-14 12:10新SDK限制修复待重载：** 用户12:02运行CORE后实际合约/Tick成功，K线零占位、日历4s超时，QMT弹非法IP127.0.0.1:58610并12:02:40停止模型。上游RPC另建行情对象漏传native禁用开关，原74检查未覆盖构造，根已补传参并堵缓存module绕过；实际构造/False/True/cache/fallback7组离线通过、真实SDK/管道调用0。同一CORE复制文本已更新，用户被请求再次复制运行，回复待定；未确认新源码就不跑RPC/订单。当前模型止、终端保留登录，不泛重启；用户说其未手停，不能把I/O取消当整个QMT崩溃。K线仍未过，日期不伪造，旧费用hold保留。详见[实际告警及修复](docs/verification-log.md#pipe-native-sdk-denial-20261014)及core-progress；下午跟进依此最新条，不按下方等待首次重载旧描述行事。

> **2026-10-14 11:54重点改为新桥核心兼容：** 用户要求先测旧桥基础能力，下午授权低限价模拟BUY100后查询/原生推送/撤单闭环。扩展CORE仍交易False，22窄名单及自有有界quote；实际loader/guard74、自有清理31等离线通过，等待用户同一Demo更新确认，原生扩展/交易未执行。Policy/ETF不恢复新桥自动业务、旧费用hold保留。t-1已按最新范围改“新桥基础功能验收（模拟）”今天下午接续，不能执行旧业务排期。先读[核心验证准备及限制](docs/verification-log.md#pipe-core-parity-20261014)与data/demo_pipe_20261014/core-parity/core-progress.json；已准备认证真实ledger隔离客户端，尚未开写/服务或另起发送者。原始事件来源、真实pipe连接及一次发送防护必须保留，不把SDK默认账号/ready/估算金额作柜台事实。

> **2026-10-14 11:25独立只读pipe demo通过：** 上游0.3.65固定0aca9d5单文件经补齐窄名单/模拟账号边界/stdout日志，在用户模型交易实盘模式下实际7项RPC全成功，cash9195420.33、原生8持仓、510300当前tick可读。54项server/loader及11项client离线通过，权限控制未关闭，未报撤单/改账/迁移现有服务。原t-1仍PAUSED，旧网关connected=false、Policy127/六项最终费待证/ETF hold保持，R5不接。推送/交易/跨日和正式迁移未通过，不能把此demo称整体验收。详见[只读实际结果](docs/verification-log.md#readonly-pipe-demo-20261014)、data/demo_pipe_20261014/native-result-summary.json/progress.json；GBK原源码/UTF8复制文本内容一致。

> **2026-10-14 09:23桥初始化被FileIO拒绝：** 用户已解锁，模拟8880656477/日期14可见。09:11原BIGQMT_GATE启动实报PermissionError:Foribdden FileIO，桥false而Redisactive；不再反复要求解锁/登录或重复启动原桥。只确认FileIO受限，不能扩大为所有网络/IPC禁用。当前0.3.53加载器依赖读取外部模块，需要核对终端支持及券商允许的兼容方式，不能关闭安全控制或自动升级/换传输凑测试。真实试验发送0、ETF hold保留；最新事实见docs/verification-log.md首条及data/preopen_20261014/bridge-fileio-denial-0923.json/progress.json。

> **2026-10-14 09:12用户已登录：** 模拟QMT新PID34104/窗口8880656477已出现，用户确认打开流水；不要再要求密码或重复开终端。桥connected=false，BIGQMT_GATE待接续；工具当前显示Windows锁屏，已请求用户解锁桌面后由根任务核对并启动原桥。未能读取QMT控件前不输入，不绕登录/旧入口。进度data/preopen_20261014/progress.json、user-login-0912.json；真实试验发送0，ETF hold仍在。

> **2026-10-14 08:35新阻断：** 08:15模拟柜台网络EOF/10054及登录失败，08:24—25终端清理退出；08:31本地桥也断，原生查询503。Policy/网关仍运行、成交127/在途0，没有崩溃或升级证据，退出操作者未知。根任务08:34已只打开原模拟XtItClient，新PID30832停在账号8880656477密码空的登录页，已请求用户本机登录；不要重复开终端或发送订单，登录后复核原桥/当日日历及持仓。见[新异常与恢复等待](docs/verification-log.md#simulation-login-outage-20261014)、data/preopen_20261014/progress.json。此前08:18本地WS健康不代表柜台仍登录。ETF hold不清，R5不接。

> **2026-10-14 08:07盘前：** 新601888600股T+1已在柜台/中心核验为总量/可卖1000，Policy127成交/费用预留保持，无工作单。实际GUI查询取得13日18:40三条流水并导出，末余额9195420.33与原生cash相同；仍缺证券/合同归属，费用5.25/5.05/5仅候选，ETF hold不解除。M05专用工具/唯一SELL100请求已准备、9项fake检查通过、尚未选价/发送；SH今日日历暂[]，开盘前复核，不绕检查。接续[data/preopen_20261014/progress.json](data/preopen_20261014/progress.json)及[当天结果](docs/verification-log.md#shared-preopen-20261014)，真实发送仅根任务统一执行。

> **2026-10-14剩余测试已定时排期：** 同一跟进t-1已更新为盘前/盘中每15分钟逐项接续M01—M08，覆盖新600股T+1、费用取证、ETF有条件补BUY、双策略同时在途、独立客户端在途恢复、自然部成/竞争、风控与尾盘、收盘核验。见[逐项计划](docs/verification-log.md#shared-test-plan-20261014)。仅模拟8880656477；费用未可靠核实不解除ETF hold，缺前提不冒充通过。用户已实际确认13日流水暂无行、模拟菜单未见交割/结算单，14日再查询13日，不反复寻找不可见菜单。盘外不报单，14:56:30后不新启撤单实验，真实报撤单由根任务统一协调；R5未接。

> **2026-10-13 15:22并行验证与费用保护已加载：** 14:42盘中两策略24轮264次并发GET全200、回报/持仓隔离无漂移；另17个真实行情GET及25项实际/本地校验通过。T+1/买卖零成撤销等已完成，未重复报单。费用新增36项、首轮相关206项及最后超预算路径74项（有重叠）/Policy消费者7项通过；收盘后增加fee_accounting，显式迁移5笔已扣暂记，原经济表/Policy127成交与成本不变。新增预留Policy159.86、ETF19.74，可用552741.12/499971.50，账面553100.04/499991.24不变。执行DONE≠费用确认；目前6项仅费用待结、execution_pending均false，无柜台工作单。原ETF retry1重放未再派发，跨策略撤单409、策略费用写入口404。可信超预算凭证会持久blocked而不猜扣费用，来源按账户/日/类型/ID防重。实际完整费用尚未获得，ETF operator_hold不清、R5不接；17:30/17:45继续结算查询。见[本轮结果及未覆盖](docs/verification-log.md#parallel-fee-safety-20261013)。

> **2026-10-13 13:53费用定位补充：** 用户提供历史资金流水；候选对应显示10-12 ETF440元实际支出445、股票BUY3104支出3109，股票SELL86262净回86209.78；原生费用0.132/0.65184/61.24602均不能直接作最终费用。大额SELL在明确税/过户假设下的非税费用隐含率约万1.05，不是已确认纯佣金，真实万0.85不套用。截图缺证券/合同身份，不据候选匹配自动扣账，未改费率/经济历史。中心费用完整性及已DONE差额仍待修；ETF继续检查暂停，Policy健康、成交127。今天流水尚未可见，需结算后新查询。见[模拟费用分析](docs/verification-log.md#simulation-fee-analysis-20261013)。

> **2026-10-13 10:40当前：Policy已恢复；ETF已卖出，费用/现金差异待查，下一笔BUY暂停。** T+1解禁、Policy SELL100零成撤销与份额释放已核验。跨日成交ID冲突已修；两条新历史仅补存，持仓1000/成本50683未重算，成交127。ETF原SELL100零成撤销后，唯一有界retry1订单2318卖出100股×4.315；DEAL费用0.12945，但柜台可用现金只增426.50，完整结算不能认定通过。未按差额猜算费用或更改账目，未买510500。ETF服务PID81424已恢复查询，持久operator_hold_reason使其重启后也不发新单；WAITING_OPERATOR_REVIEW是主动检查暂停，不是新崩溃。见[当天结果、修复与未覆盖](docs/verification-log.md#shared-opening-20261013)。R5仍未接入。

> **历史09:48暂停修复，10:16已恢复Policy：** 601888新50008483/50008484与9月511260旧成交同号，原全局索引拦下两条新历史。两库备份data/crossday_repair_20261013保留；clone按真实SDK归一化回报验证后只补存已提交中心事实，15只持仓经济字段不变。不要再次回放改变经济量；ETF尚受上方费用检查暂停约束。

> **2026-10-13 09:12盘前：** 002236总量/可卖3500、510300总量/可卖100，柜台与中心一致；成交124及现金/费用预算不变，无在途。昨夜无再次异常退出，维护断连已恢复。原ETF服务09:35执行已授权轮动，Policy SELL100撤销计划仅持久化ID未选价/未提交；跟进09:30/09:45。见[盘前结果及条件](docs/verification-log.md#shared-preopen-20261013)，原始文件data/preopen_20261013。开盘后不另开ETF发送者，实际自然成交按增量核对。

> **2026-10-13 00:11退出证据已加载：** Policy独立异常/生命周期日志、定期全线程堆栈、被动原生快照与Windows WER已启用；23项主验证＋1项保留上限通过。禁止改回常驻调试附加；其被强杀连带终止目标的风险已在隔离测试确认。真实首份快照5.7MB、无调试附加，资金/持仓/成交124保持。见[新增诊断机制](docs/verification-log.md#policy-exit-evidence-20261013)。22:23根因仍未定位，T+1继续。

> **2026-10-12 22:51盘外跟进：** Policy 22:23意外退出一次（exit_code=1），13秒后看门狗自动恢复，根因未定；费用对账刷新继续成功，持仓/资金/成交124未变。见[夜间跟进](docs/verification-log.md#night-policy-crash-20261012)。明日仍需T+1/轮动，不把服务恢复等同于退出原因已修复。

> **23:15补充：** 已保全退出前完整归档，无异常堆栈/正常停机/内存保护记录；补齐stderr追加、faulthandler、文件异常堆栈和归档防覆盖，6项验证通过并加载。仅修诊断缺口，22:23根因仍UNKNOWN，资金/成交未变。

> **2026-10-12 21:35夜间邮件循环已处理：** 原生费用27.8391→27.839100000000002尾差被严格判等误拒，现仅对有界float表示尾差兼容，保留原费用不改经济账。原意图连续3次refresh成功，Policy恢复后无新对账失败；恢复产生的3条旧生命周期提醒仍属已知分类问题。
> [归因与邮箱实查口径](docs/verification-log.md#native-fee-tail-alert-20261012)；gate104/Policy7项通过，资金/成交124不变。

> **2026-10-12 20:40五项规则复核已完成并加载：** 加权首仓、全买入制动、独立尾盘撤单已实现；跨日退出保持，紧急退出采用先撤买再卖。旧五项差异已收敛，历史未定说明不再适用。
> [裁定与验证](../policy/docs/policys/rule-alignment-20261012.md)；Policy443项通过，运行成本/参考价/持仓/预算与成交124保持，明日T+1跟进继续。

> **2026-10-12 19:39费用预留与ETF显示修复已加载：** Policy可用582958.29元，股票86262元卖出款仅保留199.06元费用预算；完整费税仍待证，不冒充DONE。ETF旧错误经认证GET归档，失败次数0、最近意图DONE，盘外等待正常。
> [修复与剩余限制](docs/verification-log.md#sale-fee-reserve-fix-20261012)。gate200/Policy6项通过；明日T+1跟进保留。

> **2026-10-12 盘外补测：** 新增故障验证发现回放JSON读取的身份/价格校验缺口，已复用原准入校验修复并加载；
> 相关gate157/Policy20项通过。今日新成交后的实际Policy重启持仓3500、成交124未重复应用，中央经济行不变。
> [盘外记录](docs/verification-log.md#shared-account-afterhours-20261012)。普通共享入口拒绝盘外新单，未放宽正常时段保护。

> **2026-10-12 收盘前现场验证：** 现有Policy完成BUY200股挂单零成撤销、实际BUY200股、真实去重/资金隔离及当日可卖限制。
> 同请求重放、改请求/跨策略撤单/旧入口拒绝、尾盘状态18及收盘后持久拒单均已验证，柜台无在途。
> 002236持仓3300→3500、可卖仍3300；Policy可用496895.35，ETF现金499559.87不变。
> [现场明细与未覆盖项](docs/verification-log.md#shared-account-close-live-20261012)。明日核对新增200股和ETF100股解禁。
> SELL零成撤销未赶上安全窗口、实时部成未捕获；留待交易时段补测。ETF14:40后WAITING_SESSION正常。

> **2026-10-12 施工完成：** A/B/C三组已加载模拟网关，gate240/Policy51项定向验证通过。
> GET仅回放已接纳事实，True分支漏检和SDK点段已修；旧库材料补齐未改经济记录。
> Policy自然卖出2200股的86262元本金待全费税，可用仍50万；ETF恢复且没有重发首笔。
> 最新事实与剩余跨日项见 [施工验证记录](docs/verification-log.md#shared-account-implemented-20261012)。
> 下方“尚未实施/FAIL”是历史评审状态；当前工程有条件通过，明日T+1/轮动与R5仍未验收。

> **2026-10-12 第二轮评审已收敛：** Pro 接受 F1—F4，下一步按
> [施工设计](docs/analysis/shared-account-implementation-design-20261012.md) 完成三个修改组。
> 文档包含旧库兼容、成交/终态导出合同及定向验收清单；目前仅完成设计，修复尚未实施。

> **2026-10-12 交叉评审更新：共享执行闭环尚未通过。** Pro 多数修复合理，但冻结候选和
> 本轮所取 D 盘版本均存在“中心拒收成交仍可从 scoped events 导出”及原生交易状态 True
> 分支漏检；D 盘还缺候选的量价额一致性、SDK 点路径段防护。本轮仅交付分析与方案，
> 没有把修复部署到运行服务。早盘正常成交与迁移事实保留，不能扩展成异常路径已通过。
> 后续先读 [交叉评审与选择性重测清单](docs/verification-log.md#shared-account-cross-review-20261012)，
> 只重测受修改影响的功能；次日 T+1/轮动仍属待首次现场验证。运行服务与既有定时任务本轮未调整。

> **2026-10-12：共享模拟账户已正式启用。** 网关为 `enforced`，旧账户级报撤单返回 409；
> Policy 已启用策略专属账户，原策略规则、持仓成本和预算保留。独立 ETF 测试服务
> `scripts/shared_etf_service.py` 已运行，100 股 510300 的模拟柜台成交完成对账，ETF 现金
> 499559.87 元，Policy 现金 500000 元；ETF 当日可卖为 0。**R5 尚未接入。**
> 不要用旧入口绕过共享账本，也不要复用此模拟账本切换真实资金账户。
> 最新结果、仍待验证的跨日/卖出场景和服务恢复方式见
> [10-12 接入记录](docs/verification-log.md#shared-account-enforced-20261012)。

> **09-11 15:06 收盘验证**：14:59—15:05连续27轮，行情与三只policy收盘基准一致，
> 持仓1000/900/100股不变，无新增委托或告警；10项隔离边界测试通过。
> qmt_gate本轮调用14个业务HTTP接口及WS；发现资产字段差额-240/-260元、未来日历返回不完整，
> 均未结案，不能宣称全部接口验收完成。[详细证据与限制](docs/verification-log.md)。

> **09-11 14:21 最新验证**：用户开启policy新三标的后，首仓3张委托/4条成交均完成并对账一致。
> 300468.SZ 1000股、600875.SH 900股（两笔成交）、603259.SH 100股；观测无重复/新增告警。
> [现场首仓观察证据](docs/test-evidence/2026-09-11-live-probe-observation.json)，不代表其他柜台场景已全部验收。

> **09-11 14:08 最新状态**：policy新增300468.SZ/600875.SH/603259.SH（各10万元）后已再次重启，
> 工作PID19668，三只行情预热/订阅完成、策略心跳正常、pending0；均保持Stop，qmt_gate未重启。

> **09-11 14:03 更新**：用户手动卖出并删除policy原两只股票后，policy引擎已重启，工作PID61320。
> 活跃标的配置为空，无在途任务，qmt_gate仍connected=true；本次没有重启或改动qmt_gate。
> 新增标的后需再次重启policy再Start，以加载新配置。

> **09-10 修复轮完成**：R1–R19 已在源码修复；policy **326 个功能用例全通过**，
> 另5项旧规则差异保留；gate **168项全通过**。旧数据库只读副本恢复数量/成本一致。
> **19:01 已核对加载成功**：gate、policy引擎及监控后端均已逐个重启，新代码已加载。
> 连接/心跳正常，两只仍Stop，旧快照待对账保护保留。先前批量命令被拒并不代表所有重启均被禁止。
> [最新修复、验证和加载状态](docs/verification-log.md#policy-migration-fixes-20260910)。

> **09-10 第二轮（11:18）**：方案按 22 个场景族整理，新增 75 项已执行。
> policy 当前 **252 项：214 通过、33 个功能失败、5 个规则核对失败**；qmt_gate
> 156 项通过。含 6 条20日合成生命周期；未改生产源码/运行账户。
> [最新方案、结果与剩余工作](docs/verification-log.md#policy-migration-round2-plan)。

> **2026-09-10 新回归**：qmt_gate 156 项通过；policy 扩展到 177 项，155 通过、
> 17 个功能失败、5 个规则核对失败。真实只读行情及独立首仓数量检查 3 轮通过。
> 详见 [连续场景回归及待修复项](docs/verification-log.md#policy-migration-regression-20260910)。
> 这是新增测试后的现状，下文 09-09 的验收数目和“生产可用”属于当时的覆盖范围。
> **线上状态补充**：09-10 09:30 两只 policy 标的因缺昨日收盘基准被 `rollover_guard`
> 自动 Stop；服务仍运行。本轮未重新开启，细节见上述记录末节。

写给接手继续调试的人。**先读这一份，再按指针去读细的。**
最后更新 2026-09-08 收盘后，对应分支 `feat/bigqmt-migration`。

## 一句话背景

MiniQMT 的 `xtquant` 在 **2026-09-18 之后不可用**。qmt_gate 的后端因此从
「直连 MiniQMT 的 xtquant」换成了「经 Redis RPC 调用大 QMT 内置 Python 里的
`xtquant_big_convert` 桥接策略」。

**对外的 HTTP / SDK 契约刻意保持不变** —— 这是整个迁移的硬约束，改动全部压在
qmt_gate 内部。下游 `D:\src\policy` 的 engine 和策略一行没改。

## 先读哪几份

| 文件 | 是什么 |
|---|---|
| **`docs/verification-log.md`** | **权威记录**。未解决问题（分 P0/P1/P2）、已解决问题 + 提交号、每个场景标「线上验过 / 只有单测 / 做不到 / 没测」的覆盖清单 |
| `docs/api/reference.md` | 桥与 MiniQMT 的**语义差异**（不是 bug，是接口本身就不一样）。取历史数据的三条规矩在这里 |
| `../policy/HANDOFF.md` | 下游那半边 —— **剩余测试工作的大头在那边的策略层**，接口层验过但没护栏 |
| `../xtquant_big_convert/HANDOFF.md` | 桥本身，以及上游有哪些更新值得同步 |

**新发现的问题请追加到 `docs/verification-log.md`**，不要再另起一份。这份
HANDOFF 只是入口。

## 本轮改了哪些代码，为什么

只列**代码**改动；纯文档提交略过。每条的详细复现和实测数据在
`docs/verification-log.md` 的「已解决」表里。

| 提交 | 文件 | 改了什么 / 为什么 |
|---|---|---|
| `9384526` | `services/qmt_handler.py` | **重连失败会漏掉一个 trader**。原来只有 `else` 分支 `stop()`，而桥真死时 `connect()` 抛的是异常，走的是不 stop 的 `except`。实测断线 42 分钟漏了 278 个 trader，桥恢复后**每条委托/成交事件被推 279 遍**。改成 `finally` 里统一收，新增分支不会再漏 |
| `a6e2b53` | `services/qmt_handler.py`, `sdk.py` | 历史行情三个坑：① 分钟线光给 `count` 只取得到今天（`1m count=500` 实测回 241 根＝当天全部）且看不出被截断 → `_query_start_for()` 替调用方折算起点；② 认不出的周期（`7m`/`1s`/`abc`/空串）**静默退化成日线** → `_validate_period()` 直接报错；③ `fill_data=True` 会在标的还不存在的日子上编 K 线（跨上市日时 O=H=L=C=**0**，算收益率会除零）→ `_warn_if_placeholder_bars()` 出声告警 |
| `69f4b53` | `core/config.py` | **仓库根目录不在 `sys.path` 上时，Redis 凭据静默读不到**。凭据在根目录的 `bigqmt_signal_trader_client_config.py`（gitignore 掉的私有文件），按模块名 import。读不到就无密码连 Redis，回 `NOAUTH`，而服务照常启动、进重连循环、`/health` 报 `connected:false`，**日志只字不提真正原因**。`python -m uvicorn` 恰好能用而 `uv run qmt-bridge`（也就是仓库自带的 `run.ps1 start`）恰好不能。现在 config.py 自己补 path，`qmt_handler` 启动时再确认一次并打明确的 ERROR |
| `a179f2e` | `routers/api.py` | 撤单失败一律 404 `not found or cannot be cancelled`，把「委托还挂着」混进「查无此单」。现在撤后回查：404（真没这单）/ 409 带 `still_working`（还在盘上）分开 |
| `117ec65` | `routers/api.py` | **`status 55`（部成）被报成 `not_cancelled` + `confirmed:true`**。55 是「成了一部分、剩下的还在盘上」，报成「确定失败、已了结」会让调用方重发 —— 那是重复下单。48/49/50 同样。现在四分支：`cancelled` / `not_cancelled` / `pending_cancel` / `unknown` |

新增测试：`tests/test_market_window_contract.py`（21）、`tests/test_production_contract.py`（23）。

## 测试到哪了（2026-09-09 收盘）

**qmt_gate 这一层可以认为达到了生产可用**，但那句话有边界，见下一节。

| 轮次 | 项数 | 验的是什么 |
|---|---|---|
| 全端点扫描 | **78** | 17 个端点的正常路径 · 参数校验 · 不存在资源 · 行情边界 · 并发压测 · 下单校验层 |
| WebSocket 补测 | **6** | 连接 · 多订阅者 · 断开重连 · 制造真实委托验推送 |
| 生产级验收 | **57** | 字段契约 · 跨端点对账 · 8 类证券 · 54 组参数 · 读的稳定性 · SDK 层 · 韧性 |
| 单元测试 | **153** | `pytest tests/ -q`，离线，不需要 QMT |

**当天 141 项实测检查（78+6+57），0 失败。**

几个值得知道的数：

- **并发**：桥是单线程 RPC，但 10 并发 × 60 次 0 失败，p50 ~100ms；
  持续 30 秒 4 并发跑了 **1261 次 0 失败**，压完 `/health` 仍 `connected: true`
- **跨端点对账全平**：`assets.market_value` 精确等于 positions 之和（差 0.00）；
  每笔委托的 `traded_volume` 等于其成交记录之和；成交金额逐笔等于 量×价
- **韧性**：SQL 注入形状 / 路径穿越形状 / Unicode 控制字符 / 2000 字符超长参数
  / 负数 count —— 全部有正常 HTTP 响应，没打挂服务

复现脚本在会话 scratchpad（未入库）：`qmt_gate_full.py`（78 项）、
`qmt_gate_prod.py`（57 项）、`ws_event_test.py`。要复现按
`docs/verification-log.md` 的场景表重写即可。

## 「17 个端点全可用」的三条边界

这句话是真的，但单独说出来会误导：

1. **`/sectors` 只能给 13 个写死的板块名** —— 枚举不到终端的真实板块表，
   自建板块永远列不出来。**但 `/sector_stocks` 是真数据**（沪深A股 5218 只）
2. **`/market_data/batch` 一次 300 只会 504** —— 实测 100 只一批稳定。
   桥是单线程，批量越大越容易撞 API 总超时
3. **接口全通不等于下游没问题** —— 同一天下午，qmt_gate 每个接口都健康，
   而 policy 的前复权把预算撑破了 2.7%。策略逻辑在 policy 里，这边测满分也发现不了

## 还没解决的

完整清单在 `docs/verification-log.md#未解决`，这里只提最要紧的三条。

### P0-1 下单会被柜台拆成几十笔，而 `place_order` 只回一个 id ⚠️ 等决策

大 QMT 按 **1,000,000 股**一笔拆单。实测一次调用产生 38 笔委托
（30 笔废单 + 8 笔挂单冻结 814 万现金），返回值只有一个。**调用方撤掉自己拿到的
那个 id 就以为平了，其余 N-1 笔还挂着并占着资金。**

不是只有极端量才碰得到：1.163 元的标的，120 万元仓位就是 103 万股，已经过线。

**2026-09-09 实测边界**：全市场 A 股最低 0.770 元、ETF 最低 0.337 元，而
「20 万元 = 100 万股」的临界单价是 **0.20 元** —— **全市场 0 只**标的低于它。
所以单笔 20 万以内的账户碰不到。**但 policy 不是按固定金额下单的**
（预算×25% 起步 + 网格加仓），预算配大了会超。

三个修法**等用户决策**，别自己挑：
1. 提交后按 `order_remark` 回查当日委托，多于一笔就全部返回（依赖调用方发唯一
   remark，policy 已保证）。给 `OrderResponse` 加**可选**字段，不破坏 SDK 契约。
2. 超过 100 万股直接拒绝，逼调用方自己切片。
3. 至少先打一条 WARNING。

### P0-2 全链路没有任何交易时段校验

15:02 下的单照样被受理，拿到正常 order_id 和 `order_status=50`，与真正在挂的
委托**无法区分**。qmt_gate 和 policy 都没有 session 检查。

### P0-3 柜台不校验价格越界（模拟账号）

买价挂到现价 3 倍、卖价挂 3 折都被接受。好消息是**成交在盘口价**，所以小数点
错位的后果是「意外的市价成交」而不是血亏。实盘账号是否同样不拦，**未验证**。

### 其余（P1/P2 摘要）

- 收盘集合竞价窗口里 `cancelable_only=true` 与 `DELETE` 互相矛盾 —— QMT 自身两个
  接口不一致，桥这层修不了，只做到了让失败原因可分辨
- 不存在的证券代码下单返回 500，该是 4xx（不危险：下单 `attempts=1`，永不重试）
- `total_asset ≠ cash + market_value`，固定差 14,233.79 —— **两个值各自可信，别互推**
- 港股整体不可用，需实盘账号验证。且 qmt_gate 只暴露一个账户，
  `BIGQMT_ACCOUNT_TYPE_MAP` 按 `account_id` 解析类型，**同一 account_id 表达不了
  两种类型** —— 港股通正是这种用法
- 部分成交（status 55/53）在模拟账号上**做不出来**，四次探测都是全成或零成交。
  只有单测覆盖
- 真实断线（桥进程挂掉）没测过，有搞挂用户 QMT 策略的风险
- 桥上确实拿不到的：`/sectors` 只能给 13 个写死的常用板块名（**但 `/sector_stocks`
  是真数据**）；`get_market_data()` 恒空表，行情一律走 `get_market_data_ex()`。
  `/financial` 和 `/subscribe/whole_quote` 已于 2026-09-08 删除
- **`total_asset ≠ cash + market_value` 那个固定差已查清** —— 是债券的应计利息。
  2026-09-09 卖掉两只债券 ETF 和一只可转债后，同一个检查测出来是 **0.00**。
  持有债券类资产时两者必然对不上，各自可信

## 怎么跑起来

```powershell
cd D:\src\qmt_gate
.\run.ps1 start          # 127.0.0.1:8001
curl 127.0.0.1:8001/health
```

`/health` 回 `{"status":"ok","connected":true,...}` 才算通。`connected:false` 且
`stale_seconds` 一直涨 = **大 QMT 里的桥策略停了**（见下），不是 qmt_gate 的问题。

依赖两个不在 git 里的东西：

- **Redis**：跑在 WSL Ubuntu-24.04，systemd 托管，`bind 127.0.0.1`
- **桥策略**：必须在大 QMT 终端里以**运行模式=实盘**手工跑起来。
  详见 `../xtquant_big_convert/HANDOFF.md`

## 怎么跑测试

```powershell
.venv\Scripts\python.exe -m pytest tests\ -q     # 2026-09-09: 153 passed
```

全部是离线的契约测试，不需要 QMT 或 Redis。

**每次同步上游 `xtquant_big_convert` 之后都应该跑一遍**，另外把
`docs/verification-log.md` 里那几轮实测（78 / 6 / 57 项）也重跑 ——
桥的行为变了，这边的假设就可能不成立。

## 交接给下一个人的几条

1. **SDK 契约要保持稳定** —— 这是用户定的硬约束。要加字段就加**可选**字段。
2. **不要相信「指令被受理」等于「事情办成了」**。这个仓库里已经因此改过两处
   （撤单状态、下单失败判据）。凡是回 `result_code=0` 的地方都要回查真实状态。
3. **修掉事件重复只是止血**。重复事件流过的地方，凡是做累加的都要回头核对 ——
   上一次是下游策略的持仓账本被累加成真实值的 280 倍，而快照机制会把一次瞬时
   故障**固化成永久状态**。细节见 `docs/verification-log.md` 里那一节。
4. 桥的行为有不少是**实测出来的、不是文档写的**。改之前先看
   `docs/api/reference.md`，那里每条都注明了是怎么测出来的。
5. 上游 `xtquant_big_convert` 更新很快，其中几个已修的问题正是本仓库绕过去的。
   见 `../xtquant_big_convert/HANDOFF.md`。**升级由用户决定，别自己动。**
