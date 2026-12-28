[![IvyeaAgent](docs/brand/cover.webp)](https://agent.ivyea.com/?lang=en)

[中文](README.md) · **English**　 [Quick start](#quick-start) · [Terminal tour](https://agent.ivyea.com/?lang=en#preview) · [CLI guide](https://agent.ivyea.com/docs.html?lang=en) · [v1.17.1](https://github.com/Hector-xue/ivyea-agent/releases/tag/v1.17.1)

# IvyeaAgent

**A self-hosted command-line agent for Amazon sellers and developers.** Diagnose ad spend, generate reports and ask a model to check the evidence with tools. Stream the same workflow into your own application.

[MIT](LICENSE) · Windows, macOS and Linux · Python 3.9+ · Analyze a local report without a model or seller account

![Two search terms cost 51 in total and returned no attributed orders](docs/demo/agent-2.webp)

[Four sample rows](docs/demo/agent-1.webp) · [Generated files](docs/demo/agent-3.webp)　Excerpts from a v1.17.1 terminal session with synthetic data. CLI reports are in Chinese.

## Quick start

With pipx installed, use the wheel from GitHub Releases. [IvyeaOps](https://ivyea.com/ops/?lang=en) already bundles the agent.

```bash
pipx install "https://github.com/Hector-xue/ivyea-agent/releases/download/v1.17.1/ivyea_agent-1.17.1-py3-none-any.whl"
ivyea --version
```

Expect `ivyea-agent 1.17.1`. See [installation options](https://agent.ivyea.com/install.html?lang=en) for Bash, PowerShell and source installs. Review scripts before running them. They can install missing tools or fall back to Git if the wheel is unavailable. For offline installation, check the [bundle](https://github.com/Hector-xue/ivyea-agent/releases/latest) for wheels matching your OS, architecture and Python. Extract it fully before running `bash install.sh` or `.\install.ps1`. You can also [build a matching bundle](docs/agent-reference.md#快速开始) on a connected machine.

**Try an ad review.** The account is beating its 30% ACoS target. Which queries still need attention? Save the [synthetic sample](docs/demo/report.csv) as `report.csv` in an empty directory or use the snippet below.

<details>
<summary>Create report.csv in Bash</summary>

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

1. **Find the outliers.** The report shows 88 clicks, 9 orders, 115.80 in spend and 470.00 in attributed sales. Overall ACoS is 24.6%. But 34 clicks on `packing list` and `boxes` cost 51.00 without an attributed order.
2. **Check the evidence.** Open `review/` for Markdown reports, CSV details, exceptions and a JSON summary. The rules flag two terms for observation or review and recommend zero negatives. Check the attribution window, query intent and brand terms before acting.
3. **Preview changes.** The dry run suggests raising the bid on `packing cubes`. The current bid is missing, so the action is skipped. These commands make no changes to ads.

## Bring a model into the next review

Run `ivyea onboard` to select a provider and credentials. Choose a local Ollama endpoint or a remote service. Tool calling, vision and reasoning controls depend on the model. In `ivyea chat`, ask the agent to read the report, search knowledge cards and make the case for and against excluding a term. Available tools depend on your permissions.

```bash
ivyea skill search 否词
ivyea chat -p "What fields should I verify before reviewing ad spend?" --output-format stream-json
```

The first command searches for skills about negative keywords. The second requires a model and streams one JSON event per line, including progress and tool results. Register recurring tasks with `ivyea schedule set` and use your OS scheduler to invoke `ivyea schedule run-due`. Verify recipients before enabling notifications.

### Integrate with your application

Start a service on an unused port. From another terminal, check `GET /health` and `GET /v1/manifest`. Use `POST /v1/chat/stream` for server-sent events.

```bash
ivyea serve --host 127.0.0.1 --port 8765
```

- The [service](ivyea_agent/service.py) binds to loopback by default. Remote binding requires `--allow-remote` and an API token. Restrict network access. Windows nodes and the warehouse helper need separate [installation and pairing](docs/DESK.md).
- The [MCP client](ivyea_agent/mcp_client.py) connects to HTTP, SSE and stdio servers. Run `ivyea mcp serve` to expose read-only tools, knowledge cards and skill prompts to other clients. Even read-only queries can disclose local memory.
- The [agent loop](ivyea_agent/agent_loop.py) coordinates [providers](ivyea_agent/providers/) and [tools](ivyea_agent/agent_tools.py). Package repeatable workflows as skills in `~/.ivyea/skills/<domain>/<name>/`. See the [extended command reference in Chinese](docs/agent-reference.md).

## Before using live data

Settings, credentials, sessions, knowledge and memory default to `~/.ivyea/`. Set `IVYEA_HOME` for a separate profile. Back it up before upgrading. Remote models, embedding providers, APIs, MCP servers and notification channels can receive text, data or tool arguments and incur charges. Trusted MCP servers can bypass confirmation. Review `ivyea policy show`, filesystem access and inherited environment variables.

Lingxing OpenAPI requires separate authorization. Ad writes are disabled by default. Live actions require enabling writes, passing `--execute` and meeting permission and review requirements. MCP writes require an explicit `writeActions` mapping. Execution and rollback can affect live bids and budgets. See [review and rollback](docs/agent-reference.md#广告巡检与复核) and [deployment](docs/部署指南.md) in Chinese.

## Development

From a clone in a fresh Python virtual environment, run the following commands. Include versions, steps to reproduce and redacted output in [issues](https://github.com/Hector-xue/ivyea-agent/issues).

```bash
python -m pip install -e ".[dev]"
python -m pytest -m "not slow"
python -m ruff check .
```

[Contributing](AGENTS.md) · [Architecture decisions](docs/decisions/) · [Roadmap](docs/IvyeaAgent产品化路线图.md) · [Changelog](CHANGELOG.md) · [MIT](LICENSE) © 2026 Hector

[IvyeaOps workspace](https://github.com/Hector-xue/IvyeaOps) · [Ivyea Note and MCP](https://note.ivyea.com/?lang=en) · [Ivyea suite](https://ivyea.com/?lang=en)

<details>
<summary>WeChat community and optional support</summary>

Join the Ivyea community (Ivyea 的精神股东们) on WeChat. If the invitation expires, check the official account for a new code.

<img src="docs/assets/wechat-group-qr.png" width="194" alt="WeChat group invitation" />
<img src="docs/assets/wechat-official-account-qr.jpg" width="165" alt="Official Ivyea WeChat account" />

[Star the repository](https://github.com/Hector-xue/ivyea-agent/stargazers) or buy the author a coffee via WeChat Pay.

<img src="docs/assets/wechat-pay-qr.png" width="175" alt="Optional contribution via WeChat Pay" />

</details>
