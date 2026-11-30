"""Model/provider catalog for `ivyea model`.

Hermes' useful pattern is a provider profile registry: auth type, endpoint,
fallback models, aliases, and live model discovery live with the provider
instead of being scattered through the CLI.  Ivyea keeps the implementation
lighter, but follows the same shape so adding providers no longer means
hard-coding one more special case in the picker.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Optional


PROVIDERS: list[dict[str, Any]] = [
    {
        "id": "openai",
        "label": "OpenAI API",
        "group": "国外 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://api.openai.com/v1",
        "key_env": "OPENAI_API_KEY",
        "signup_url": "https://platform.openai.com/api-keys",
        "models": ["gpt-4.1", "gpt-4o", "gpt-4o-mini"],
        "default_model": "gpt-4o",
        "status": "usable",
    },
    {
        "id": "anthropic",
        "label": "Anthropic Claude API",
        "group": "国外 API",
        "kind": "anthropic",
        "api_mode": "anthropic_messages",
        "auth_type": "api_key",
        "base": "https://api.anthropic.com",
        "models_url": "https://api.anthropic.com/v1/models",
        "key_env": "ANTHROPIC_API_KEY",
        "signup_url": "https://console.anthropic.com/settings/keys",
        "models": [
            "claude-opus-5-5",
            "claude-sonnet-5-5",
            "claude-haiku-5-5",
            "claude-fable-5-2",
            "claude-opus-4-8",
            "claude-sonnet-4-6",
            "claude-haiku-4-5",
        ],
        "default_model": "claude-sonnet-4-6",
        "status": "usable",
    },
    {
        "id": "gemini",
        "label": "Google Gemini API",
        "group": "国外 API",
        "kind": "native",
        "api_mode": "gemini_native",
        "auth_type": "api_key",
        "base": "https://generativelanguage.googleapis.com/v1beta",
        "key_env": "GEMINI_API_KEY",
        "signup_url": "https://aistudio.google.com/app/apikey",
        "models": ["gemini-3.1-pro-preview", "gemini-3-pro-preview", "gemini-3.5-flash", "gemini-2.5-pro"],
        "default_model": "gemini-3.1-pro-preview",
        "status": "usable",
        "note": "聊天主脑走 Gemini native generateContent；视觉命令也支持 Gemini 调用。",
    },
    {
        "id": "google-gemini-cli",
        "label": "Gemini Code Assist OAuth",
        "group": "OAuth / 订阅",
        "kind": "oauth",
        "api_mode": "gemini_code_assist",
        "auth_type": "oauth_external",
        "base": "cloudcode-pa://google",
        "key_env": "",
        "models": ["gemini-3.1-pro-preview", "gemini-3-pro-preview", "gemini-3-flash-preview"],
        "default_model": "gemini-3-pro-preview",
        "status": "usable",
        "note": "使用 Google OAuth token 调用 cloudcode-pa Code Assist；支持浏览器登录、手动粘贴模式、refresh token 和 project 保存。",
    },
    {
        "id": "openai-codex",
        "label": "OpenAI Codex OAuth",
        "group": "OAuth / 订阅",
        "kind": "oauth",
        "api_mode": "codex_responses",
        "auth_type": "oauth_external",
        "base": "https://chatgpt.com/backend-api/codex",
        "key_env": "",
        "models": ["gpt-5.5", "gpt-5.4", "gpt-5.4-mini", "gpt-5-codex"],
        "default_model": "gpt-5.5",
        "status": "usable",
        "note": "Codex OAuth device-code 登录后走 chatgpt.com/backend-api/codex Responses；支持 Responses streaming 和工具调用。",
    },
    {
        "id": "anthropic-oauth",
        "label": "Claude 订阅 OAuth",
        "group": "OAuth / 订阅",
        "kind": "anthropic",
        "api_mode": "anthropic_oauth",
        "auth_type": "oauth_external",
        "base": "https://api.anthropic.com",
        "key_env": "",
        "models": ["claude-opus-4-8", "claude-sonnet-4-6", "claude-haiku-4-5"],
        "default_model": "claude-sonnet-4-6",
        "status": "usable",
        "note": "用 Claude 订阅(Max/Pro) OAuth 登录跑主脑：ivyea model auth anthropic-oauth --login 后 --probe 验证。"
                "注意：为生态逆向、非官方，Anthropic 可能变更/限制；相关常量可用 IVYEA_ANTHROPIC_OAUTH_* 环境变量覆盖。",
    },
    {
        "id": "copilot",
        "label": "GitHub Copilot / GitHub Models",
        "group": "OAuth / 订阅",
        "kind": "oauth",
        "api_mode": "copilot_chat_completions",
        "auth_type": "copilot",
        "base": "https://api.githubcopilot.com",
        "key_env": "GITHUB_TOKEN",
        "models": ["gpt-4o", "gpt-4.1", "claude-sonnet-4-6", "gemini-3-pro-preview"],
        "default_model": "gpt-4o",
        "status": "usable",
        "note": "使用 GitHub token 换取短期 Copilot API token 后走 Copilot chat/completions；classic PAT(ghp_*) 不支持。",
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "group": "国内 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://api.deepseek.com",
        "key_env": "DEEPSEEK_API_KEY",
        "signup_url": "https://platform.deepseek.com/",
        "models": ["deepseek-flash", "deepseek-v4-pro", "deepseek-chat", "deepseek-reasoner", "deepseek-v4-flash"],
        "default_model": "deepseek-chat",
        "status": "usable",
    },
    {
        "id": "qwen",
        "label": "通义千问 / DashScope",
        "group": "国内 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "key_env": "DASHSCOPE_API_KEY",
        "models": ["qwen-max", "qwen-plus", "qwen3-coder-plus", "qwen3-coder-next"],
        "default_model": "qwen-max",
        "status": "usable",
    },
    {
        "id": "qwen-oauth",
        "label": "Qwen OAuth / Portal",
        "group": "OAuth / 订阅",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "oauth_external",
        "base": "https://portal.qwen.ai/v1",
        "key_env": "QWEN_API_KEY",
        "models": ["qwen3.7-max", "qwen3-coder-next", "qwen3-coder-plus"],
        "default_model": "qwen3.7-max",
        "status": "usable",
        "note": "可用 QWEN_API_KEY，或用 Qwen CLI 登录导入/手动 token 存本地 Bearer token；支持 refresh token 自动刷新。",
    },
    {
        # Kimi 会员的编程套餐。走 RFC 8628 设备码登录（见 oauth_auth.kimi_device_*），
        # 和 Qwen / Codex 是同一套流程。base 用 /coding/v1 —— 实测它同时接
        # /messages 和 /chat/completions 两种协议，这里按 OpenAI 兼容走。
        "id": "kimi-code",
        "label": "Kimi Code 订阅",
        "group": "OAuth / 订阅",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "oauth_external",
        "base": "https://api.kimi.com/coding/v1",
        "key_env": "",
        "models": ["kimi-k2.7-code", "kimi-k2.6", "kimi-k2-thinking"],
        "default_model": "kimi-k2.7-code",
        "status": "usable",
        "note": "用 Kimi 会员账号授权登录（设备码），不需要 API key。",
    },
    {
        "id": "kimi",
        "label": "Kimi / Moonshot",
        "group": "国内 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://api.moonshot.cn/v1",
        "key_env": "MOONSHOT_API_KEY",
        "models": ["moonshot-v1-8k", "kimi-k2.6", "kimi-k2.5", "kimi-k2-thinking"],
        "default_model": "moonshot-v1-8k",
        "status": "usable",
    },
    {
        "id": "kimi-coding",
        "label": "Kimi Coding",
        "group": "国内 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://api.moonshot.ai/v1",
        "key_env": "KIMI_API_KEY",
        "models": ["kimi-k2.6", "kimi-k2.5", "kimi-k2-thinking", "kimi-for-coding"],
        "default_model": "kimi-k2.6",
        "status": "usable",
        "note": "sk-kimi-* 的 Anthropic-compatible /coding 形态后续单独接；普通 key 走 OpenAI 兼容。",
    },
    {
        "id": "zai",
        "label": "Z.AI / 智谱 GLM",
        "group": "国内 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://api.z.ai/api/paas/v4",
        "key_env": "ZAI_API_KEY",
        "models": ["glm-5.1", "glm-5", "glm-4.7", "glm-4.5"],
        "default_model": "glm-5",
        "status": "usable",
    },
    {
        # GLM Coding Plan（订阅）。**地址和普通 API 不是一个** —— 官方文档明确要求
        # 用 coding 专用端点 `/api/coding/paas/v4`，填成通用的 `/api/paas/v4` 会不通，
        # 而报错完全指不到"地址错了"上。上面那条 `zai` 是给普通 API key 用的，两者
        # 并存、各走各的。
        "id": "zai-coding",
        "label": "Z.AI GLM Coding Plan（订阅）",
        "group": "国内 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://api.z.ai/api/coding/paas/v4",
        "key_env": "ZAI_API_KEY",
        "models": ["glm-5.3", "glm-5.2", "glm-4.7"],
        "default_model": "glm-5.3",
        "status": "usable",
        "note": "订阅制 Coding Plan 专用地址；普通 API key 请用上面的 Z.AI / 智谱 GLM。",
    },
    {
        "id": "glm-coding",
        "label": "BigModel GLM Coding Plan（订阅）",
        "group": "国内 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://open.bigmodel.cn/api/coding/paas/v4",
        "key_env": "ZHIPU_API_KEY",
        "models": ["glm-5.3", "glm-5.2", "glm-4.7"],
        "default_model": "glm-5.3",
        "status": "usable",
        "note": "订阅制 Coding Plan 专用地址（国内站）；普通 API key 请用下面的智谱 GLM legacy。",
    },
    {
        "id": "glm-legacy",
        "label": "智谱 GLM legacy",
        "group": "国内 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://open.bigmodel.cn/api/paas/v4",
        "key_env": "ZHIPU_API_KEY",
        "models": ["glm-4-plus", "glm-4-flash"],
        "default_model": "glm-4-plus",
        "status": "usable",
    },
    {
        "id": "doubao",
        "label": "字节豆包 / Volcano Ark",
        "group": "国内 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://ark.cn-beijing.volces.com/api/v3",
        "key_env": "ARK_API_KEY",
        "models": ["doubao-pro-32k", "doubao-seed-1-6"],
        "default_model": "doubao-pro-32k",
        "status": "usable",
        "note": "豆包实际 model/deployment 名通常由火山控制台生成，可选择后覆盖。",
    },
    {
        "id": "minimax",
        "label": "MiniMax",
        "group": "国内 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://api.minimax.chat/v1",
        "key_env": "MINIMAX_API_KEY",
        "models": ["MiniMax-M3", "MiniMax-M2.7", "MiniMax-M2.5", "abab6.5s-chat"],
        "default_model": "MiniMax-M3",
        "status": "usable",
        "note": "Hermes 使用 MiniMax anthropic endpoint；Ivyea 当前先走 OpenAI 兼容。",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "group": "聚合 / 路由",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://openrouter.ai/api/v1",
        "models_url": "https://openrouter.ai/api/v1/models",
        "key_env": "OPENROUTER_API_KEY",
        "signup_url": "https://openrouter.ai/keys",
        "models": [
            "anthropic/claude-sonnet-4.6",
            "openai/gpt-4o",
            "google/gemini-3-pro-preview",
            "deepseek/deepseek-chat",
            "moonshotai/kimi-k2.6",
            "minimax/minimax-m3",
            "z-ai/glm-5.1",
        ],
        "default_model": "anthropic/claude-sonnet-4.6",
        "status": "usable",
    },
    {
        "id": "nous",
        "label": "Nous Portal",
        "group": "聚合 / 路由",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://inference.nousresearch.com/v1",
        "key_env": "NOUS_API_KEY",
        "models": ["hermes-3-405b", "hermes-3-70b", "anthropic/claude-sonnet-4.6"],
        "default_model": "hermes-3-405b",
        "status": "usable",
        "note": "当前按 NOUS_API_KEY 使用；Portal device-code 登录后续接入。",
    },
    {
        "id": "xai",
        "label": "xAI / Grok",
        "group": "国外 API",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "https://api.x.ai/v1",
        "key_env": "XAI_API_KEY",
        "models": ["grok-4.3", "grok-code-fast-1"],
        "default_model": "grok-4.3",
        "status": "usable",
    },
    {
        "id": "ollama",
        "label": "Ollama / Local OpenAI-compatible",
        "group": "本地 / 自定义",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "none",
        "base": "http://localhost:11434/v1",
        "key_env": "OLLAMA_API_KEY",
        "models": ["qwen3-coder", "deepseek-r1", "llama3.1"],
        "default_model": "qwen3-coder",
        "status": "usable",
        "note": "本地 Ollama 通常不需要 key；若服务要求鉴权可设置 OLLAMA_API_KEY。",
    },
    {
        "id": "bedrock",
        "label": "AWS Bedrock",
        "group": "云厂商",
        "kind": "native",
        "api_mode": "bedrock_converse",
        "auth_type": "aws_sdk",
        "base": "https://bedrock-runtime.us-east-1.amazonaws.com",
        "key_env": "",
        "models": ["us.anthropic.claude-sonnet-4-6", "us.amazon.nova-pro-v1:0", "deepseek.v3.2"],
        "default_model": "us.anthropic.claude-sonnet-4-6",
        "status": "usable",
        "note": "需要可选依赖 boto3 和 AWS 默认凭据链。",
    },
    {
        "id": "azure-foundry",
        "label": "Azure AI Foundry",
        "group": "云厂商",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "",
        "key_env": "AZURE_FOUNDRY_API_KEY",
        "models": [],
        "default_model": "",
        "status": "usable",
        "note": "每个 Azure 资源 endpoint/model 不同，选择 custom 或此 provider 后填写 base_url/model。",
    },
    {
        "id": "custom",
        "label": "自定义 OpenAI 兼容端点",
        "group": "本地 / 自定义",
        "kind": "openai",
        "api_mode": "chat_completions",
        "auth_type": "api_key",
        "base": "",
        "key_env": "CUSTOM_API_KEY",
        "models": [],
        "default_model": "",
        "status": "usable",
        "note": "适合 vLLM、LiteLLM、llama.cpp、企业网关、自建代理。",
    },
]

GROUP_ORDER = ["国外 API", "国内 API", "聚合 / 路由", "OAuth / 订阅", "云厂商", "本地 / 自定义"]


def providers() -> list[dict[str, Any]]:
    return list(PROVIDERS)


def provider_by_id(pid: str) -> Optional[dict[str, Any]]:
    for p in PROVIDERS:
        if p["id"] == pid:
            return p
    return None


def model_entries() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for provider in PROVIDERS:
        for model in provider.get("models") or []:
            entry = {
                "id": f"{provider['id']}:{model}",
                "provider_id": provider["id"],
                "label": f"{provider['label']} · {model}",
                "kind": provider["kind"],
                "api_mode": provider.get("api_mode", ""),
                "model": model,
                "base": provider.get("base", ""),
                "key_env": provider.get("key_env", ""),
                "group": provider["group"],
                "auth_type": provider.get("auth_type", "api_key"),
                "status": provider.get("status", "usable"),
                "note": provider.get("note", ""),
            }
            entries.append(entry)
    # Back-compatible aliases used by existing docs/tests/users.
    aliases = {
        "gpt-4o": ("openai", "gpt-4o"),
        "gpt-4o-mini": ("openai", "gpt-4o-mini"),
        "claude-opus": ("anthropic", "claude-opus-4-8"),
        "claude-sonnet": ("anthropic", "claude-sonnet-4-6"),
        "claude-haiku": ("anthropic", "claude-haiku-4-5"),
        "gemini": ("gemini", "gemini-3.1-pro-preview"),
        "deepseek-chat": ("deepseek", "deepseek-chat"),
        "deepseek-reasoner": ("deepseek", "deepseek-reasoner"),
        "qwen-max": ("qwen", "qwen-max"),
        "kimi": ("kimi", "moonshot-v1-8k"),
        "glm-4": ("glm-legacy", "glm-4-plus"),
        "doubao": ("doubao", "doubao-pro-32k"),
        "minimax": ("minimax", "MiniMax-M3"),
        "openrouter": ("openrouter", "anthropic/claude-sonnet-4.6"),
        "custom": ("custom", ""),
    }
    by_pair = {(e["provider_id"], e["model"]): e for e in entries}
    for alias, pair in aliases.items():
        if pair in by_pair:
            base = dict(by_pair[pair])
        else:
            provider = provider_by_id(pair[0]) or {}
            base = {
                "provider_id": pair[0],
                "label": provider.get("label", pair[0]),
                "kind": provider.get("kind", "openai"),
                "api_mode": provider.get("api_mode", "chat_completions"),
                "model": pair[1],
                "base": provider.get("base", ""),
                "key_env": provider.get("key_env", ""),
                "group": provider.get("group", "本地 / 自定义"),
                "auth_type": provider.get("auth_type", "api_key"),
                "status": provider.get("status", "usable"),
                "note": provider.get("note", ""),
            }
        base["id"] = alias
        base["label"] = base["label"].replace(" · ", " ")
        entries.append(base)
    return entries


MODELS: list[dict[str, Any]] = model_entries()


def by_id(mid: str) -> Optional[dict[str, Any]]:
    for m in MODELS:
        if m["id"] == mid:
            return m
    if ":" in mid:
        provider_id, model = mid.split(":", 1)
        provider = provider_by_id(provider_id)
        if provider:
            return {
                "id": mid,
                "provider_id": provider_id,
                "label": f"{provider['label']} · {model}",
                "kind": provider["kind"],
                "api_mode": provider.get("api_mode", ""),
                "model": model,
                "base": provider.get("base", ""),
                "key_env": provider.get("key_env", ""),
                "group": provider.get("group", "本地 / 自定义"),
                "auth_type": provider.get("auth_type", "api_key"),
                "status": provider.get("status", "usable"),
                "note": provider.get("note", ""),
            }
    return None


def grouped() -> list[tuple[str, list[dict]]]:
    return [(g, [m for m in MODELS if m["group"] == g]) for g in GROUP_ORDER]


def grouped_providers() -> list[tuple[str, list[dict]]]:
    return [(g, [p for p in PROVIDERS if p["group"] == g]) for g in GROUP_ORDER]


def key_status(provider: dict[str, Any], *, environ: dict[str, str] | None = None) -> str:
    env = environ if environ is not None else os.environ
    auth = provider.get("auth_type", "api_key")
    key_env = provider.get("key_env", "")
    if auth in ("none", "aws_sdk"):
        return auth
    if auth in ("oauth_external", "oauth_device_code", "copilot"):
        if key_env and env.get(key_env):
            return f"configured:{key_env}"
        if auth == "copilot":
            for name in ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
                if env.get(name):
                    return f"configured:{name}"
        try:
            from . import oauth_auth
            token_state = oauth_auth.token_status(str(provider.get("id", "")))
        except (ImportError, OSError):
            token_state = "not-authenticated"
        if token_state != "not-authenticated":
            return token_state
        return f"missing:{key_env or 'auth-token'}"
    if not key_env:
        return "oauth" if "oauth" in auth or auth == "copilot" else "no-key-env"
    return "configured" if env.get(key_env) else f"missing:{key_env}"


# ── 视觉能力判定 ──────────────────────────────────────────────────────────
# 这里刻意分成两个层级，别再把它们混成一个开关（历史上就是混了才出的事）：
#
#   provider 级 `capabilities["vision"]` = "这家**有**视觉可选模型"，只喂 UI 徽标。
#   模型级 `model_has_vision(mcfg)`      = "**当前选中的这个模型**能吃图"，
#                                          视觉降级链（T1/T2）只认它。
#
# 旧实现只有 provider 级，而且是硬编码厂商白名单 {openai, anthropic, gemini,
# openai-codex}。后果：硅基流动/DashScope/智谱/OpenRouter/Ollama 上的 Qwen-VL、
# GLM-4V、本地 VLM 即使配好 key 也永远选不中——而这些恰恰是国内用户唯一配得起
# 的视觉模型。判定改成"传输格式能装图 AND 模型名是视觉模型"。

# 能在请求体里装图片的传输格式。绝大多数 provider 是 kind=openai /
# api_mode=chat_completions，OpenAI 的 image_url content block 通吃。
VISION_TRANSPORTS = {
    "chat_completions",
    "anthropic_messages",
    "anthropic_oauth",
    "gemini_native",
    "gemini_code_assist",
    "copilot_chat_completions",
    "codex_responses",
    "bedrock_converse",
}

# 模型名里出现即视为多模态。全部小写子串匹配，覆盖 provider 前缀写法
# （openrouter 的 "qwen/qwen3-vl-235b"、bedrock 的 "us.anthropic.claude-..."）。
VISION_MODEL_MARKERS = (
    "-vl", "vl-", "vision", "-v-", "multimodal", "omni",
    "gpt-4o", "gpt-4.1", "gpt-4-turbo", "gpt-5", "o3", "o4-mini",
    "claude", "gemini", "grok-4", "grok-2-vision",
    "glm-4v", "glm-5", "step-1v", "yi-vision", "ernie-4.5",
    "llava", "pixtral", "internvl", "minicpm-v", "moondream", "florence",
)

# 明确**没有**视觉的模型，优先于上面的 marker 判定。
# 存在的意义：marker 是子串匹配，难免误伤——例如 "deepseek-vl" 是真视觉模型，
# 但 "glm-5-air-text" 之类带 glm-5 前缀的纯文本变体不是。命中这里直接判无视觉。
VISION_MODEL_DENY = (
    "-text", "text-only", "embed", "rerank", "whisper", "tts", "audio",
    "deepseek-chat", "deepseek-reasoner", "deepseek-coder", "deepseek-r1",
    "qwen3-coder", "kimi-k2", "-code-fast",
)


def model_name_has_vision(model: str) -> Optional[bool]:
    """只看模型名的视觉判定。True/False 是确信，None 是"看不出来"。

    分三态而不是两态：调用方对"看不出来"和"确定没有"要给不同待遇——前者可以
    乐观试一把（T1 失败再降级），后者直接跳过 T1 省一次必失败的请求。
    """
    low = (model or "").strip().lower()
    if not low:
        return None
    if any(bad in low for bad in VISION_MODEL_DENY):
        return False
    if any(good in low for good in VISION_MODEL_MARKERS):
        return True
    return None


def model_has_vision(mcfg: dict[str, Any], *, environ: dict[str, str] | None = None) -> bool:
    """当前选中的模型能不能直接吃图。视觉降级链判 T1 就看这个。

    用户覆盖 > 模型名判定 > 保守判否。覆盖项是给判错时的逃生门：模型名千变万化，
    不可能穷举，所以必须留一个用户说了算的开关。
    """
    from . import config
    override = str(config.get_setting("vision_capable_override", "auto") or "auto").strip().lower()
    if override in ("true", "yes", "1", "on"):
        return True
    if override in ("false", "no", "0", "off"):
        return False

    api_mode = str(mcfg.get("api_mode") or "")
    if api_mode and api_mode not in VISION_TRANSPORTS:
        return False
    verdict = model_name_has_vision(str(mcfg.get("model") or ""))
    return verdict is True


def provider_capabilities(provider: dict[str, Any]) -> dict[str, Any]:
    """Return stable, product-facing provider capabilities.

    This is intentionally offline and conservative. Live probes and model list
    refreshes are separate operations so the UI can render a trustworthy matrix
    without surprising network calls.
    """
    pid = str(provider.get("id") or "")
    kind = str(provider.get("kind") or "")
    api_mode = str(provider.get("api_mode") or "")
    auth = str(provider.get("auth_type") or "api_key")
    base = str(provider.get("base") or "")
    tool_modes = {
        "chat_completions",
        "anthropic_messages",
        "anthropic_oauth",
        "gemini_native",
        "gemini_code_assist",
        "bedrock_converse",
        "copilot_chat_completions",
        "codex_responses",
    }
    stream_modes = {
        "chat_completions",
        "anthropic_messages",
        "anthropic_oauth",
        "gemini_native",
        "gemini_code_assist",
        "copilot_chat_completions",
        "codex_responses",
    }
    live_catalog = bool(
        provider.get("models_url")
        or (kind == "openai" and base)
        or api_mode == "gemini_native"
    )
    return {
        "chat": provider.get("status", "usable") == "usable",
        "tools": api_mode in tool_modes,
        "streaming": api_mode in stream_modes,
        # provider 级视觉 = "这家有视觉可选模型"（UI 徽标语义）。
        # **不要**拿它判"当前模型能不能吃图"——那是 model_has_vision() 的活。
        # 判据：传输格式装得下图 且（列出的模型里有视觉模型 或 是开放目录的聚合/
        # 自定义端点——后者模型随用户填，不能一口咬定没有）。
        "vision": api_mode in VISION_TRANSPORTS and (
            any(model_name_has_vision(m) for m in (provider.get("models") or []))
            or bool(provider.get("models_url"))
            or pid in {"custom", "azure-foundry", "ollama"}
        ),
        "oauth": auth in {"oauth_external", "oauth_device_code", "copilot"},
        "api_key": auth == "api_key",
        "local": auth == "none" or base.startswith(("http://localhost", "http://127.0.0.1")),
        "aws_sdk": auth == "aws_sdk",
        "custom_endpoint": pid in {"custom", "azure-foundry"} or not bool(base),
        "live_model_catalog": live_catalog,
        "real_probe": pid in {"google-gemini-cli", "openai-codex", "copilot", "qwen-oauth", "anthropic-oauth"},
        "model_refresh": live_catalog,
        "supports_code_tasks": pid in {
            "openai", "anthropic", "anthropic-oauth", "google-gemini-cli", "openai-codex", "copilot",
            "qwen", "qwen-oauth", "kimi-coding", "openrouter", "ollama", "custom",
        },
    }


def capability_badges(provider: dict[str, Any]) -> list[str]:
    caps = provider_capabilities(provider)
    badges = []
    mapping = [
        ("tools", "tools"),
        ("streaming", "stream"),
        ("vision", "vision"),
        ("oauth", "oauth"),
        ("live_model_catalog", "models"),
        ("real_probe", "probe"),
        ("local", "local"),
    ]
    for key, label in mapping:
        if caps.get(key):
            badges.append(label)
    return badges or ["chat"]


def provider_matrix(*, environ: dict[str, str] | None = None) -> list[dict[str, Any]]:
    rows = []
    for provider in PROVIDERS:
        rows.append({
            "id": provider.get("id", ""),
            "label": provider.get("label", ""),
            "group": provider.get("group", ""),
            "kind": provider.get("kind", ""),
            "api_mode": provider.get("api_mode", ""),
            "auth_type": provider.get("auth_type", "api_key"),
            "key_status": key_status(provider, environ=environ),
            "default_model": provider.get("default_model", ""),
            "models": list(provider.get("models") or []),
            "model_count": len(provider.get("models") or []),
            "capabilities": provider_capabilities(provider),
            "badges": capability_badges(provider),
            "note": provider.get("note", ""),
        })
    return rows


def _catalog_meta(item: dict[str, Any]) -> dict[str, Any]:
    """目录条目里对我们有用的：窗口、最大输出、能不能看图、单价。各家字段名不同。"""
    def num(*keys: str) -> int:
        for k in keys:
            v: Any = item
            for part in k.split("."):
                v = v.get(part) if isinstance(v, dict) else None
            try:
                if v and int(v) > 0:
                    return int(v)
            except (TypeError, ValueError):
                continue
        return 0

    out: dict[str, Any] = {}
    win = num("context_window", "context_length", "max_input_tokens", "inputTokenLimit", "max_model_len")
    if win:
        out["window"] = win
    mx = num("max_output_tokens", "top_provider.max_completion_tokens", "outputTokenLimit", "max_tokens")
    if mx:
        out["max_output"] = mx
    mods = item.get("input_modalities") or (item.get("architecture") or {}).get("input_modalities") \
        if isinstance(item.get("architecture") or {}, dict) else item.get("input_modalities")
    pr = item.get("pricing")
    if isinstance(pr, dict):
        def usd(k: str) -> float | None:
            try:
                v = float(pr.get(k))
                return v * 1_000_000 if v >= 0 else None
            except (TypeError, ValueError):
                return None
        if usd("prompt") is not None:
            out["price"] = {"input": usd("prompt"), "output": usd("completion"), "cached_input": usd("input_cache_read")}
    if isinstance(mods, list):
        out["vision"] = "image" in [str(m).lower() for m in mods]
    return out


def catalog_meta(model: str, provider: dict[str, Any] | None = None) -> dict[str, Any]:
    """本地目录缓存里这个模型的元数据。**不联网**：估上下文时每步都要问。"""
    cache = _load_model_cache()
    rows = []
    if provider:
        rows.append(cache.get(_cache_key(provider)))
    rows.extend(cache.values())
    for row in rows:
        info = ((row or {}).get("meta") or {}).get(model) if isinstance(row, dict) else None
        if info:
            return dict(info)
    return {}


def live_models_result(provider: dict[str, Any], api_key: str = "", timeout: float = 6.0) -> dict[str, Any]:
    """Fetch a provider model catalog and keep the failure reason."""
    url = (provider.get("models_url") or "").strip()
    base = (provider.get("base") or "").strip()
    api_mode = provider.get("api_mode", "")
    if not url and api_mode == "gemini_native" and base:
        url = base.rstrip("/") + "/models"
    if not url and base and provider.get("kind") == "openai":
        url = base.rstrip("/") + "/models"
    if not url:
        return {"ok": False, "models": [], "url": "", "error": "provider has no model catalog endpoint"}
    if api_mode == "gemini_native" and api_key:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}key={api_key}"
    req = urllib.request.Request(url)
    if api_key and api_mode == "anthropic_messages":
        req.add_header("x-api-key", api_key)
        req.add_header("anthropic-version", "2023-06-01")
    elif api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "ivyea-agent")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        return {"ok": False, "models": [], "url": url, "error": f"HTTP {exc.code}: {body or exc.reason}"}
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return {"ok": False, "models": [], "url": url, "error": str(exc)}
    items = data if isinstance(data, list) else data.get("data", [])
    if not items and isinstance(data, dict):
        items = data.get("models", [])
    ids = []
    meta: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        raw = item.get("id") or item.get("name")
        if not raw:
            continue
        model_id = str(raw)
        if model_id.startswith("models/"):
            model_id = model_id.split("/", 1)[1]
        ids.append(model_id)
        info = _catalog_meta(item)
        if info:
            meta[model_id] = info
    return {"ok": bool(ids), "models": ids, "meta": meta, "url": url, "error": "" if ids else "model catalog returned no model ids"}


#: 最近一次拉目录顺带拿到的元数据，按目录键存
_LAST_META: dict[str, dict[str, Any]] = {}


def live_models(provider: dict[str, Any], api_key: str = "", timeout: float = 6.0) -> list[str] | None:
    """Fetch a provider model catalog when it exposes a supported /models endpoint."""
    result = live_models_result(provider, api_key=api_key, timeout=timeout)
    _LAST_META[_cache_key(provider)] = result.get("meta") or {}
    return list(result.get("models") or []) if result.get("ok") else None


def _cache_file():
    from . import config
    return config.IVYEA_DIR / "model_catalog_cache.json"


def _cache_key(provider: dict[str, Any]) -> str:
    return "|".join([
        str(provider.get("id") or ""),
        str(provider.get("models_url") or ""),
        str(provider.get("base") or ""),
    ])


def _load_model_cache() -> dict[str, Any]:
    path = _cache_file()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_model_cache(data: dict[str, Any]) -> None:
    from . import config
    config.ensure_dirs()
    _cache_file().write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def provider_models(provider: dict[str, Any], api_key: str = "", *,
                    refresh: bool = False, ttl: float = 24 * 3600) -> tuple[list[str], str]:
    """Return provider models plus source: live/cache/builtin.

    OpenAI-compatible providers often expose /models. For OAuth/private transports
    that do not expose a stable catalog, callers get the curated builtin list.
    """
    builtin = list(provider.get("models") or [])
    if provider.get("kind") != "openai" and not provider.get("models_url") and provider.get("api_mode") != "gemini_native":
        return builtin, "builtin"
    key = _cache_key(provider)
    cache = _load_model_cache()
    row = cache.get(key) if isinstance(cache.get(key), dict) else {}
    now = time.time()
    cached_models = [str(m) for m in row.get("models", []) if m] if row else []
    age = now - float(row.get("ts") or 0) if row else ttl + 1
    if cached_models and not refresh and age <= ttl:
        return cached_models, "cache"
    live = live_models(provider, api_key=api_key)
    if live:
        cache[key] = {"ts": now, "models": live, "meta": dict(_LAST_META.get(key) or {})}
        _save_model_cache(cache)
        return live, "live"
    if cached_models:
        return cached_models, "cache"
    return builtin, "builtin"


def provider_model_catalog(provider: dict[str, Any], api_key: str = "", *,
                           refresh: bool = False, ttl: float = 24 * 3600) -> dict[str, Any]:
    """Return a UI/API friendly model catalog with source, cache and error info."""
    builtin = list(provider.get("models") or [])
    can_live = bool(
        provider.get("models_url")
        or (provider.get("kind") == "openai" and provider.get("base"))
        or provider.get("api_mode") == "gemini_native"
    )
    key = _cache_key(provider)
    cache = _load_model_cache()
    row = cache.get(key) if isinstance(cache.get(key), dict) else {}
    now = time.time()
    cached_models = [str(m) for m in row.get("models", []) if m] if row else []
    age = now - float(row.get("ts") or 0) if row else None
    if cached_models and not refresh and age is not None and age <= ttl:
        models_out, source, error = cached_models, "cache", ""
    elif can_live:
        live = live_models_result(provider, api_key=api_key)
        if live.get("ok"):
            models_out = [str(m) for m in live.get("models") or [] if m]
            cache[key] = {"ts": now, "models": models_out, "meta": live.get("meta") or {}}
            _save_model_cache(cache)
            source, error, age = "live", "", 0.0
        elif cached_models:
            models_out, source, error = cached_models, "cache", str(live.get("error") or "")
        else:
            models_out, source, error = builtin, "builtin", str(live.get("error") or "")
    else:
        models_out, source, error = builtin, "builtin", "provider has no supported live model catalog endpoint"
    default = str(provider.get("default_model") or (models_out[0] if models_out else ""))
    if default and models_out and default not in models_out:
        default = models_out[0]
    return {
        "ok": bool(models_out),
        "provider_id": provider.get("id", ""),
        "label": provider.get("label", ""),
        "models": models_out,
        "default_model": default,
        "source": source,
        "cache": {
            "key": key,
            "age_seconds": round(float(age), 3) if age is not None else None,
            "ttl_seconds": ttl,
            "has_cache": bool(cached_models),
        },
        "error": error,
        "capabilities": provider_capabilities(provider),
    }


def probe_provider(provider: dict[str, Any], api_key: str = "", *,
                   model: str = "", timeout: float = 30.0) -> dict[str, Any]:
    """Run a minimal live provider probe and return actionable diagnostics."""
    pid = str(provider.get("id") or "")
    api_mode = str(provider.get("api_mode") or "")
    chosen_model = model or str(provider.get("default_model") or "")
    auth = str(provider.get("auth_type") or "api_key")
    token = api_key or ("local" if auth == "none" else "")
    if auth not in ("none", "aws_sdk") and not token:
        return {
            "ok": False,
            "provider_id": pid,
            "model": chosen_model,
            "error": "credential_missing",
            "hints": [f"configure {provider.get('key_env') or 'OAuth token'} first"],
        }
    try:
        if pid == "google-gemini-cli":
            from .providers.gemini_code_assist_provider import probe_gemini_code_assist
            result = probe_gemini_code_assist(token, model=chosen_model, timeout=timeout)
        elif pid == "openai-codex":
            from .providers.codex_provider import probe_codex
            result = probe_codex(token, model=chosen_model, base_url=str(provider.get("base") or ""), timeout=timeout)
        elif pid == "copilot":
            from .providers.copilot_provider import probe_copilot
            result = probe_copilot(token, model=chosen_model, base_url=str(provider.get("base") or ""), timeout=timeout)
        elif api_mode == "chat_completions":
            from .providers.openai_compat import probe_openai_compat
            result = probe_openai_compat(token, model=chosen_model, base_url=str(provider.get("base") or ""), timeout=timeout)
        else:
            return {
                "ok": False,
                "provider_id": pid,
                "model": chosen_model,
                "error": f"probe_not_supported_for_{api_mode or 'provider'}",
                "hints": ["use model auth probe for OAuth providers, or run a normal chat turn after configuration"],
            }
    except Exception as exc:  # noqa: BLE001 - provider modules normalize many transport exceptions differently.
        return {
            "ok": False,
            "provider_id": pid,
            "model": chosen_model,
            "error": str(exc),
            "hints": _probe_hints(pid, provider),
        }
    return {"ok": True, "provider_id": pid, "model": result.get("model", chosen_model), "result": result, "hints": []}


def _probe_hints(pid: str, provider: dict[str, Any]) -> list[str]:
    if pid == "openai-codex":
        return ["refresh Codex OAuth token", "confirm the account can access the selected Codex model"]
    if pid == "google-gemini-cli":
        return ["refresh Google OAuth token", "set a valid GCP project with `ivyea model auth google-gemini-cli --project <id>`"]
    if pid == "copilot":
        return ["classic ghp_* tokens are not Copilot API tokens", "run `ivyea model auth copilot --exchange`"]
    key_env = provider.get("key_env") or "provider API key"
    return [f"check {key_env}", "refresh the live model catalog and choose a supported model"]
