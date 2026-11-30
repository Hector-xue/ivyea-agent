"""MCP 连接池 + 工具目录缓存。

以前每次调用都是 连接 → initialize → 调一下 → 关掉，stdio 型还要把子进程重新拉起来，
光列一次工具平均就要 4 秒。这里按服务器复用连接，配置一变就换新的。
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .mcp_client import MCPClient, MCPError

_IDLE = 300.0
_TOOLS_TTL = 600.0


@dataclass
class _Entry:
    client: MCPClient
    sig: str
    lock: threading.RLock = field(default_factory=threading.RLock)
    used: float = field(default_factory=time.time)
    tools: list[dict[str, Any]] | None = None
    tools_at: float = 0.0


_lock = threading.Lock()
_entries: dict[str, _Entry] = {}


def _sig(spec: dict[str, Any]) -> str:
    return json.dumps(spec, sort_keys=True, ensure_ascii=False, default=str)


def _close(e: _Entry) -> None:
    try:
        e.client.close()
    except Exception:  # noqa: BLE001
        pass


def drop(server: str) -> None:
    with _lock:
        e = _entries.pop(server, None)
    if e:
        _close(e)


def close_all() -> None:
    with _lock:
        rows = list(_entries.values())
        _entries.clear()
    for e in rows:
        _close(e)


def _alive(e: _Entry) -> bool:
    proc = getattr(e.client, "_proc", None)
    return not (getattr(e.client, "transport", "") == "stdio" and proc is not None and proc.poll() is not None)


def _get(server: str, spec: dict[str, Any], factory: Callable[[dict[str, Any]], MCPClient]) -> _Entry:
    # 造法也算进签名：不同的客户端实现（测试桩、将来的 OAuth 客户端）不能互相顶替
    sig, now = f"{id(factory)}|{_sig(spec)}", time.time()
    with _lock:
        stale = [k for k, e in _entries.items()
                 if k != server and now - e.used > _IDLE and e.lock.acquire(blocking=False)]
        dead = []
        for k in stale:
            e = _entries.pop(k)
            e.lock.release()
            dead.append(e)
        e = _entries.get(server)
        if e is not None and (e.sig != sig or not _alive(e)):
            dead.append(_entries.pop(server))
            e = None
    for x in dead:
        _close(x)
    if e is not None:
        return e
    client = factory(spec)
    client.initialize()
    fresh = _Entry(client, sig)
    with _lock:
        other = _entries.get(server)
        if other is not None and other.sig == sig:
            dup, fresh = fresh, other              # 并发建了两条，留先到的那条
        else:
            dup = None
            _entries[server] = fresh
    if dup is not None:
        _close(dup)
    return fresh


def run(server: str, spec: dict[str, Any], fn: Callable[[MCPClient], Any],
        factory: Callable[[dict[str, Any]], MCPClient] = MCPClient, *, retry: bool = True) -> Any:
    """借一条连接跑 fn。

    ``retry``：连接断了要不要重连再跑一次。**只有读操作能重试** —— 写操作可能已经在
    对面执行了、只是回包丢了，再跑一遍就是执行两次。
    """
    e = _get(server, spec, factory)
    try:
        with e.lock:
            e.used = time.time()
            return fn(e.client)
    except MCPError as exc:
        # 工具自己报的业务错误，连接是好的，留着
        if str(exc).startswith("MCP 错误"):
            if "session" not in str(exc).lower():
                raise
        drop(server)
        if not retry:
            raise
    except Exception:
        drop(server)
        raise
    e = _get(server, spec, factory)
    with e.lock:
        e.used = time.time()
        return fn(e.client)


def tools(server: str, spec: dict[str, Any],
          factory: Callable[[dict[str, Any]], MCPClient] = MCPClient) -> list[dict[str, Any]]:
    with _lock:
        e = _entries.get(server)
        if (e is not None and e.sig == f"{id(factory)}|{_sig(spec)}" and e.tools is not None
                and time.time() - e.tools_at < _TOOLS_TTL):
            return e.tools
    rows = run(server, spec, lambda c: c.list_tools(), factory)
    rows = [r for r in rows or [] if isinstance(r, dict) and r.get("name")]
    with _lock:
        e = _entries.get(server)
        if e is not None:
            e.tools, e.tools_at = rows, time.time()
    return rows


def is_readonly(spec: dict[str, Any], tool: dict[str, Any] | None) -> bool:
    """这个工具能不能在只读档调用。

    两条路：配置里明写 ``readOnly: true``（整台服务器只有查询类工具，比如市场数据源），
    或者服务器已被信任、且工具自己声明了 readOnlyHint。**不按名字猜** ——
    一个叫 get_xxx 的工具照样可以有副作用。
    """
    if spec.get("readOnly") is True:
        return True
    ann = (tool or {}).get("annotations")
    return bool(spec.get("trusted") and isinstance(ann, dict) and ann.get("readOnlyHint") is True)
