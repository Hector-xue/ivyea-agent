"""主脑的**实际**健康状况：最近一次真实调用成了还是败了、为什么。

以前"健康"只看密钥在不在：服务商是 OpenRouter、模型名填的却是 DeepSeek 官方的，
每次调用都 400，界面照样一个多月显示「已配置」，没有任何提醒。
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from . import config, security

_lock = threading.Lock()
_FILE = "model_health.json"

#: 类别 → (判据, 说明, 下一步)。按顺序匹配，先具体后笼统。
_KINDS: tuple[tuple[str, str, str, str], ...] = (
    ("model", r"not a valid model|model[_ ]not[_ ](found|exist)|no such model|unknown model|"
              r"invalid model|supported (api )?model names|model .{0,60}(does not exist|not exist)|模型不存在|不支持的模型|model_not_supported",
     "模型名不对", "当前服务商没有这个模型名。到「连接中心 → AI 模型」从下拉里重新选，或换成模型所属的服务商。"),
    ("balance", r"\b402\b|insufficient[_ ]?(balance|quota|funds|credit)|余额不足|欠费|exceeded your current quota|credit balance",
     "余额不足", "到服务商控制台充值，或切到备用模型。"),
    ("auth", r"\b401\b|invalid[_ ]?(api[_ ]?)?key|unauthorized|authentication|api key .{0,30}(invalid|expired)|密钥(无效|错误)",
     "密钥无效", "密钥不对或已被重置，到「连接中心 → AI 模型」重新填写。"),
    ("forbidden", r"\b403\b|permission|not allowed|forbidden", "没有权限", "账号没有这个模型的使用权限，换模型或到控制台开通。"),
    ("context", r"context[_ ]length|maximum context|too many tokens|prompt is too long|上下文.{0,6}(超|过)长",
     "内容超出模型上限", "对话太长，新开一个会话，或先 /compact。"),
    ("rate", r"\b429\b|rate[_ ]?limit|too many requests|限流|overloaded|\b529\b", "被限流", "稍等再试，或切到备用模型。"),
    ("network", r"timed? ?out|timeout|connect|resolve|network|reset by peer|\b50[0-9]\b|eof|ssl",
     "连不上服务商", "网络或服务商暂时有问题，稍后重试。"),
)


def classify(error: str) -> dict[str, str]:
    text = security.redact_text(str(error or ""))
    for kind, pat, label, hint in _KINDS:
        if re.search(pat, text, re.I):
            return {"kind": kind, "label": label, "hint": hint, "detail": text[:400]}
    return {"kind": "other", "label": "调用失败", "hint": "看原始报错；可先切到备用模型。", "detail": text[:400]}


def friendly(error: str) -> str:
    """写进会话、给用户看的一段话。"""
    c = classify(error)
    return (f"[本轮出错] 模型没有给出回答 —— **{c['label']}**。\n\n"
            f"下一步：{c['hint']}\n\n原始报错：`{c['detail'][:300]}`")


def _path():
    return config.IVYEA_DIR / _FILE


def _key(provider: str, model: str) -> str:
    return f"{provider}|{model}"


def _load() -> dict[str, Any]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict[str, Any]) -> None:
    try:
        config.ensure_dirs()
        tmp = _path().with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_path())
    except OSError:
        pass                                   # 记账失败不能影响对话


def record(model_cfg: dict[str, Any], error: str = "") -> None:
    """记一次真实调用的结果。成功状态 60 秒内不重复落盘。"""
    key = _key(str(model_cfg.get("provider_id") or model_cfg.get("provider") or ""),
               str(model_cfg.get("model") or ""))
    now = time.time()
    with _lock:
        data = _load()
        row = dict(data.get(key) or {})
        if error:
            c = classify(error)
            row.update(error_at=now, kind=c["kind"], label=c["label"], hint=c["hint"], detail=c["detail"])
        else:
            if float(row.get("ok_at") or 0) > float(row.get("error_at") or 0) and now - float(row["ok_at"]) < 60:
                return
            row["ok_at"] = now
        data[key] = row
        for k in sorted(data, key=lambda x: max(float(data[x].get("ok_at") or 0),
                                                float(data[x].get("error_at") or 0)))[:-30]:
            data.pop(k, None)
        _save(data)


def status(model_cfg: dict[str, Any]) -> dict[str, Any]:
    """{ok: True|False|None, ...}。None = 这套配置还没真正调用过。"""
    row = _load().get(_key(str(model_cfg.get("provider_id") or model_cfg.get("provider") or ""),
                           str(model_cfg.get("model") or ""))) or {}
    ok_at, err_at = float(row.get("ok_at") or 0), float(row.get("error_at") or 0)
    if not ok_at and not err_at:
        return {"ok": None}
    if ok_at >= err_at:
        return {"ok": True, "last_ok_at": ok_at}
    return {"ok": False, "last_ok_at": ok_at or None, "last_error_at": err_at,
            "kind": row.get("kind"), "label": row.get("label"), "hint": row.get("hint"),
            "error": row.get("detail")}


def check_name(provider: dict[str, Any], model: str, api_key: str) -> dict[str, Any]:
    """保存配置时核对模型名在不在这家的目录里。查不到目录 = 不下结论（ok None）。"""
    import difflib
    from . import models as models_mod
    try:
        ids = models_mod.live_models(provider, api_key, timeout=6.0)
    except Exception:  # noqa: BLE001 —— 目录接口坏了不能挡住保存
        ids = None
    if not ids:
        return {"ok": None}
    if model in ids:
        return {"ok": True}
    near = difflib.get_close_matches(model, ids, n=3, cutoff=0.5)
    near += [i for i in ids if model in i and i not in near][:3]
    return {"ok": False, "kind": "model", "label": "模型名不对", "suggestions": near[:5],
            "hint": f"这家服务商没有「{model}」。" + (f"你要的可能是：{'、'.join(near[:3])}。" if near else "")}
