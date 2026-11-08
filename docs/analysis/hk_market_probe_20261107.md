# 港股与港股通行情排查（2026-11-07）

本轮只使用本机文件、终端、8002市场HTTP和8002对应的现有受控管道。没有调用账户/持仓/订单接口，没有报撤单、改交易开关、部署或重启。界面只检查了模拟QMT中正在运行的策略，随后用户接管电脑，停止全部界面操作。

## 结论与当前边界

1. 原始422产生于HTTP路由的`_check_market_args`，不是QMT行情或权限错误。两只证券的instrument、tick、market_data和batch均已分别复现422。
2. 底层`get_instrument`识别`03968.HK`及`00939.HK`；终端“沪港通”“深港通”名单也使用这些五位`.HK`代码。未尝试盲目补零或替换交易通道后缀。
3. 又实测到核心第二层限制：`get_ticks`报`ValueError: bounded explicit securities required`；签名`prepare_history`报`ValueError: invalid history security`。两者都在原生行情调用之前被核心验证拒绝。
4. 两只证券现有日线、分钟线纯读取都为空；六年和十年各0行，实际首末日期均不存在。**这只能证明本轮该受控链路尚未读到数据，不能解释为终端没有权限、只保存一年或服务器无长期历史。**
5. 已修复工作区HTTP规则、核心构建模板的行情规则及板块提示。运行服务仍为旧规则；离线测试与现有服务基线验证分开记录。未生成或安装带真实密钥的新核心。

## 实际运行链路

- 8002监听进程PID 53484，启动于2026-11-05 11:25:49（北京时间），Python 3.13；相关工作区路由/provider/handler文件的修改时间早于其启动时间。`.venv`的editable路径指向`D:\src\qmt_gate\src`。
- `/openapi.json`只暴露市场/财务只读接口及health，与`main.py`市场角色路由集合一致。
- `/health`：role=market、backend=core、connected=true、client_bridge_version=server_bridge_version=0.3.71、bridge_version_match=true、write_ready=false。
- `runtime/service/market.env`指定SDK目录`data/upstream_0.3.71/src`；`qmt_handler._build_service`选择CoreProvider，provider使用受控本地named pipe。
- 同一管道`get_deployment_info`：bridge_family=`qmt-gate-core-pipe-v1`，core_protocol=1，version=0.3.71，source_commit=`07642cd67612c81f5e4501085a66bb362066a6ea`，QMT内Python 3.12.10，目录为`D:\国金QMT交易端模拟`，native_sdk_enabled=false、business_in_qmt=false。
- 模拟QMT界面策略日志显示`QMT_RO_PIPE_DEMO`正在处理ping。其`python/QMT_RO_PIPE_DEMO.py`是终端加密文件，不能直接作为明文Python对照。上述部署元数据、实际接口行为和文件/启动时间共同支持链路定位，**没有做进程内存源码转储，不能宣称与某个仓库底稿逐字一致**。`core/QMT_CORE_BASE_071_settle15.py`仅是底稿线索。

## 证券资料与板块

| 请求代码 | ExchangeID / InstrumentID | 名称 | 上市日期 | TradingDay | PreClose |
|---|---|---|---|---|---|
| 03968.HK | HK / 03968 | 招商银行 | 20060922 | 20261106 | 54.35 |
| 00939.HK | HK / 00939 | 建设银行 | 20051027 | 20261106 | 10.48 |

这两个资料查询分别耗时0.051秒、0.030秒，未触发下载。PreClose是证券资料字段，不能作为最新快照可读或实时行情权限已具备的证据。

`GET /api/v1/sector_stocks?sector_name=沪港通`及`深港通`均HTTP 200、698个代码，均包含这两个五位`.HK`代码；耗时0.291/0.404秒。管道返回与HTTP一致。名单是终端当前名单，不是历史纳入/剔除记录，也不构成账户可交易证明。

`/sectors`原实现只返回`CoreProvider._CoreMarketData.KNOWN_SECTORS`，并非终端全量枚举。原预设没有沪港通/深港通，因此此前按“港/HK”筛选为空没有权限判别价值。本轮仅向提示名单补入已实测成功的两个名称；`港股`和`银行(SW港股通)`直接查询为空，不推断具体原因。

对这两只证券，普通港股资料和港股通成分里的行情身份均为`.HK`；没有证据要求改用`.HGT/.SGT`或切换行情数据源。不同交易通道、行情订阅、历史下载的权限是否另行授权仍未核实；本轮不查询交易权限。上游代码识别某后缀，不等于本终端可用该后缀。

## HTTP复现与底层历史读取

两只代码在以下入口分别实测：

