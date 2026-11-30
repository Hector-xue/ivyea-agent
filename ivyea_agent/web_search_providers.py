"""网页搜索可插拔：有密钥走正式接口，没有就用内置的免密钥抓取。

支持：博查（国内直连）、Tavily、Brave、Serper（Google）、SearXNG（自建，不要密钥）。
填一个密钥就行，是哪一家按密钥长相**自动认**并真打一次；认不出才问。
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable

from . import config

KEY_ENV = "WEB_SEARCH_API_KEY"
_TIMEOUT = 15.0
Row = dict[str, str]


def _clean(s: Any, n: int = 400) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(s or ""))).strip()[:n]


def _post(url: str, **kw: Any) -> Any:
    import httpx
    r = httpx.post(url, timeout=_TIMEOUT, **kw)
    _raise(r)
    return r.json()


def _get(url: str, **kw: Any) -> Any:
    import httpx
    r = httpx.get(url, timeout=_TIMEOUT, **kw)
    _raise(r)
    return r.json()


def _raise(r: Any) -> None:
    if r.status_code in (401, 403):
        raise PermissionError(f"密钥无效或没有权限（HTTP {r.status_code}）")
    if r.status_code in (402, 429, 432):
        raise RuntimeError(f"额度用完或被限流（HTTP {r.status_code}）")
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}")


def _bocha(q: str, n: int, key: str, _b: str) -> list[Row]:
    d = _post("https://api.bochaai.com/v1/web-search", headers={"Authorization": f"Bearer {key}"},
              json={"query": q, "count": n, "summary": True})
    if str(d.get("code") or "200") in ("401", "403"):
        raise PermissionError("密钥无效")
    rows = (((d.get("data") or {}).get("webPages") or {}).get("value")) or []
    return [{"title": _clean(r.get("name"), 160), "url": str(r.get("url") or ""),
             "snippet": _clean(r.get("summary") or r.get("snippet")), "date": str(r.get("dateLastCrawled") or "")[:10]}
            for r in rows]


def _tavily(q: str, n: int, key: str, _b: str) -> list[Row]:
    d = _post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {key}"},
              json={"query": q, "max_results": n})
    return [{"title": _clean(r.get("title"), 160), "url": str(r.get("url") or ""), "snippet": _clean(r.get("content")),
             "date": str(r.get("published_date") or "")[:10]} for r in d.get("results") or []]


def _brave(q: str, n: int, key: str, _b: str) -> list[Row]:
    d = _get("https://api.search.brave.com/res/v1/web/search", params={"q": q, "count": n},
             headers={"X-Subscription-Token": key, "Accept": "application/json"})
    return [{"title": _clean(r.get("title"), 160), "url": str(r.get("url") or ""),
             "snippet": _clean(r.get("description")), "date": str(r.get("page_age") or "")[:10]}
            for r in (d.get("web") or {}).get("results") or []]


def _serper(q: str, n: int, key: str, _b: str) -> list[Row]:
    d = _post("https://google.serper.dev/search", headers={"X-API-KEY": key}, json={"q": q, "num": n})
    return [{"title": _clean(r.get("title"), 160), "url": str(r.get("link") or ""), "snippet": _clean(r.get("snippet")),
             "date": str(r.get("date") or "")} for r in d.get("organic") or []]


def _searxng(q: str, n: int, _key: str, base: str) -> list[Row]:
    d = _get(base.rstrip("/") + "/search", params={"q": q, "format": "json"})
    return [{"title": _clean(r.get("title"), 160), "url": str(r.get("url") or ""), "snippet": _clean(r.get("content")),
             "date": str(r.get("publishedDate") or "")[:10]} for r in (d.get("results") or [])[:n]]


PROVIDERS: dict[str, tuple[str, Callable[[str, int, str, str], list[Row]]]] = {
    "bocha": ("博查", _bocha), "tavily": ("Tavily", _tavily), "brave": ("Brave", _brave),
    "serper": ("Serper（Google）", _serper), "searxng": ("SearXNG", _searxng),
}

_LOOKS = ((re.compile(r"^tvly-"), "tavily"), (re.compile(r"^BSA[A-Za-z0-9_-]{20,}$"), "brave"),
          (re.compile(r"^sk-[0-9a-f]{32}$"), "bocha"), (re.compile(r"^[0-9a-f]{40}$"), "serper"))


def settings() -> dict[str, str]:
    import os
    config.load_env()
    return {"provider": str(config.get_setting("web_search_provider", "") or ""),
            "key": os.environ.get(KEY_ENV, ""), "base": str(config.get_setting("web_search_base", "") or "")}


def status() -> dict[str, Any]:
    s = settings()
    p = s["provider"] if s["provider"] in PROVIDERS else ""
    return {"provider": p, "label": PROVIDERS[p][0] if p else "内置（免密钥）", "configured": bool(p)}


def search(query: str, n: int = 8) -> tuple[list[Row], str, str]:
    """(结果, 用的是谁, 提示)。正式接口失败时退回内置抓取，并说明原因。"""
    s = settings()
    note = ""
    if s["provider"] in PROVIDERS:
        label, fn = PROVIDERS[s["provider"]]
        try:
            rows = [r for r in fn(query, n, s["key"], s["base"]) if r["url"].startswith(("http://", "https://"))]
            if rows:
                return rows[:n], label, ""
            note = f"{label} 没有结果，已改用内置搜索。"
        except Exception as e:  # noqa: BLE001 —— 搜索挂了退回免密钥那条，别让这一步整个失败
            note = f"{label} 不可用（{str(e)[:120]}），已改用内置搜索。"
    from . import tools_general
    rows = [{"title": t, "url": u, "snippet": "", "date": ""} for t, u in tools_general._search_results(query, n)]
    return rows, "内置", note


def detect(key: str, provider: str = "") -> dict[str, Any]:
    """认出密钥是哪一家的，并真打一次。

    **只发给认出来的那一家。** 认不出就问用户，不逐家试 —— 那等于把密钥挨个发给不相干的公司。
    """
    key = (key or "").strip()
    p = provider if provider in PROVIDERS else next((x for pat, x in _LOOKS if pat.match(key)), "")
    if not key:
        return {"ok": False, "detail": "密钥为空"}
    if not p:
        return {"ok": False, "need_provider": True, "detail": "认不出这是哪一家的密钥，请选一下。",
                "choices": [{"id": k, "label": v[0]} for k, v in PROVIDERS.items() if k != "searxng"]}
    label = PROVIDERS[p][0]
    try:
        rows = PROVIDERS[p][1]("amazon", 2, key, "")
    except PermissionError:
        return {"ok": False, "provider": p, "label": label, "need_provider": not provider,
                "choices": [{"id": k, "label": v[0]} for k, v in PROVIDERS.items() if k != "searxng"],
                "detail": f"{label} 不认这个密钥。填错了，或者它其实是另一家的。"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "provider": p, "label": label, "detail": f"{label} 现在用不了：{str(e)[:160]}"}
    if not rows:
        return {"ok": False, "provider": p, "label": label, "detail": f"{label} 连上了但没有返回结果"}
    return {"ok": True, "provider": p, "label": label}


def configure(payload: dict[str, Any]) -> dict[str, Any]:
    """只填密钥（自动认）或只填 SearXNG 地址；两样都空 = 改回内置。"""
    key, base = str(payload.get("api_key") or "").strip(), str(payload.get("base_url") or "").strip()
    if payload.get("clear") or (not key and not base):
        config.set_setting("web_search_provider", "")
        config.set_setting("web_search_base", "")
        config.set_env_key(KEY_ENV, "")
        return {"ok": True, **status()}
    if base and not key:
        if not base.startswith(("http://", "https://")):
            return {"ok": False, "detail": "地址要以 http(s):// 开头"}
        try:
            _searxng("amazon", 2, "", base)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "detail": f"这个地址连不上或没开 JSON 输出：{str(e)[:160]}"}
        config.set_setting("web_search_provider", "searxng")
        config.set_setting("web_search_base", base)
        return {"ok": True, **status()}
    t = time.time()
    d = detect(key, str(payload.get("provider") or "").strip())
    if not d.get("ok"):
        return d
    config.set_env_key(KEY_ENV, key)
    config.set_setting("web_search_provider", d["provider"])
    return {"ok": True, **status(), "ms": int((time.time() - t) * 1000)}
