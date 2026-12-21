# Windows 电脑节点

电脑应已登录用户桌面，并已在允许的网页打开目标标签。电脑不对外开端口。建议先在测试店铺演练。

## 从当前源码安装

在 Windows 的 IvyeaAgent 源码目录打开 PowerShell。建议使用单独虚拟环境，避免影响已有安装。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python -m pip install ".[desk]"
.\.venv\Scripts\ivyea node status
```

下文用 `ivyea` 代表上述程序。已安装包含 node 命令的 wheel 时，使用 `pipx inject ivyea-agent "uiautomation>=2.0.20,<3" "keyring>=24" "Pillow>=11.2.1"` 补依赖。旧版没有这个命令，需先更新。不要在管理员桌面运行。

1. 工作台的「系统配置 → 电脑节点」添加一台电脑，复制只显示一次的令牌。
2. 在本机输入 `ivyea node pair --server https://ops.example.com`，按提示粘贴。工作台地址换成自己的。令牌不会写在命令历史中。
3. 运行 `ivyea node run --server https://ops.example.com`。可省略配对直接运行并临时输入。若需登录后自动连接，在 Windows 任务计划程序中选「仅当用户登录时运行」，程序填 ivyea.exe 的完整路径，参数只填 `node run --server https://ops.example.com`。
4. 在工作台先测连通，再读窗口，最后演练。长轮询时无任务属正常。选择「后台」后才会真的操作。已经尝试过写入的任务被打断后，请先检查页面，切勿直接重派。
5. 移除电脑会吊销令牌并取消未结束的任务。`ivyea node forget --server https://ops.example.com` 仅清理此电脑凭据。Ctrl+C 退出，双 Esc 急停。

## 允许范围与隐私

`ivyea node status` 列出本机可用的应用、驱动状态和匹配窗口的 handle。默认允许领星 ERP、卖家后台、亚马逊广告控制台及这些站点的紫鸟窗口。打开的网页必须有唯一可读的顶层文档。不要最小化目标窗口。紫鸟的实际进程名和控件支持需要实机确认。若只有一个自定义浏览器，明确写出它的可执行文件名和站点。`~/.ivyea/desk.json` 例子如下，出现的整个 apps 或 types 清单替换默认项。改完重启本机节点。

```json
{
  "apps": {"lingxing": {"label": "领星", "processes": ["msedge.exe"], "hosts": ["erp.lingxing.com"]}},
  "types": ["desk.ping", "desk.inspect", "desk.goal"],
  "max_steps": 20,
  "confirm_timeout": 120,
  "vision": false,
  "takeover": false
}
```

- 不发送密码框内容。允许页面上的其他文字可能含有经营数据，读窗口结果会回传工作台，目标规划时会送到本机所选模型。不要把令牌、密码或验证码写进目标。
- `vision` 开启后，规划器请求帮助时可在本机再次征得同意，对一个指定窗口做一次本地 OCR。原图不上传。识别文本不能充当点击坐标。
- `takeover` 开启后仍要本机确认，并保持窗口位于前台。后台方式不支持的动作会明确报错。关键动作会再次等待工作台和电脑上的同意，任一处拒绝或超时都停止。确认前请核对店铺、对象、金额及页面。
- 输入目的地默认按进程、HTTPS 域名和窗口识别，无法替你鉴别同一网站内部的每家店铺。不要在不可信网页、系统对话框、登录页或支付页运行。

## 本机、MCP 和剧本

```powershell
ivyea node local --app lingxing
ivyea node local --app lingxing --goal "查看当前页面"
ivyea node local --app lingxing --mode background --goal "查 B012345678 广告"
ivyea node bar
ivyea node scripts
ivyea node scripts --script 编号
ivyea node scripts --script 编号 --approve
ivyea node scripts --script 编号 --revision 1
```

快捷栏用 Ctrl+Shift+Space 叫出，默认演练。外部客户端以 stdio 启动 `ivyea node mcp`，默认同样是演练，显式加 `--mode background` 才允许写入。`desk_read` 和 `desk_find` 返回一次性的观察编号，`desk_act`、`desk_check` 和 `desk_ocr` 消耗它。`desk_replay` 只用已确认剧本。

首次成功的操作保存在本机 `desk-scripts` 目录的版本化 JSON 里。编号由应用和参数化目标生成。确认前核对动作、选项及参数，必要时填每一步的 `expect`（页面应出现的文字）。录制内容可能包含业务字段，请保护本地账户；不要编辑已启用的版本。ASIN、独立数字、引号内的词组可以在同一句目标里替换。遇到不明确的参数不会保存为通用剧本。审批和密码等限制在每次重放时生效。

## 真机验收

运行 `ivyea node bench --asin 你的十位ASIN`，按每次确认提示恢复相同起始页。对照任务为领星查广告、广告控制台停在提交前、卖家后台读编辑页。跑分禁用截图和接管，不批准提交。每项由人核对结果，记录六段耗时（毫秒）、模型调用和截图次数，文件位于本地配置目录 `desk-bench-时间.json`。跳过和未确认不计成功。可选安装 `cua-driver` 与 `freefall` 进行能力检查，缺失不影响原生驱动。

另行在测试窗口检查锁屏和最小化时是否停止、切换标签后旧动作是否作废、填表后值是否保留、手动打断和双 Esc 是否有效。测试环境缺少真实 Windows 窗口时只验证协议及模拟控件，不能据此判断目标浏览器兼容性。
