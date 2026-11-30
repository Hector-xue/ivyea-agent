"""工具按需加载：常用的一直挂着，其余只在用到时才挂。

59 个工具的定义约 8500 token，每一步都重发一遍。工作台里的一次对话通常只用到其中
七八个，其余既费钱又让模型在相近的工具之间选错。

* 只在嵌入 IvyeaOps 时启用；命令行照旧全量（`defer_tools` 设置可改）。
* 载入过的**跟着会话走**，下一轮直接挂上 —— 工具表是缓存前缀的一部分，反复增减
  会让缓存一直失效。
* 没挂上的工具模型照样能按名字调用（派发不看挂没挂），所以这里不会"少了能力"。
"""
from __future__ import annotations

import re
import threading
from collections import OrderedDict
from typing import Any

from . import config

#: 常驻。判据：工作台对话里高频，或者漏了会改变行为（记忆、提问、汇报）。
CORE = frozenset({
    "ivyea_ops_list_tools", "ivyea_ops_call_tool", "ivyea_ops_read_result",
    "knowledge_search", "web_search", "web_fetch",
    "read_file", "list_dir", "grep", "write_file", "edit_file", "run_command", "run_script",
    "memory_search", "memory_write", "core_memory_edit",
    "skill_search", "skill_view", "dispatch_subagent", "ask_user_question",
    "todo_write", "progress_update", "tool_search", "mcp_list_tools", "mcp_call_tool",
})

_MAX_SESSIONS = 500
_lock = threading.Lock()
_loaded: "OrderedDict[str, list[str]]" = OrderedDict()

SCHEMA: dict[str, Any] = {"type": "function", "function": {
    "name": "tool_search",
    "description": "按需载入更多工具。当前没挂出来的还有：代码检索与补丁、测试、后台命令、图片识别、"
                   "Listing/评论/主图审计、账户诊断与巡检、情景记忆、长任务、技能编写，以及各 MCP 服务器的工具等。"
                   "用一两个词描述要做的事，命中的工具会立刻挂上，下一步就能直接调用。",
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string", "description": "要做的事或工具名，如「跑测试」「图片识字」"}},
        "required": ["query"]}}}


def _name(t: dict[str, Any]) -> str:
    return str((t.get("function") or {}).get("name") or "")


def enabled(embedded: bool) -> bool:
    val = config.get_setting("defer_tools", None)
    if val is None:
        return embedded
    return str(val).strip().lower() not in ("0", "false", "off", "no", "")


def remembered(session_id: str) -> list[str]:
    with _lock:
        return list(_loaded.get(session_id or "", []))


def _remember(session_id: str, names: list[str]) -> None:
    if not session_id:
        return
    with _lock:
        have = _loaded.setdefault(session_id, [])
        have.extend(n for n in names if n not in have)
        _loaded.move_to_end(session_id)
        while len(_loaded) > _MAX_SESSIONS:
            _loaded.popitem(last=False)


def initial(all_tools: list[dict[str, Any]], session_id: str, *, light: bool = False) -> list[dict[str, Any]]:
    """这一轮开头挂哪些。顺序固定（常驻按原顺序，其后按载入先后），前缀才稳定。

    light：能自己规划的模型不挂 progress_update。评测里一个跨板块任务它自己调了 8 次
    阶段汇报，每次都是一次完整往返，而进展它在正文里本来就在说。
    """
    if light:
        all_tools = [t for t in all_tools if _name(t) != "progress_update"]
    by_name = {_name(t): t for t in all_tools}
    out = [t for t in all_tools if _name(t) in CORE and _name(t) != "tool_search"]
    out += [by_name[n] for n in remembered(session_id) if n in by_name and n not in CORE]
    return out + [SCHEMA]


_CJK = re.compile(r"[一-鿿]+")


def _terms(q: str) -> list[str]:
    q = (q or "").lower()
    out = re.findall(r"[a-z0-9_]+", q)
    for run in _CJK.findall(q):
        out += [run] if len(run) < 2 else [run[i:i + 2] for i in range(len(run) - 1)]
    return list(dict.fromkeys(out))