| 入口 | 参数摘要 | 当前运行响应 |
|---|---|---|
| GET /api/v1/instrument | stock_code=03968.HK或00939.HK | 422，invalid stock code (expected 600036.SH style) |
| GET /api/v1/tick | 同上 | 同一422 |
| GET /api/v1/market_data | period=1d,count=2,download=false,fill_data=false | 同一422 |
| POST /api/v1/market_data/batch | stock_list=[单只HK],period=1d,count=2,download=false,fill_data=false | 同一422 |

耗时0.013—0.062秒。该阶段不会进入provider或QMT。

绕过HTTP正则后，使用已有PipeControl、single_call_sender和固定0.3.71传输，只调用明确列出的市场方法。所有历史读取均`count=-1,dividend_type=none,fill_data=false,subscribe=false`，未调用自动修复或历史准备。原始wire JSON落盘后用同版SDK还原DataFrame，记录数量及首末实际索引。

| 周期 / 请求窗口（含端点） | 03968.HK行数 | 00939.HK行数 | 首末实际时间 | 耗时（招行/建行） |
|---|---:|---:|---|---|
| 1d，20261009—20261106，近月约20交易日 | 0 | 0 | 均无 | 0.194 / 0.156秒 |
| 1d，20251107—20261106，约一年 | 0 | 0 | 均无 | 0.134 / 0.191秒 |
| 1d，20201107—20261106，六年 | 0 | 0 | 均无 | 0.163 / 0.145秒 |
| 1d，20161107—20261106，十年 | 0 | 0 | 均无 | 0.182 / 0.159秒 |
| 1m，20261030—20261106，近期一周 | 0 | 0 | 均无 | 0.191 / 0.187秒 |

这些请求均RPC `ok=true,error="",server_error=""`，返回空DataFrame；RPC不是HTTP，不能表述为“港股历史HTTP 200”。另一次03968.HK近月读取0.175秒，扩展一年窗口20251007—20261106也为0行，原始记录全部保留。

随后仅尝试两只证券各一个近月日线窗口、一个近周分钟窗口的签名`prepare_history`：全部返回`ok=false,error="ValueError: invalid history security"`，耗时约0.098—0.101秒。**请求了准备，但没有越过验证进入`down_history_data`。**记录中旧字段`history_preparation=true`表示发起准备尝试，不表示下载已执行或成功。没有对港股发起全市场下载或六年/十年准备。

最新快照：两只证券`get_ticks`均0.095—0.107秒返回核心参数拒绝；本轮没有取得原生快照，更不能判断是否实时、延迟或无权限。

因此当前不能给出“港股日线可覆盖N年/分钟可覆盖N个月”的终端能力上限。需要先经允许的原生单只窗口准备，再重读并核对实际端点。A股600036.SH原有2429根十年日线证据只适用于那只证券及该周期。

## 修改与测试

- `src/qmt_bridge/app/routers/api.py`：市场角色接受原有六位SH/SZ/BJ和已验证五位HK；改为ASCII数字、完整匹配，继续拒绝非法长度、整市场符号、Unicode数字、尾随换行及未经验证的通道别名；保留未来日期检查。
- `scripts/build_qmt_core.py`：仅扩大行情快照/订阅与签名历史准备的代码形状，原有六位SH/SZ加五位HK；单只准备、日期窗口、周期、签名、100只快照上限和bar资源限制保留。现金下单仍仅SH/SZ，不增加港股交易能力。原有BJ快照/准备限制不在本轮修改范围。
- `src/qmt_bridge/core_provider.py`：板块提示加入已在当前终端实测的沪港通、深港通。provider不补零、不把HK改成交易通道，历史结果不补齐。
- `tests/test_hk_market_contract.py`：真实FastAPI路由经stub验证单只、批量、准备参数保持原样、非法输入在provider前拒绝、资源预算保留；用provider测试替身核对HK结果键及fill_data/subscribe语义。
- `tests/test_qmt_core_builder.py`：实际生成并隔离加载嵌入核心，验证HK快照及签名准备到达伪原生函数、无效代码/越界窗口/无签名继续拒绝、HK下单仍被拒绝。没有向运行QMT执行这些离线报单测试。
- 首轮六个定向测试文件197项通过；补板块提示后相关140项复测通过；补两只HK的1m准备断言后6项生成核心测试再次通过。
- `scripts/query_smoke.py 127.0.0.1:8002`：现有服务30/30通过。它含A股单只窗口准备；仅验证旧服务基线，不能证明新HK规则已部署。
- `scripts/query_stress.py 127.0.0.1:8002`：现有服务12/12通过；沪深300十年日线716,096行、0失败（170.1秒）；240次混合查询/12线程均200；A股1m两个长窗口45,549/58,465行；财务压力时tick p95=117ms、health最大31ms。既有脚本含沪深300批量读取/自动准备、单只A股长分钟窗口及本地财务压力；没有全市场历史下载，不用于推断HK覆盖。

