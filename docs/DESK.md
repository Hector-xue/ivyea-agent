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

如果只想查卖家精灵、Helium 10 或领星的一条商品，使用这里的只读模式。它仅接收已登记的网页查询与本机允许的连通测试。工作台服务器保存查到的数据，网站登录留在 Windows 的专用浏览器。已有领星自建接口时，可直接在工作台「本机数据仓 → 接入来源 → 领星自建 API」配置，跳过电脑节点。

网页访问默认关闭。购买会员不代表有权自动访问。请先确认网站和账号所有者授权范围，查阅[卖家精灵使用约定](https://www.sellersprite.com/v3/knowledge/article/terms)与 [Helium 10 使用条款](https://www.helium10.com/terms-and-conditions/)。遇验证码、账号警告或页面变化，先让人核实。禁止把网站密码、浏览器 Cookie 或验证码粘到节点或工作台。

### 有配套 Windows 包

在普通 Windows 用户桌面安装 64 位 Python 3.12（包含 py 启动器）以及 Edge 或 Chrome。完整解压到新的可写目录，双击「数据仓助手.cmd」。首次依次选下面四项。

1. **安装网页查询组件**。助手检查本目录中 wheel 与 SHA256SUMS.txt 是否相符，创建独立的 `.venv`，联网安装依赖。请从可信渠道取得完整包。
2. **配对工作台**。管理员在「系统配置 → 电脑节点」添加电脑。输入工作台的 HTTPS 根地址，例如 `https://ops.example.com`，按提示粘贴该电脑的令牌，输入时屏幕不显示字符。验证成功后节点把令牌存入 Windows 凭据管理器。助手在 `.venv` 只记住工作台地址。
3. **登记网页**。选来源、站点、查询类型、每日上限和已安装的浏览器。获得许可后输入 `ALLOW`。在新窗口自行登录，选好站点和工具，只留一个标签。回到助手按回车。领星还要填店铺全名。核对工具与账号后输入 `SAVE`。每种站点和查询类型各登记一次，领星还要按店铺分别登记。切换浏览器会重置该来源的登记，最后一次设置的上限适用于该来源全部登记。
4. **启动节点（只读）**。保持窗口运行和桌面解锁。回到工作台「全部工具 → 运营 → 本机数据仓 → 接入来源」刷新，选来源和这台电脑，设上限，确认权限后点「开启此来源」。要从看板、市场调研、打法推荐按需查单条，再勾选允许这些页面唤起电脑。只在数据仓查，保持此项关闭即可。

以后通常只需选 4。选 6 可查看本机状态。新增登记前按 Ctrl+C 退出节点，登记后再启动。选 5 并输入 `OFF` 可删除一个网站的本机登记。还要在工作台关闭该来源。两边都不会注销网站账号，需要注销请在专用浏览器手动退出。电脑转交他人前，请另行吊销电脑令牌。

### 从源码或已有节点使用

在源码目录中用虚拟环境的 Python 安装 `".[desk,member]"`，在包目录中由助手选 1 安装。以下用 `ivyea` 代表 `.\.venv\Scripts\ivyea.exe`，把地址换为自己的。登记命令只运行实际需要的几行，使用 Chrome 时加 `--browser chrome`。

```powershell
ivyea node pair --member-only --server https://ops.example.com
ivyea node member --app sellersprite --site US --lookup asin --limit 10
ivyea node member --app sellersprite --site US --lookup keyword --limit 10
ivyea node member --app helium10 --site US --lookup keyword --limit 10
ivyea node member --app lingxing --site US --lookup asin --limit 10
ivyea node status --member-only
ivyea node run --member-only --server https://ops.example.com
```

### 怎么确认查对了

- 先去工作台「使用说明」试离线演示。实际查询在「查数据」里选已登记的来源和站点，填一个十位 ASIN 或一个完整关键词。点「按需查一次」。在结果里核对来源、站点和采集时间，重复查询应显示「已复用」。电脑离线时，授权仍有效的记录可以继续用。
- 工具页必须显示站点、一个明确的查询框和查询按钮。领星使用 Listing 列表，按 ASIN 搜索。保持店铺、ASIN、MSKU 与 FBA 可售、近 30 天销量或售价中的至少一项可见。同一店铺有多条匹配时会停止。可查看[领星商品列表说明](https://www.lingxing.com/help/article/listing1)。
- 服务端和电脑各自按 UTC 日计数，单个来源各允许设置 1 至 40 次，哪边先达到上限就停。派发尝试即可能计数。遇到登录失效、锁屏、站点或数据无法核实，先解决原因，再登记并恢复授权。任务不会自动重试。
- 电脑在 `IVYEA_HOME/member` 下为每家保留独立目录。不要同步或分享该目录。心跳只上报来源、类别和站点等能力，不含店铺名单。领星只从可见表格提取请求所指的那一条，与请求对象一起交回工作台。
- 仅卖家精灵和 Helium 10 可显式加 `--suggest-mapping`，在字段变化时把筛选后的列名交给本机配置的模型。先用 `ivyea node member --app sellersprite --approve` 逐项核实列名和单位，输入 `APPROVE` 才更新映射。无可用列名或工具页变化时需重新登记。
- 如需刊登，先结束只读节点，再用单独允许领星填表的常规节点与工作台的刊登流程。核对店铺、商品、页面与提交内容。只读模式无法上传。

已用真实 Chrome 和离线样本检查查询路径。实际站点的套餐、界面及 Windows 控件兼容性需要在获准的电脑上核对。见 [ADR-0048](decisions/0048-member-browser.md) 和 [ADR-0050](decisions/0050-warehouse-read-only.md)。
