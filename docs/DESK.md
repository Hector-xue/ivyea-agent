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
ivyea node scripts --report
ivyea node scripts --script 编号
ivyea node scripts --script 编号 --approve
ivyea node scripts --script 编号 --revision 1
```

快捷栏用 Ctrl+Shift+Space 叫出，默认演练。外部客户端以 stdio 启动 `ivyea node mcp`，默认同样是演练，显式加 `--mode background` 才允许写入。`desk_read` 和 `desk_find` 返回一次性的观察编号，`desk_act`、`desk_check` 和 `desk_ocr` 消耗它。`desk_replay` 只用已确认剧本。

首次成功的操作保存在本机 `desk-scripts` 目录的版本化 JSON 里。编号由应用和参数化目标生成。确认前核对动作、选项及参数，必要时填每一步的 `expect`（页面应出现的文字）。录制内容可能包含业务字段，请保护本地账户；不要编辑已启用的版本。ASIN、独立数字、引号内的词组可以在同一句目标里替换。遇到不明确的参数不会保存为通用剧本。审批和密码等限制在每次重放时生效。

### 查看和修改剧本

`ivyea node scripts --report` 会输出本机 HTML 文件的位置。浏览器打开它可以查看编号、应用、目标、当前版本、最近异常、重放成功率和平均耗时。每次运行命令重新生成。目标可能含业务数据，请保存在本机。节点向工作台的数据员上报汇总数量，检查文件不会打开站点。重放成功只表示已执行完步骤，实际结果还要核对。

需要修改时，用 `ivyea node scripts --script 编号` 查看版本。只复制所选版本的 `steps` 数组，保存到本机 UTF-8 编码的 `steps.json`。例如，给已录制的查询按钮补一个预期结果，实际名称、控件类型和结果文字以自己的页面为准。

```json
[
  {"verb":"click","name":"查询","role":"button","value":"","expect":"查询结果"}
]
```

```powershell
ivyea node scripts --script 编号 --steps-file .\steps.json
ivyea node scripts --script 编号
```

第一条命令只保存草稿。核对第二条命令输出的实际版本号和所有步骤，再用 `ivyea node scripts --script 编号 --revision 版本号` 启用该版本或回退。`--approve` 始终选择最新版本。步骤最多 200 条，执行时还受本机设置的步数限制。发现文件格式异常时查看本机 `desk-scripts` 目录，修复前不要重新派发可能产生外部操作的任务。

## 真机验收

运行 `ivyea node bench --asin 你的十位ASIN`，按每次确认提示恢复相同起始页。对照任务为领星查广告、广告控制台停在提交前、卖家后台读编辑页。跑分禁用截图和接管，不批准提交。每项由人核对结果，记录六段耗时（毫秒）、模型调用和截图次数，文件位于本地配置目录 `desk-bench-时间.json`。跳过和未确认不计成功。可选安装 `cua-driver` 与 `freefall` 进行能力检查，缺失不影响原生驱动。

另行在测试窗口检查锁屏和最小化时是否停止、切换标签后旧动作是否作废、填表后值是否保留、手动打断和双 Esc 是否有效。测试环境缺少真实 Windows 窗口时只验证协议及模拟控件，不能据此判断目标浏览器兼容性。

## 可选的只读网页查询

默认没有授权。优先使用卖家精灵开放接口或 Helium 10 官方 MCP。先核对 [卖家精灵](https://www.sellersprite.com/en/help/terms) 与 [Helium 10](https://www.helium10.com/terms-and-conditions/) 的使用约定。购买网页套餐本身不能证明允许自动访问。未获得网站许可时请保持关闭。

取得许可后，在已配对的 Windows 电脑上安装 `.[desk,member]` 和稳定版 Edge 或 Chrome。每种站点、工具各登记一次。例子使用美国站和 Edge。

```powershell
ivyea node member --app sellersprite --site US --lookup asin --limit 10
ivyea node member --app sellersprite --site US --lookup keyword --limit 10
ivyea node member --app helium10 --site US --lookup asin --limit 10
```

1. 依提示输入 `ALLOW`。在独立的浏览器窗口自行登录，打开已选对站点、带一个明确查询框和按钮的工具页，只留此标签。回车核实后输入 `SAVE`。需要 Chrome 时加 `--browser chrome`。切换浏览器后需重新登记该来源的工具。当天本机额度由该来源最后一次登记设定。
2. 启动 `ivyea node run`。在 IvyeaOps「系统配置 → 市场数据 → 按需查询与会员通道」绑定电脑、设置服务器上限并确认。一次只查一个商品或关键词。查询会打开专用窗口，请保持电脑解锁。限制按 UTC 日分别在服务器与本机计数，失败也占一次派发。
3. 专用浏览器的登录状态留在本机 `IVYEA_HOME/member` 对应目录。保护此目录，勿共享或同步。服务器收到已登记的站点、类别和字段结果。出现验证码、登录失效、账号警告或来源不明时停止，在电脑上手动核对。暂停后需要重新授权并重新查询。
4. 如在登记时显式追加 `--suggest-mapping`，仅在查询结果列名不匹配时允许本机配置的模型接收筛选后的列名，建议映射。先用 `ivyea node member --app sellersprite --approve` 逐个核对字段和单位，输入 `APPROVE` 后才更新本机版本。旧查询不会重试。没有列名或工具页本身变更时需重新登记。
5. 关闭工作台授权会取消在途查询。`ivyea node member --app sellersprite --disable` 清除本机登记。可把名称换为 `helium10`。这两项操作均不会清除浏览器登录状态，需要退出时请先在专用窗口中手动登出。

当前仅用离线站点样本和真实 Chrome 验证浏览器逻辑。不同会员套餐、地区、工具布局和登录流程仍需在获准的电脑上检查。见 [ADR-0048](decisions/0048-member-browser.md)。