## 下一步与AH研究缺口

两处校验缺陷已能确定；本地港股缓存尚未读到数据，但数据准备被自建核心拦住，权限/服务器历史范围的归因必须保留未知。终端原生单只下载若能成功，可在不重启核心的情况下继续验证；已请求用户协助近月单只窗口，尚待结果。

用户随后提供下载截图：状态行`01563.HK…272/6770`，而`HK_03968`位于“补充指定品种”栏，实际启动了批量列表。已立即请用户暂停，并通过“选择品种”限定单只。用户随后确认该次下载发生在实盘终端，准备转到模拟终端下载，因此该截图不能视为8002对应模拟终端已经完成准备的证据。已再次要求模拟端仅选03968.HK，先准备20261009—20261106日线。10:56:25—26再次纯读取两只证券近月日线，仍各0行；这不是对实盘终端下载完成状态的判断。本轮自动诊断脚本没有发起港股全市场历史下载。

若部署源码修复，需要重载8002；核心修复还需要用户更新QMT策略并按现有核心要求做干净会话重启，会中断共享核心的8001/8002及相关策略消费者。只重启8002不足以修复核心的快照和准备限制。未经具体协调不执行任何部署或重启。

AH回测还缺独立核实的两地交易日、汇率、币种及单位、公司行为/复权与分红口径、历史配对及纳入退出关系。现有日历HTTP只接受SH/SZ。当前板块名单不是历史配对表；证券资料中的上市日期不能补出行情历史；Tushare限频/权限问题不是QMT能力证据。

本地原始证据：`data/hk_probe_20261107/records.jsonl`，逐次bar wire JSON、`probe.py`、`offline-tests.log`、`offline-followup.log`、`query-smoke.log`、`query-stress.log`。只保存去凭据的结果和参数，不保存管道身份或控制密钥。

## Tushare替代源核对（用户转向后，11:03北京时间）

用户表示手工下载似乎均失败，要求先查Tushare；未将该描述升级为已独立核实的QMT权限结论。本轮不继续要求其操作QMT界面。

使用本机现有官方配置及研究适配器相同的IPv4/TLS/SNI路径，向`https://api.tushare.pro`发请求，每种接口仅一次，不自动重试，不使用第三方代理。仅基础资料及市场数据，未触碰QMT交易服务。

| 接口 | 实际请求摘要 | HTTP / 业务结果 |
|---|---|---|
| hk_basic | ts_code=03968.HK | HTTP 200，code=0，1行，上市日期20060922 |
| hk_daily | 03968.HK，20161107—20261106 | HTTP 200，code=40203，`频率超限(5次/天)` |
| hk_daily_adj | 03968.HK，20261026—20261106 | HTTP 200，code=40203，无接口访问权限 |
| hk_adjfactor | 同上 | HTTP 200，code=40203，无接口访问权限 |
| hk_mins | 03968.HK，1min，2026-11-06 11:25—12:00 | HTTP 200，code=40203，无接口访问权限 |

已有AH研究缓存中仅查到一份普通港股日线样本：00939.HK，5行，20261026—20261030；没有该研究的六年/十年日线缓存。因此可以确认Tushare曾实际提供这只股票的日线，当前十年请求则被每日额度阻断，不能宣称十年数据已经取得。11月7日早先另有1次/分钟限频记录；此次为5次/天，等待一分钟不能解决此次拒绝。

官方说明：[普通日线](https://tushare.pro/document/2?doc_id=192)单次5000行，按日期获取历史，需“港股历史日线”权限；[复权行情](https://tushare.pro/document/2?doc_id=339)与[复权因子](https://tushare.pro/document/2?doc_id=401)同样指向该权限申请项。复权行情说明因子历史可能动态刷新，仍需保存研究使用的实际版本。[分钟行情](https://tushare.pro/document/2?doc_id=304)注明最早2011-01-03、1/5/15/30/60分钟、每次8000行，需另开“港股历史分钟”。这些是服务文档范围，不是当前令牌已经拥有的能力，亦不能保证任意证券全区间无缺失。

当前结论：Tushare作为数据源提供港股资料及长期行情接口；现有令牌可读基础资料，但普通日线日额度已超限、复权和分钟权限未开通，尚不足以采集完整AH研究输入。没有购买或更改任何授权。原始请求摘要及业务错误保存于`data/hk_probe_20261107/tushare_records.jsonl`，单次调用脚本为同目录`tushare_probe.py`。
