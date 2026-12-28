[![IvyeaAgent](docs/brand/cover.webp)](https://agent.ivyea.com/)

**中文** · [English](README_EN.md)　 [安装](#安装与试跑) · [终端演示](https://agent.ivyea.com/#preview) · [命令手册](docs/使用与操作文档.md) · [v1.17.1](https://github.com/Hector-xue/ivyea-agent/releases/tag/v1.17.1)

# IvyeaAgent

**给亚马逊运营人员和开发者的自托管命令行智能体。** 在终端诊断广告、生成巡检文件，或让模型调工具查证。通过流式事件和本机 API，把一套分析流程接进自己的工作台。

[MIT 开源](LICENSE) · Windows、macOS、Linux · Python 3.9+ · 本地报表分析无需模型或卖家账号

![正式版终端输出，packing list 和 boxes 合计花费 51，均无归因订单](docs/demo/agent-2.webp)

[输入的四条搜索词](docs/demo/agent-1.webp) · [巡检生成的文件](docs/demo/agent-3.webp)　v1.17.1 终端实录节选，使用合成数据。

## 安装与试跑

已安装 pipx 时，可直接安装 GitHub Release 的 wheel。使用 [IvyeaOps](https://ivyea.com/ops/) 正式安装包的用户通常已有配套 Agent。

```bash
pipx install "https://github.com/Hector-xue/ivyea-agent/releases/download/v1.17.1/ivyea_agent-1.17.1-py3-none-any.whl"
ivyea --version
```

应显示 `ivyea-agent 1.17.1`。没有 pipx 可看[安装指南](https://agent.ivyea.com/install.html)。[发行页](https://github.com/Hector-xue/ivyea-agent/releases/latest)另有离线包，安装前先确认操作系统、架构和 Python 与依赖轮子匹配。[脚本、源码与离线安装说明](docs/agent-reference.md)

**一次复盘。** 总体 ACoS 低于 30% 的目标，哪些词还值得检查？在空目录中保存[合成样本](docs/demo/report.csv)为 `report.csv`，也可展开下方示例直接创建。

<details>
<summary>用 Bash 创建示例 CSV</summary>

```bash
cat > report.csv <<'CSV'
Date,Brand,ASIN,Campaign Name,Ad Group Name,Targeting,Match Type,Customer Search Term,Impressions,Clicks,Spend,Orders,Sales
2026-04-12,Demo,B0DEMO0001,SP Carry,Travel,packing cubes,exact,packing cubes,1200,30,36.00,5,250.00
2026-04-13,Demo,B0DEMO0001,SP Carry,Travel,packing bags,phrase,mesh packing bags,1500,24,28.80,4,220.00
2026-04-14,Demo,B0DEMO0001,SP Carry,Travel,pack,broad,packing list,900,22,33.00,0,0.00
2026-04-15,Demo,B0DEMO0001,SP Carry,Travel,pack,broad,boxes,500,12,18.00,0,0.00
CSV
```

</details>

```bash
ivyea diagnose report.csv --target-acos 0.30
ivyea patrol report.csv --site US --no-llm --output-dir review
ivyea apply ./review --protected "brand,core"
```

- **定位异常。** 88 次点击带来 9 单，花费 115.80，广告销售额 470.00，ACoS 24.6%。但 `packing list` 和 `boxes` 的 34 次点击花去 51.00，报告期内均无归因订单。
- **检查依据。** `review/` 中有 Markdown 报告、CSV 明细、异常清单和 JSON 摘要。先看归因窗口、搜索意图和品牌词，再决定如何处理。巡检在这份样本里给出 **0 个否词候选** 和 **2 个待观察或人工复核项**。
- **预演调整。** `apply` 默认只预览。`packing cubes` 有提高竞价的建议，但样本缺少当前竞价，程序跳过执行。上述命令没有修改广告。

## 让 Agent 参与下一轮

先用 `ivyea onboard` 选择模型和认证方式。可选本机 Ollama 或远程服务。工具调用、视觉和推理深度取决于提供方及模型。进入 `ivyea chat` 后，可以请它读取报告、检索相关知识卡，再列出支持和反对否定某个词的证据。工具权限与会话策略会影响实际步骤。

```bash
ivyea skill search 否词
ivyea chat -p "列出复盘广告前应核对的数据字段" --output-format stream-json
```

第二条需要模型，按行返回 JSON 事件。脚本可以记录进度和工具结果。重复任务可用 `ivyea schedule set` 登记，由系统计划程序调用 `ivyea schedule run-due`。接入通知前先核对接收方。

### 嵌入工作台

在空闲端口启动服务，另开终端请求 `GET /health` 和 `GET /v1/manifest`。对话可用 `POST /v1/chat/stream` 接收 SSE。

```bash
ivyea serve --host 127.0.0.1 --port 8765
```

- [服务端](ivyea_agent/service.py)默认仅监听回环地址。远程监听另需 `--allow-remote` 和 API 令牌，部署时限制访问范围。Windows 节点和数据仓助手需另行[安装、配对](docs/DESK.md)。
- [MCP 客户端](ivyea_agent/mcp_client.py)可接入 HTTP、SSE 或 stdio 工具。用 `ivyea mcp serve` 可向其他客户端提供只读工具、知识卡和 Skill 提示。只读查询也可能暴露本地记忆。
- [对话循环](ivyea_agent/agent_loop.py)协调[模型适配器](ivyea_agent/providers/)与[工具](ivyea_agent/agent_tools.py)。把常用流程写成 Skill，用户技能放在 `~/.ivyea/skills/<domain>/<name>/`。详见[命令参考](docs/agent-reference.md)。

## 在接入真实业务之前

`~/.ivyea/` 默认保存配置、凭据、会话、记忆和知识库，可用 `IVYEA_HOME` 隔离。升级前请备份。远程模型、向量服务、第三方 API、MCP 和通知通道可能收到传入的文本、数据或工具参数并使用额度。信任某个 MCP 服务可能免去调用确认。核对 `ivyea policy show`、可读目录及子进程继承的环境变量。

领星 OpenAPI 需要单独授权。广告写入默认关闭。真实执行涉及写入开关、`--execute`、权限与复核。MCP 写入另需 `writeActions` 映射。执行与回滚均可能影响真实预算和竞价。[广告复核、影子模式和撤销](docs/agent-reference.md#广告巡检与复核) · [部署与升级](docs/部署指南.md)

## 参与开发

克隆仓库后，在独立 Python 虚拟环境中运行。请在 [Issues](https://github.com/Hector-xue/ivyea-agent/issues) 附上版本、复现步骤和脱敏输出。

```bash
python -m pip install -e ".[dev]"
python -m pytest -m "not slow"
python -m ruff check .
```

[贡献规范](AGENTS.md) · [架构决策](docs/decisions/) · [路线图](docs/IvyeaAgent产品化路线图.md) · [更新记录](CHANGELOG.md) · [MIT](LICENSE) © 2026 Hector

[IvyeaOps 运营工作台](https://github.com/Hector-xue/IvyeaOps) · [Ivyea Note 笔记与 MCP](https://note.ivyea.com/) · [Ivyea 全系列](https://ivyea.com/)

<details>
<summary>社区、公众号与支持项目</summary>

微信交流群「Ivyea 的精神股东们」用于交流运营经验、反馈问题与改进建议。群码过期时请通过公众号获取新码。

<img src="docs/assets/wechat-group-qr.png" alt="Ivyea 微信交流群" width="210" />
<img src="docs/assets/wechat-official-account-qr.jpg" alt="Ivyea 公众号" width="180" />

可以通过 [GitHub Star](https://github.com/Hector-xue/ivyea-agent/stargazers) 或请作者喝杯咖啡支持项目。

<img src="docs/assets/wechat-pay-qr.png" alt="微信收款码" width="210" />

</details>
