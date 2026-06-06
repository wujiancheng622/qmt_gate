# VM 无头模式验证与运行前置条件

- 结论：QMT不支持真正无头运行。必须启动并登录MiniQMT客户端后，`xtquant`的行情与交易API才可用。
- 验证方法：在虚拟机运行脚本`scripts/vm_headless_validate.py`，于未登录与已登录两种状态分别执行并对比结果。

## 验证步骤
- 未登录状态执行：`python scripts/vm_headless_validate.py`
- 记录输出字段：`xtdata_ok`、`xttrader_connect_code`、`errors`
- 启动MiniQMT并登录为“独立/极简模式”，再次执行脚本对比结果

## 预期结果
- 未登录：`xttrader_connect_code`非0或报错，`errors`包含连接失败信息
- 已登录：`xttrader_connect_code`为0，`xtdata_ok`为true

## 运行前置条件清单
- 已安装`xtquant`且版本与MiniQMT兼容
- MiniQMT客户端处于已登录状态并保持会话
- 网络与进程保活满足长时间运行需求
