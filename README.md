[![IvyeaAgent · 面向亚马逊运营的终端智能体](docs/brand/cover.png)](https://agent.ivyea.com/)

# IvyeaAgent

**在终端里读广告报告，给出可复查的建议，把同一套工具接进自己的工作台。** 运营人员可以先用一份 CSV 做本地诊断。开发者可以通过命令行、流式事件、本机 HTTP 服务或 MCP，把知识、技能和工具接入已有流程。

[产品官网](https://agent.ivyea.com/) · [安装指南](https://agent.ivyea.com/install.html) · [命令手册](docs/使用与操作文档.md) · [正式下载](https://github.com/Hector-xue/ivyea-agent/releases/latest) · [MIT](LICENSE)

当前文档按 **v1.17.1** 示例维护。支持 Windows、macOS、Linux，要求 Python 3.9+。配套的 [IvyeaOps](https://ivyea.com/ops/) 正式安装包已包含 Agent，使用工作台通常无需再单独安装。

## 先看一次运行结果

假设你在复盘旅行收纳袋的搜索词。账户整体 ACoS 低于目标，哪些词仍需要单独检查？

```bash
ivyea diagnose report.csv --target-acos 0.30
```

下表摘自正式版处理[下方合成 CSV](#复现这个例子)的实际输出。两条搜索词合计花费 51.00，报告期间没有归因订单。

| 搜索词 | 点击 | 花费 | CPC |
| --- | --- | --- | --- |
| packing list | 22 | 33.00 | 1.50 |
| boxes | 12 | 18.00 | 1.50 |

同一份报表里还有两条已转化的词。

| 搜索词 | 订单 | 花费 | 销售 | ACOS | CVR |
| --- | --- | --- | --- | --- | --- |
| packing cubes | 5 | 36.00 | 250.00 | 14.4% | 16.7% |
| mesh packing bags | 4 | 28.80 | 220.00 | 13.1% | 16.7% |

整份报告的 ACoS 为 115.80 ÷ 470.00 ≈ 24.6%。先查归因窗口和商品相关性，再决定是否降低竞价或否定搜索词。上表中的 51.00 是已发生的花费，实际能节省多少仍需验证。

## 快速开始

在已安装 pipx 的电脑上，直接安装 [GitHub Release](https://github.com/Hector-xue/ivyea-agent/releases/tag/v1.17.1) 提供的 wheel。

```bash
pipx install "https://github.com/Hector-xue/ivyea-agent/releases/download/v1.17.1/ivyea_agent-1.17.1-py3-none-any.whl"
ivyea --version
ivyea self doctor
```

<details>
<summary>没有 pipx，使用 Bash 或 Windows PowerShell 脚本</summary>

先查看 [Bash 脚本](scripts/install.sh) 或 [PowerShell 脚本](scripts/install.ps1)。脚本可能安装缺少的工具或替换旧版本，在线安装优先使用发布的 wheel，下载失败时可能回退到 Git 源码。请在空目录下运行并核对安装结果。

**Linux / macOS**

```bash
curl -fsSL https://raw.githubusercontent.com/Hector-xue/ivyea-agent/v1.17.1/scripts/install.sh | IVYEA_VERSION=v1.17.1 bash
```

**Windows PowerShell**

```powershell
$env:IVYEA_VERSION="v1.17.1"
(Invoke-WebRequest -UseBasicParsing https://raw.githubusercontent.com/Hector-xue/ivyea-agent/v1.17.1/scripts/install.ps1).Content | Invoke-Expression
```

安装完成后重新打开终端。找不到命令时用 `pipx list` 检查安装路径。`IVYEA_AUTO_INSTALL=0` 可限制脚本自动补齐环境。`IVYEA_REF` 指定 Git 引用，`IVYEA_LOCAL` 指定本机源码，`IVYEA_WHEELHOUSE` 指定离线依赖目录。使用已批准的镜像时设置 `PIP_INDEX_URL`。访问私有仓库时按需设置 `GITHUB_TOKEN`，避免把令牌写入脚本。

</details>

<details>
<summary>从源码安装或打包内网版本</summary>

```bash
git clone --branch v1.17.1 --depth 1 https://github.com/Hector-xue/ivyea-agent.git
cd ivyea-agent
pipx install .
```

发布页另有离线压缩包。先核对依赖与目标系统、架构及 Python 版本是否匹配。需要自行制作时，在与目标环境匹配的联网机器上，准备好 Python 构建环境，在仓库根目录运行以下命令。

```bash
python -m pip install build
python scripts/build_offline_bundle.py
```

将 `dist/offline/` 中的压缩包交给目标机，完整解压，检查 `wheelhouse/`，再运行 `bash install.sh` 或 Windows 下的 `.\install.ps1`。内网部署、离线依赖、平台要求和升级方式见[部署指南](docs/部署指南.md)。

</details>

### 复现这个例子

把以下四行合成数据连同表头保存成 UTF-8 编码的 `report.csv`。所有金额均按同一币种设置。

```csv
Date,Brand,ASIN,Campaign Name,Ad Group Name,Targeting,Match Type,Customer Search Term,Impressions,Clicks,Spend,Orders,Sales
2026-04-12,Demo,B0DEMO0001,SP Carry,Travel,packing cubes,exact,packing cubes,1200,30,36.00,5,250.00
2026-04-13,Demo,B0DEMO0001,SP Carry,Travel,packing bags,phrase,mesh packing bags,1500,24,28.80,4,220.00
2026-04-14,Demo,B0DEMO0001,SP Carry,Travel,pack,broad,packing list,900,22,33.00,0,0.00
2026-04-15,Demo,B0DEMO0001,SP Carry,Travel,pack,broad,boxes,500,12,18.00,0,0.00
```

在文件所在目录运行下面两条命令。先做账户诊断，再生成搜索词分析报告、明细和异常清单。这个示例无需连接店铺或模型，巡检产物保存在当前目录下的 `review/`。

```bash
ivyea diagnose report.csv --target-acos 0.30
ivyea patrol report.csv --site US --no-llm --output-dir ./review
```

想请模型解释报告时，运行 `ivyea onboard` 选择模型和认证方式，确认材料可以发送给该服务，再用 `ivyea chat` 发起对话。接入领星和建立长期指令是可选项。

## 选择使用方式

| 场景 | 入口 | 结果 |
| --- | --- | --- |
| 单次排查 | `ivyea diagnose`、`ivyea patrol` | 检查花费、转化、异常与候选建议 |
| 对话分析 | `ivyea chat` | 按需查知识卡、使用 Skill、调用已授权的工具 |
| 接入脚本 | `ivyea chat -p` | 返回最终文本或逐行 JSON 事件 |
| 集成工作台 | `ivyea serve` | 提供本地 HTTP 接口、会话与 SSE 流 |
| 给其他智能体提供工具 | `ivyea mcp serve` | 通过 stdio 暴露只读工具、知识卡和 Skill 提示 |

[广告巡检](#广告巡检与复核) · [模型](#模型与对话) · [知识与技能](#知识库与-skills) · [MCP](#mcp-互操作) · [记忆](#记忆与检索) · [自动化](#程序化运行) · [服务](#嵌入-ivyeaops) · [配置](#配置与安全)

## 广告巡检与复核

本机 CSV / XLSX 由规则引擎处理，可选模型复核。领星 OpenAPI 按店铺读取广告报表。其他服务可通过 MCP 的 `dataSource` 配置映射。三条路径各有自己的数据范围和授权要求。

```bash
ivyea patrol report.xlsx --asin B0DEMO0001 --site US --no-llm
ivyea apply ./review --protected "brand,core"
ivyea audit list
```

`apply` 默认预览。检查保护词、品牌词、历史否决和冷却期等限制，复核商品、活动、匹配方式、竞价与预算。汇总前还应确认日期、币种、广告归因窗口和销售范围。

<details>
<summary>配置领星、MCP 来源和影子模式</summary>

将示例 SID `12345`、服务器名 `catalog` 和 ASIN 换成自己的值。在线请求可能消耗额度。

```bash
ivyea lingxing setup
ivyea lingxing probe
ivyea lingxing sellers
ivyea patrol --from-lingxing --sid 12345 --days 30
ivyea patrol --from-mcp catalog --asin B0DEMO0001 --days 30 --no-llm
```

`ivyea shadow on` 启用影子模式。用 `ivyea shadow report --sid 12345` 结合后续表现检查哪些词依然零转化、哪些词后来出了订单。回测用于估计潜在影响。

</details>

<details>
<summary>人工审批、写入范围和撤销</summary>

- 领星写入开关默认关闭。先用 `ivyea lingxing operate status` 核对状态。需要真实调整时，退出影子模式，在复核范围内通过 `ivyea lingxing operate on` 开启总开关，默认有效 120 分钟。领星巡检还需显式添加 `--execute` 才进入执行路径。保留逐条人工确认，结束后用 `ivyea lingxing operate off` 关停。
- 支持的领星动作包括新增否定关键词、调整 SP 关键词竞价或广告活动预算。单次数字调整受 20% 幅度上限约束。程序先取快照，按规则检查并记录审计信息。
- MCP 的 `apply` 执行需配置 `writeActions`，指定 `--from-mcp` 和 `--execute`。不同服务可执行的动作取决于其工具及映射。
- `ivyea audit rollback ID` 用于可撤销的记录。先核对 ID、原状态和当前值。归档新增否词、还原预算或竞价都可能真实影响广告。

</details>

<details>
<summary>检查商品页面、评价、报价和图片</summary>

```bash
ivyea listing audit --title "Travel Packing Cubes" --bullets "Mesh panels" --search-terms "packing cubes" --rating 4.2 --review-count 18
ivyea review audit --reviews "Zipper stuck" --price 39.99 --competitor-price 29.99
ivyea offer audit --price 39.99 --margin-rate 0.30 --inventory-days 9 --spend 100 --sales 200
ivyea competitor audit --own-terms "packing cubes" --search-terms "mesh bags" --category-terms "travel"
ivyea image local ./listing-images
ivyea image audit ./listing-images --prompt
ivyea weekly review
```

图片示例需要先准备 `listing-images/` 目录。`image vision` 默认生成请求预览，显式使用 `--call` 才调用外部模型。

</details>

## 模型与对话

在 `ivyea config` 中选择站点、目标 ACoS 和模型。可选 DeepSeek、OpenAI 兼容端点、Claude、Gemini、Ollama 本地端点及其他适配器。是否支持订阅登录、工具调用、视觉或推理档位，取决于服务商、账号与模型。

```bash
ivyea model providers
ivyea model doctor
ivyea model auth
ivyea chat
```

在会话里输入 `/help` 查看命令。`/model` 切换模型，`/think` 调整推理深度，`/critique` 复核回答，`/compact` 整理上下文。可用 `Ctrl+C` 中断当前轮次。`NO_COLOR=1` 关闭颜色，`IVYEA_BOXED_INPUT=0` 使用单行输入。

<details>
<summary>切换模型、授权与继续长任务</summary>

`ivyea model` 打开交互选择器，也可以用 `ivyea model deepseek:deepseek-chat` 指定模型。通义千问、Kimi、智谱、豆包、MiniMax、OpenRouter、xAI、AWS Bedrock、GitHub Copilot 和 OpenAI Codex 等接入方式见[模型注册表](ivyea_agent/models.py)。按实际可用的接入方式选择一项。

```bash
ivyea model auth anthropic-oauth --login
ivyea model auth openai-codex --device-code
ivyea model auth google-gemini-cli --login
```

登录会与相应提供方通信。`--probe` 会进行真实请求。可在配置中查看备用模型设置。普通对话默认的工具步骤预算为 200，可按需要调整 `chat_max_tool_steps`，目标模式另计。

```bash
ivyea task create --title "检查报表字段" --step "核对列名" --step "复算指标"
```

把创建时返回的任务编号填入 `ivyea chat --task-id ID`。用 `ivyea task resume ID` 恢复任务，`ivyea chat --resume` 续接最近的会话。

</details>

## 知识库与 Skills

知识卡用来追溯依据，Skill 用来复用步骤。内置搜索词优化、否词误伤防护、Listing 转化诊断和复盘等方法。自定义技能可以放在 `~/.ivyea/skills/<domain>/<name>/`，使用 `SKILL.md` 和 `skill.json` 描述。

```bash
ivyea skill list
ivyea skill search 否词
ivyea skill show amazon.search_term_optimizer
ivyea knowledge audit
ivyea knowledge conflicts
ivyea knowledge freshness
```

<details>
<summary>创建技能、审核知识、导入证据与广告分析</summary>

以下命令按需单独使用。将示例文件、记录 ID、知识卡 ID 换成自己的值。`--confirm` 可能写入本地知识库，执行前请先检查变更。

```bash
ivyea skill create general.review --title "复盘" --trigger review --tool gitops --body "先汇总变化，再列未决问题"
ivyea knowledge sources
ivyea knowledge watchlist
ivyea knowledge official-sources
ivyea knowledge sync --force
ivyea knowledge changes
ivyea knowledge review EVENT_ID --decision approved --confirm
ivyea knowledge review-history EVENT_ID
ivyea knowledge versions user.playbook
ivyea knowledge rollback user.playbook --id VERSION_ID --confirm
ivyea knowledge governance
ivyea knowledge coverage
ivyea knowledge quality
ivyea knowledge plan ./note.md --id user.playbook
ivyea knowledge apply ./note.md --id user.playbook --confirm
```

只导入有权使用的材料。公开来源同步后可查看变更队列。登录后资料先按授权范围导出并脱敏。仓库的 [examples](docs/examples/) 提供结构样例，使用前先核对归因定义等占位项。

```bash
ivyea knowledge evidence-schema
ivyea knowledge evidence-plan docs/examples/knowledge-evidence.json
ivyea knowledge evidence-apply ./evidence.json --confirm
ivyea knowledge ads-capabilities
ivyea knowledge ads-analyze docs/examples/amazon-ads-report.json
ivyea knowledge ads-analyze docs/examples/amazon-traffic-experiment.json
```

分析 CTR、CPC、CVR、ACoS 与 ROAS 时，先确认报表类型、销售范围和分母。流量实验还应检查变更隔离和混杂因素。参见 [Amazon 专业知识库方案](docs/Amazon专业知识库推进方案.md)。

</details>

## MCP 互操作

作为客户端，连接已核实的 HTTP、SSE 或 stdio 服务，查看可用工具、模板与映射。下例中的 `catalog` 是占位服务名，工具调用的参数以服务端定义为准。

```bash
ivyea mcp add
ivyea mcp list
ivyea mcp doctor
ivyea mcp tools catalog
ivyea mcp validate catalog
```

用 `ivyea mcp call catalog lookup --args '{"asin":"B0DEMO0001"}'` 调用示例工具前，请确认名称、参数与权限。`trusted` 设置可能影响审批行为。旧版 stdio 服务可能继承环境变量，运行 `ivyea mcp env catalog --secure` 收紧，按需用 `--pass` 放行。hook 也需要核对环境变量设置。

反向接入时，让其他 MCP 客户端启动以下进程。它提供只读工具、知识卡资源与 Skill 提示。只向有权读取这些资料的客户端开放。

```json
{
  "mcpServers": {
    "ivyea": {
      "command": "ivyea",
      "args": ["mcp", "serve"]
    }
  }
}
```

## 记忆与检索

核心指令、分类 Markdown 和记忆数据库分层存储。可核实记忆的来源、有效期、适用范围及历史版本，确认待定推断，固定重要规则。词法与向量检索可以配合使用。内置 bge-small-zh 的 ONNX 量化模型，可在本机生成向量。

```bash
ivyea memory list
ivyea memory search "预算"
ivyea retrieval embeddings
ivyea retrieval index
ivyea retrieval search "高点击 零单"
```

<details>
<summary>记忆维护与向量后端</summary>

以下命令中 `NAME` 代表一条记忆的名称。`reflect` 可能需要模型。`pin`、`confirm` 和 `reindex` 会改变本地状态。

```bash
ivyea memory show NAME
ivyea memory history NAME
ivyea memory why NAME
ivyea memory pending
ivyea memory confirm NAME
ivyea memory decay
ivyea memory pin NAME
ivyea memory reflect
ivyea memory embed
ivyea memory eval --compare
ivyea memory reindex
```

向量后端可选 `builtin`、`sparse`、`sentence-transformers` 或 `api`。远程向量服务会接收相应文本，请先检查资料范围和费用。

```bash
ivyea retrieval embeddings --backend sparse
ivyea retrieval embeddings --backend builtin
ivyea retrieval sync
```

完整本地模型需额外安装 `sentence-transformers`，例如 `pipx inject ivyea-agent "sentence-transformers>=3.0"`，再配置 `--model-path`。远程后端可通过 `--api-base`、`--api-model` 和 `--api-key-env` 指定地址、模型和环境变量名。

</details>

## 程序化运行

用一次性调用把分析接进脚本。`--output-format stream-json` 逐行输出 NDJSON 事件，方便展示进度与工具结果。支持的模型可用 `--effort low|medium|high` 选择本轮推理强度。

```bash
ivyea chat -p "列出复盘广告前应核对的数据字段" --output-format stream-json
ivyea chat -p "检查这份复盘计划的遗漏" --effort high
ivyea weekly review --output weekly.md
ivyea alert check
```

`--permission-mode policy` 会按 `policy.json` 进行权限判断。定时任务通过 `ivyea schedule set weekly-review weekly --every-hours 168` 登记，用操作系统计划程序定时调用 `ivyea schedule run-due`。知识质量检查可选 `knowledge_quality`，公开来源同步使用 `knowledge_sync`。发送通知前先配置通道和接收人。

## 嵌入 IvyeaOps

独立集成时，在空闲端口启动本地服务。从另一个终端检查 `http://127.0.0.1:8765/health` 和 `/v1/manifest`。

```bash
ivyea serve --host 127.0.0.1 --port 8765
```

服务提供会话、知识检索、Skill、长任务、工作区能力及 SSE 对话接口。默认绑定回环地址。远程监听需要 `--allow-remote` 和 API 令牌，请在受控网络中配置访问保护。Windows 节点和本机数据仓助手另需安装对应组件并配对，见[节点指南](docs/DESK.md)。

## 架构与开发

`ivyea_agent/cli.py` 分派命令，`agent_loop.py` 编排对话，`providers/` 对接模型，`agent_tools.py` 注册工具。广告场景由 `patrol.py`、`rule_engine.py` 与 `review.py` 分工。MCP 客户端和只读服务端分别见 `mcp_client.py` 与 `mcp_server.py`。

<details>
<summary>项目分析、代码修改和开发环境</summary>

| 任务 | 入口与子命令 |
| --- | --- |
| 理解项目 | `ivyea workspace` 的 `index`、`search`、`map`、`graph`、`explain` |
| 编制计划 | `ivyea code` 的 `plan`、`context`、`bundle`、`brief` |
| 修改与检查 | `ivyea patch validate`、`ivyea patch apply`、`ivyea code test`、`ivyea code repair` |
| 复核变更 | `ivyea gitops status`、`ivyea gitops diff`、`ivyea code review` |

对话可调用代码搜索、只读子任务和补丁工具。`verify_before_done` 控制完成前自检。执行文件写入和命令前请检查范围，保留人工复核。

在克隆的仓库根目录启动虚拟环境，然后安装开发依赖。

```bash
python -m pip install -e ".[dev]"
python -m pytest -m "not slow"
python -m ruff check .
```

更多依赖选项见 [pyproject.toml](pyproject.toml)，包括 `desk`、`member`、`feishu`、`anthropic` 和 `semantic`。

</details>

## 配置与安全

默认数据目录为 `~/.ivyea/`，可通过 `IVYEA_HOME` 指定。妥善保存凭据、会话、记忆与备份。远程模型、数据源和通知服务可能接收相应材料并使用额度。

```text
~/.ivyea/
├── .env、settings.json、auth.json      模型、设置和认证信息
├── mcp.json、policy.json              工具与权限策略
├── USER.md、AGENTS.md                 长期指令
├── memory/、memory.db、MEMORY.md      记忆与索引
└── knowledge/、skills/                用户知识和技能
```

- 使用 `ivyea policy show` 检查目录和命令策略。`ivyea policy explain-command "git status"` 可解释命令风险。终端工具的时限、输出截断及系统资源限制无法替代访问控制。
- 用 `ivyea self status` 查看安装方式，升级前先备份。`ivyea self upgrade` 和 `ivyea self uninstall` 默认预览，核对目标后再决定是否执行。
- **开发预览**　未发布候选正在验证 MCP stdio 参数检查与失败反馈、知识卡更新后旧内容过滤，以及领星利润按店铺范围核查。以上变化未包含在 v1.17.1 正式包中。

## 贡献与反馈

先阅读[协作规范](AGENTS.md)、[架构决策](docs/decisions/)与[版本记录](CHANGELOG.md)。欢迎通过 [Issues](https://github.com/Hector-xue/ivyea-agent/issues) 提供复现步骤、运行环境和脱敏后的输出，或提交带验证说明的 PR。

[Ivyea 产品门户](https://ivyea.com/) · [IvyeaOps 工作台](https://github.com/Hector-xue/IvyeaOps) · [产品路线图](docs/IvyeaAgent产品化路线图.md) · [MIT 许可证](LICENSE) © 2026 Hector

<details>
<summary>社区、公众号与支持项目</summary>

微信交流群「Ivyea 的精神股东们」用于交流运营经验、反馈问题与改进建议。群码过期时请通过公众号获取新码。

<img src="docs/assets/wechat-group-qr.png" alt="Ivyea 微信交流群" width="210" />
<img src="docs/assets/wechat-official-account-qr.jpg" alt="Ivyea 公众号" width="180" />

可以通过 [GitHub Star](https://github.com/Hector-xue/ivyea-agent/stargazers) 或请作者喝杯咖啡支持项目。

<img src="docs/assets/wechat-pay-qr.png" alt="微信收款码" width="210" />

</details>
