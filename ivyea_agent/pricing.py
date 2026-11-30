"""Token 用量与成本核算（估算，单位人民币元/¥）。

价格随厂商调整，这里内置常见模型的近似单价（元 / 百万 token），可被 settings 的
`pricing_overrides` 覆盖。用于 `/cost` 与状态栏的成本提示——标注为**估算**。
"""
from __future__ import annotations

import json
import time
from typing import Any

from . import config

_SPEND = config.IVYEA_DIR / "spend.json"


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def today_spend() -> float:
    try:
        return float(json.loads(_SPEND.read_text(encoding="utf-8")).get(_today(), 0.0))
    except Exception:
        return 0.0


def add_spend(cny: float) -> float:
    """累加今日花费(¥)，只保留最近 30 天。返回今日累计。"""
    if not cny:
        return today_spend()
    try:
        data = json.loads(_SPEND.read_text(encoding="utf-8")) if _SPEND.exists() else {}
    except Exception:
        data = {}
    data[_today()] = float(data.get(_today(), 0.0)) + float(cny)
    for k in sorted(data)[:-30]:   # 裁掉 30 天前
        data.pop(k, None)
    try:
        config.ensure_dirs()
        _SPEND.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return data[_today()]


def daily_limit() -> float:
    """每日成本上限(¥)，0=不限。"""
    try:
        return float(config.get_setting("daily_cost_limit_cny", 0) or 0)
    except Exception:
        return 0.0

# 模型 id → {input, cached_input, output}（¥ / 1M tokens，近似值）
# Anthropic 官方价为美元，按 ≈7.2 汇率折算（cached_input 取官方 ~0.1× 读取价）
_PRICES: dict[str, dict[str, float]] = {
    "deepseek-flash": {"input": 1.0, "cached_input": 0.02, "output": 2.0},
    "claude-opus-5-5": {"input": 28.8, "cached_input": 1.44, "output": 144.0},
    "claude-sonnet-5-5": {"input": 14.4, "cached_input": 0.72, "output": 72.0},
    "claude-haiku-5-5": {"input": 0.72, "cached_input": 0.072, "output": 3.6},
    "deepseek-chat": {"input": 2.0, "cached_input": 0.5, "output": 8.0},
    "deepseek-reasoner": {"input": 4.0, "cached_input": 1.0, "output": 16.0},
    "claude-opus-4-8": {"input": 36.0, "cached_input": 3.6, "output": 180.0},
    "claude-sonnet-4-6": {"input": 21.6, "cached_input": 2.16, "output": 108.0},
    "claude-haiku-4-5": {"input": 7.2, "cached_input": 0.72, "output": 36.0},
    "default": {"input": 4.0, "cached_input": 1.0, "output": 12.0},
}


def _table() -> dict[str, dict[str, float]]:
    t = dict(_PRICES)
    ov = config.get_setting("pricing_overrides", {}) or {}
    if isinstance(ov, dict):
        t.update(ov)
    return t


def price_for(model: str) -> dict[str, float]:
    t = _table()
    ov = config.get_setting("pricing_overrides", {}) or {}
    if isinstance(ov, dict) and model in ov:
        return t[model]
    # 服务商目录里有单价就用它的（OpenRouter 等给的是每 token 美元）
    try:
        from . import models
        live = models.catalog_meta(model).get("price")
        if isinstance(live, dict) and live.get("input") is not None:
            rate = float(config.get_setting("usd_cny_rate", 7.2) or 7.2)
            inp = float(live["input"]) * rate
            return {"input": inp, "output": float(live.get("output") or 0) * rate,
                    "cached_input": (float(live["cached_input"]) * rate if live.get("cached_input") is not None
                                     else inp * 0.1)}
    except Exception:  # noqa: BLE001 —— 估价失败退回内置表
        pass
    return t.get(model) or t.get("default")


def estimate(model: str, usage: dict[str, Any]) -> float:
    """按 usage 估算本次成本（¥）。usage 用 OpenAI 字段：
    prompt_tokens / completion_tokens，及（DeepSeek）prompt_cache_hit_tokens。"""
    p = price_for(model)
    prompt = float(usage.get("prompt_tokens") or 0)
    completion = float(usage.get("completion_tokens") or 0)
    cached = float(usage.get("prompt_cache_hit_tokens")
                   or (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    fresh = max(0.0, prompt - cached)
    return (fresh * p["input"] + cached * p["cached_input"] + completion * p["output"]) / 1_000_000.0


class UsageMeter:
    """累计一段会话的 token 与成本。"""

    def __init__(self) -> None:
        self.prompt = 0
        self.completion = 0
        self.cached = 0
        self.cost = 0.0
        self.turns = 0

    def add(self, model: str, usage: dict[str, Any]) -> float:
        if not usage:
            return 0.0
        self.prompt += int(usage.get("prompt_tokens") or 0)
        self.completion += int(usage.get("completion_tokens") or 0)
        self.cached += int(usage.get("prompt_cache_hit_tokens")
                           or (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        c = estimate(model, usage)
        self.cost += c
        self.turns += 1
        return c

    def summary(self) -> str:
        return (f"本会话 {self.turns} 轮 · 输入 {self.prompt}（缓存 {self.cached}）"
                f"/ 输出 {self.completion} token · 估算 ¥{self.cost:.4f}")
