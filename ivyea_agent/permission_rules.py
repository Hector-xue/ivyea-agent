"""权限规则：~/.ivyea/permissions.json，对标 Claude Code 的 allow / ask / deny。

    {"deny": ["run_command(git push*)", "ops:mail.*"],
     "ask":  ["run_command(npm publish*)", "mcp:sorftime.*"],
     "allow": ["run_command(npm test*)", "write_file(docs/*)"]}

写法：``工具名`` 或 ``工具名(参数通配)``；板块能力写 ``ops:能力名``，MCP 写
``mcp:服务器.工具``。名字和参数都支持 * 通配。

优先级 deny > ask > allow。没有文件时完全不介入，行为与以前一致。
``allow`` 只免去普通审批，**免不掉**板块能力的对外动作（那道闸在 ops 服务端）。
"""
from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any

from . import config

_RULE = re.compile(r"^([^()]+?)(?:\((.*)\))?$", re.S)
_cache: tuple[float, dict[str, list[tuple[str, str]]]] | None = None


def rules_file() -> Path:
    return config.IVYEA_DIR / "permissions.json"


def _load() -> dict[str, list[tuple[str, str]]]:
    global _cache
    p = rules_file()
    try:
        mtime = p.stat().st_mtime
    except OSError:
        _cache = None
        return {}
    if _cache and _cache[0] == mtime:
        return _cache[1]
    out: dict[str, list[tuple[str, str]]] = {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # 文件坏了：宁可全部要问，也不能当成"没有规则"—— 用户写的 deny 会悄悄失效
        out = {"ask": [("*", "")]}
        _cache = (mtime, out)
        return out
    for kind in ("deny", "ask", "allow"):
        for r in (raw.get(kind) if isinstance(raw, dict) else None) or []:
            m = _RULE.match(str(r).strip())
            if m:
                out.setdefault(kind, []).append((m.group(1).strip(), (m.group(2) or "").strip()))
    _cache = (mtime, out)
    return out


def identify(tool: str, args: dict[str, Any], workspace: str = "") -> tuple[str, list[str]]:
    """(规则里的名字, 参数候选)。复合命令拆成每一段，**任何一段命中都算**。"""
    a = args or {}
    if tool == "ivyea_ops_call_tool":
        return f"ops:{a.get('name') or ''}", [""]
    if tool == "mcp_call_tool":
        return f"mcp:{a.get('server') or ''}.{a.get('tool') or ''}", [""]
    if tool == "run_command":
        cmd = re.sub(r"[ \t]+", " ", str(a.get("command") or "")).strip()
        parts = [p.strip() for p in re.split(r"&&|\|\||[;|&\n]", cmd) if p.strip()]
        return tool, [cmd, *[p for p in parts if p != cmd]]
    if tool == "web_fetch":
        return tool, [str(a.get("url") or "")]
    paths = [str(a.get("path") or "")] + [str(o.get("path") or "") for o in a.get("ops") or [] if isinstance(o, dict)]
    cands = []
    for p in [p for p in paths if p]:
        full = p if Path(p).is_absolute() else str(Path(workspace or ".") / p)
        cands.append(p)
        try:
            cands.append(str(Path(full).expanduser().resolve()))
        except OSError:
            pass
    return tool, cands or [""]


def _hit(rules: list[tuple[str, str]], name: str, cands: list[str], every: bool) -> bool:
    for pat, arg in rules:
        if not fnmatch.fnmatchcase(name, pat):
            continue
        if not arg:
            return True
        test = [fnmatch.fnmatchcase(c, arg) for c in cands]
        if (all(test) if every else any(test)):
            return True
    return False


def decide(tool: str, args: dict[str, Any], workspace: str = "") -> str:
    """deny / ask / allow / ''（没有规则管它）。"""
    rules = _load()
    if not rules:
        return ""
    name, cands = identify(tool, args, workspace)
    if _hit(rules.get("deny") or [], name, cands, every=False):
        return "deny"
    if _hit(rules.get("ask") or [], name, cands, every=False):
        return "ask"
    allow = rules.get("allow") or []
    if tool == "run_command":
        # 放行要求**每一段**都被允许：`npm test && rm -rf x` 不能因为前半段就放行
        parts = cands[1:] or cands
        if re.search(r"\$\(|`|[<>]", cands[0]) or not parts:
            return ""
        return "allow" if all(_hit(allow, name, [p], every=True) for p in parts) else ""
    if cands and all(_hit(allow, name, [c], every=True) for c in cands[:1]):
        return "allow"
    return ""
