"""程序化调用：模型写一段 Python，在沙箱里批量调用**只读**工具，只把结论带回上下文。

「11 个店铺逐个拉 30 天搜索词，只要花费前 20 的」用普通工具调用是 11 次往返，每次的
全量数据都要进上下文再被模型读一遍；在这里是一次调用，中间数据留在脚本里。

安全边界
--------
* 能调的只有只读工具、只读的 MCP、R0/R1 级板块能力。要审批的一律拒绝 —— 脚本里没法弹卡。
* Linux 上跑在 bubblewrap 里：没有网络、看不到主机文件（只有 Python 运行时和只读的工作
  目录）、环境变量清空。因此**不需要审批，只读档也能用**。
* 没有 bubblewrap（Windows / macOS / 受限容器）时退回普通子进程，那就和 run_python 一样
  要过审批、只读档不可用。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

MAX_CALLS = 200
TIMEOUT = 300
MAX_OUT = 20000
MAX_REPLY = 20 * 1024 * 1024

#: 脚本里不许调的（哪怕它们被归在只读集里）：会再起模型、会和用户交互、会递归。
_BANNED = {"dispatch_subagent", "run_script", "ask_user_question", "self_critique", "tool_search"}

_BOOT = r'''
import json, sys, traceback
_in, _out = sys.stdin, sys.stdout
sys.stdout = sys.stderr
class ToolError(Exception):
    pass
def _rpc(kind, name, args):
    _out.write(json.dumps({"kind": kind, "name": name, "args": args}, ensure_ascii=False, default=str) + "\n")
    _out.flush()
    line = _in.readline()
    if not line:
        raise ToolError("主进程已断开")
    r = json.loads(line)
    if not r.get("ok"):
        raise ToolError(str(r.get("error")))
    return r.get("value")
def ops(name, **args):
    "调用工作台能力（只读级），返回完整结果，不分页"
    return _rpc("ops", name, args)
def mcp(server, tool, **args):
    "调用只读的 MCP 工具，能解析成 JSON 就返回对象"
    return _rpc("mcp", server + "\x00" + tool, args)
def tool(name, **args):
    "调用其他只读工具，返回文本"
    return _rpc("tool", name, args)
_code = _in.readline()
try:
    exec(compile(json.loads(_code), "script.py", "exec"), {"__name__": "__main__", "ops": ops, "mcp": mcp, "tool": tool, "ToolError": ToolError})
except SystemExit:
    pass
except BaseException:
    tb = traceback.format_exc().splitlines()
    sys.stderr.write("\n".join(l for l in tb if "<string>" not in l) + "\n")
    sys.exit(1)
'''

SCHEMA: dict[str, Any] = {"type": "function", "function": {
    "name": "run_script",
    "description": "写一段 Python 批量调用只读工具并就地汇总，只有 print 的内容会回到对话。"
                   "**要对多个店铺/ASIN/关键词重复同样的查询、或要从大结果里筛选计算时用它**，比一次次调用快得多、"
                   "也不会把原始数据塞满上下文。脚本里可用：`ops(能力名, **参数)` 调工作台只读能力并拿到**完整**结果；"
                   "`mcp(服务器, 工具, **参数)`；`tool(工具名, **参数)`。失败抛 ToolError。没有网络和文件写入，"
                   "不能做任何会改数据的事。参数先用 ivyea_ops_list_tools / mcp_list_tools 查清楚。",
    "parameters": {"type": "object", "properties": {
        "code": {"type": "string", "description": "Python 代码，用 print 输出结论"},
        "timeout": {"type": "integer", "description": f"秒，默认 120，最多 {TIMEOUT}"}},
        "required": ["code"]}}}


@lru_cache(maxsize=1)
def sandbox_available() -> bool:
    """bwrap 装了不等于能用（容器里常常禁了 user namespace），真跑一下才算。"""
    exe = shutil.which("bwrap")
    if not exe or not sys.platform.startswith("linux"):
        return False
    try:
        p = subprocess.run([*_bwrap(""), sys.executable, "-I", "-c", "print(1)"], capture_output=True,
                           timeout=15, env={"PATH": "/usr/bin:/bin"}, check=False)
        return p.returncode == 0 and p.stdout.strip() == b"1"
    except (OSError, subprocess.SubprocessError):
        return False


def _bwrap(workspace: str) -> list[str]:
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
           "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "PYTHONIOENCODING", "utf-8",
           "--setenv", "LANG", "C.UTF-8", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for d in ("/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc/alternatives", "/etc/ld.so.cache",
              "/etc/localtime"):
        if os.path.islink(d):
            cmd += ["--symlink", os.readlink(d), d]
        elif os.path.exists(d):
            cmd += ["--ro-bind", d, d]
    # 解释器不在 /usr 下（venv、pyenv）时把它那棵树也挂进去
    for prefix in {sys.prefix, sys.base_prefix}:
        if prefix and not prefix.startswith("/usr") and os.path.isdir(prefix):
            cmd += ["--ro-bind", prefix, prefix]
    from . import sandbox
    ws = str(workspace or "")
    if ws and os.path.isdir(ws) and _safe_workspace(ws):
        masks = sandbox.masks(Path(ws).resolve(), "/work")
        if masks is not None:
            return [*cmd, "--ro-bind", ws, "/work", *masks, "--chdir", "/work"]
    return [*cmd, "--chdir", "/tmp"]


def _safe_workspace(ws: str) -> bool:
    """家目录、根目录、含凭据的目录不挂 —— 沙箱里读得到就等于能带回对话。"""
    from . import config, policy
    p = Path(ws).resolve()
    if p == p.parent or p == Path.home().resolve() or p == config.IVYEA_DIR.resolve():
        return False
    if p in config.IVYEA_DIR.resolve().parents or p in (Path.home() / ".ssh").resolve().parents:
        return False
    try:
        return not any(policy.is_secret_path(c) for c in p.iterdir())
    except OSError:
        return False


def _full_ops(ctx, name: str, args: dict[str, Any]) -> Any:
    """板块能力的完整结果：大结果在这里翻页拼齐，不让脚本处理半份数据。"""
    from . import ops_bridge
    if ops_bridge.version(ctx) < 2:
        raise ValueError("当前没有连接支持脚本调用的 IvyeaOps")
    prep = ops_bridge.request(ctx, "/prepare", {"name": name, "arguments": args}, timeout=30.0)
    if not prep.get("ok"):
        raise ValueError(str(prep.get("detail") or prep.get("error")))
    if prep.get("risk") not in ("R0", "R1") or prep.get("decision") != "allow":
        raise ValueError(f"「{prep.get('title') or name}」会改数据或需要审批，不能在脚本里调用")
    data = ops_bridge._follow(ctx, ops_bridge.request(
        ctx, "/call", {"name": name, "arguments": args, "wait": 20.0}, timeout=60.0))
    if not data.get("ok"):
        raise ValueError(str(data.get("detail") or data.get("error")))
    value, more = data.get("result"), data.get("truncated") or {}
    rid = more.get("result_id")
    if not rid:
        return value
    path, rows, text, off = str(more.get("path") or ""), [], "", 0
    while off is not None:
        page = ops_bridge.request(ctx, "/result", {"result_id": rid, "path": path, "offset": off}, timeout=60.0)
        if not page.get("ok"):
            raise ValueError(str(page.get("detail") or page.get("error")))
        if "rows" in page:
            rows += page["rows"]
        elif "text" in page:
            text += page["text"]
        else:
            return page.get("value", value)
        off = page.get("next_offset")
    if not rows:
        return text
    if not path:
        return rows
    node = value
    for p in path.split(".")[:-1]:
        node = node[p]
    node[path.split(".")[-1]] = rows
    return value


def _serve(ctx, req: dict[str, Any]) -> Any:
    from . import mcp_pool, tools_general
    from .agent_tools import READONLY_TOOLS, dispatch_result
    kind, name, args = str(req.get("kind")), str(req.get("name")), req.get("args") or {}
    if kind == "ops":
        return _full_ops(ctx, name, args)
    if kind == "mcp":
        server, _, tool = name.partition("\x00")
        spec = tools_general._mcp_servers().get(server)
        if not spec:
            raise ValueError(f"没有配置 MCP 服务器 {server}")
        rows, err = tools_general._mcp_tools(server)
        if err:
            raise ValueError(err)
        meta = next((t for t in rows if t.get("name") == tool), None)
        if meta is None:
            raise ValueError(f"{server} 没有工具 {tool}")
        if not mcp_pool.is_readonly(spec, meta):
            raise ValueError(f"{server}.{tool} 没有声明只读，不能在脚本里调用")
        res, err = tools_general._mcp_run(server, lambda c: c.call_tool(tool, args))
        if err:
            raise ValueError(err)
        text = tools_general._render_mcp_content(res)
        if text.startswith("[工具返回错误]"):
            raise ValueError(text)
        try:
            return json.loads(text)
        except ValueError:
            return text
    if name in _BANNED or name not in READONLY_TOOLS:
        raise ValueError(f"{name} 不是只读工具，不能在脚本里调用")
    res = dispatch_result(name, args, ctx)
    if not res.ok:
        raise ValueError(res.text)
    return res.text


def run(args: dict[str, Any], ctx: Any) -> str:
    from . import security, tools_general
    code = str(args.get("code") or "")
    if not code.strip():
        return "code 为空。"
    try:
        compile(code, "script.py", "exec")
    except SyntaxError as e:
        return f"语法错误，第 {e.lineno} 行：{e.msg}"
    try:
        limit = min(TIMEOUT, max(5, int(args.get("timeout") or 120)))
    except (TypeError, ValueError):
        limit = 120
    boxed = sandbox_available()
    if not boxed:
        ok, msg = tools_general._gate(ctx, "run_script", "运行脚本（本机没有沙箱）：\n" + code[:1500],
                                        {"command": code})
        if not ok:
            return msg + "\n（本机没有 bubblewrap 沙箱，脚本需要审批。可以改用普通的逐次调用。）"
    workspace = str(getattr(ctx, "workspace", "") or "")
    cmd = [*(_bwrap(workspace) if boxed else []), sys.executable, "-I", "-u", "-c", _BOOT]
    env = {"PATH": "/usr/bin:/bin"} if boxed else {
        k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG")}
    env["PYTHONIOENCODING"] = "utf-8"
    cancelled = getattr(ctx, "cancel_check", None) or (lambda: False)
    kw: dict[str, Any] = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with tempfile.TemporaryFile() as err:
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, env=env,
                                    cwd=None if boxed else tempfile.gettempdir(), **kw)
        except OSError as e:
            return f"脚本没能启动：{e}"
        calls, why = 0, ""
        lines: "list[bytes]" = []
        cond = threading.Condition()

        def reader() -> None:
            for raw in proc.stdout:                      # type: ignore[union-attr]
                with cond:
                    lines.append(raw)
                    cond.notify()
            with cond:
                lines.append(b"")
                cond.notify()
        threading.Thread(target=reader, name="run-script-reader", daemon=True).start()

        def send(obj: Any) -> bool:
            try:
                raw = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
                if len(raw) > MAX_REPLY:
                    raw = json.dumps({"ok": False, "error": "结果超过 20MB，请缩小范围"}).encode()
                proc.stdin.write(raw + b"\n")            # type: ignore[union-attr]
                proc.stdin.flush()                       # type: ignore[union-attr]
                return True
            except (OSError, ValueError):
                return False

        deadline = time.time() + limit
        try:
            send(code)
            while not why:
                with cond:
                    while not lines and time.time() < deadline and not cancelled():
                        cond.wait(0.2)
                    raw = lines.pop(0) if lines else None
                if raw == b"":
                    break
                if raw is None:
                    if cancelled():
                        raise KeyboardInterrupt
                    why = f"超时（>{limit}s）已终止"
                    break
                try:
                    req = json.loads(raw)
                except ValueError:
                    continue
                calls += 1
                if calls > MAX_CALLS:
                    why = f"超过 {MAX_CALLS} 次调用上限，已终止"
                    break
                try:
                    reply = {"ok": True, "value": _serve(ctx, req)}
                except KeyboardInterrupt:
                    raise
                except Exception as e:  # noqa: BLE001 —— 变成脚本里可捕获的 ToolError
                    reply = {"ok": False, "error": str(e)[:2000]}
                if not send(reply):
                    break
        finally:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=2 if not why else 0.1)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            for pipe in (proc.stdin, proc.stdout):
                try:
                    pipe.close()                         # type: ignore[union-attr]
                except OSError:
                    pass
        err.seek(0, os.SEEK_END)
        size = err.tell()
        err.seek(0)
        out = err.read(MAX_OUT * 4).decode("utf-8", "replace")
    out = security.redact_text(out)
    head = f"[脚本{'完成' if proc.returncode == 0 and not why else '未完成'}，调用工具 {calls} 次]" + (f" {why}" if why else "")
    if not out.strip():
        return head + "\n（没有输出。脚本里要用 print 把结论打印出来。）"
    if len(out) > MAX_OUT or size > MAX_OUT * 4:
        out = out[:MAX_OUT] + "\n…（输出过长已截断：在脚本里先筛选、汇总再打印）"
    return head + "\n" + out