_MCP_NAME = re.compile(r"[^A-Za-z0-9_-]")
_mcp_names: dict[str, tuple[str, str]] = {}


def mcp_name(server: str, tool: str) -> str:
    """MCP 工具的一等名字：``mcp__服务器__工具``（各家接口只认 64 位以内的字母数字下划线）。"""
    n = f"mcp__{_MCP_NAME.sub('_', server)}__{_MCP_NAME.sub('_', tool)}"
    if len(n) > 64:
        import hashlib
        n = n[:55] + "_" + hashlib.sha1(f"{server}|{tool}".encode()).hexdigest()[:8]
    _mcp_names[n] = (server, tool)
    return n


def split_mcp(name: str) -> tuple[str, str]:
    """一等名字 → (服务器, 工具)。进程重启后表是空的，按配置里的服务器名反推。"""
    if name in _mcp_names:
        return _mcp_names[name]
    body = name[len("mcp__"):]
    for server in sorted(config.load_mcp().get("mcpServers", {}), key=len, reverse=True):
        prefix = _MCP_NAME.sub("_", server) + "__"
        if body.startswith(prefix):
            return server, body[len(prefix):]
    return body.split("__", 1)[0], body.split("__", 1)[-1]


def _mcp_matches(terms: list[str]) -> list[tuple[int, dict[str, Any]]]:
    """匹配 MCP 工具。只看**已经列过的**服务器（目录有缓存）；没列过的现列一次，连不上就跳过。"""
    from . import tools_general
    out = []
    for server in config.load_mcp().get("mcpServers", {}):
        rows, err = tools_general._mcp_tools(server)
        if err:
            continue
        for t in rows:
            n, d = str(t.get("name")).lower(), str(t.get("description") or "").lower()
            sc = sum(4 if w in n or w == server.lower() else (1 if w in d else 0) for w in terms)
            if sc:
                params = t.get("inputSchema") or {}
                if params.get("type") != "object":
                    params = {"type": "object", "properties": {}}
                out.append((sc, {"type": "function", "function": {
                    "name": mcp_name(server, str(t["name"])),
                    "description": f"[{server}] {' '.join(str(t.get('description') or '').split())[:500]}",
                    "parameters": {k: v for k, v in params.items() if not k.startswith("$")}}}))
    return out


def search(args: dict[str, Any], ctx: Any) -> str:
    from .agent_tools import TOOL_SCHEMAS
    query = str(args.get("query") or "").strip()
    terms = _terms(query)
    if not terms:
        return "query 为空：说说要做什么。"
    live = getattr(ctx, "live_tools", None)
    have = {_name(t) for t in live} if isinstance(live, list) else {_name(t) for t in TOOL_SCHEMAS}
    scored = []
    for t in TOOL_SCHEMAS:
        n = _name(t)
        if n in have or n == "tool_search":
            continue
        desc = str(t["function"].get("description") or "").lower()
        sc = sum(4 if w in n else (1 if w in desc else 0) for w in terms)
        if sc:
            scored.append((sc, n, t))
    scored.sort(key=lambda x: (-x[0], x[1]))
    if getattr(ctx, "allowed_tools", None) is None:
        for sc, t in _mcp_matches(terms):
            if _name(t) not in have:
                scored.append((sc, _name(t), t))
        scored.sort(key=lambda x: (-x[0], x[1]))
    top = [x for x in scored[:5] if x[0] * 2 >= scored[0][0]]
    if not top:
        already = [n for n in have if any(w in n for w in terms)]
        return ("没有匹配的工具。" + (f"已经挂着的相关工具：{'、'.join(sorted(already))}。" if already else "")
                + "工作台功能用 ivyea_ops_list_tools 搜，外部 MCP 用 mcp_list_tools 搜。")
    if isinstance(live, list):
        live.extend(t for _, _, t in top)
    # MCP 工具不跨轮记：目录会变，下一轮按名字也照样调得到
    _remember(getattr(ctx, "session_id", "") or "", [n for _, n, _ in top if not n.startswith("mcp__")])
    return "已载入，下一步可直接调用：\n" + "\n".join(
        f"- {n}：{str(t['function'].get('description') or '')[:160]}" for _, n, t in top)
