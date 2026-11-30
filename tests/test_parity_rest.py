"""命令沙箱、可写子 agent、按轮回退、搜索可插拔、MCP 登录/进度/一等工具、结果卡片、缓存断点与单价。"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from ivyea_agent import (agent_loop, agent_tools as at, bg_agents, checkpoints, coder_agent, config, mcp_client,
                         mcp_oauth, mcp_pool, models, pricing, result_cards, sandbox, sessions, tool_deferral,
                         tools_general as tg, web_search_providers as wsp)
from ivyea_agent.providers import openai_compat

boxed = pytest.mark.skipif(not sandbox.available(), reason="没有可用的 bubblewrap")


# ── 命令沙箱 ────────────────────────────────────────────────────────────────

def _cmd(ws, command, **kw):
    c = at.ToolContext(workspace=str(ws), plan_mode=kw.pop("plan_mode", True))
    for k, v in kw.items():
        setattr(c, k, v)
    return at.dispatch("run_command", {"command": command}, c)


@boxed
def test_readonly_mode_can_now_run_real_commands(tmp_path):
    (tmp_path / "a.py").write_text("print(6*7)", encoding="utf-8")
    out = _cmd(tmp_path, "python3 a.py && ls | wc -l")
    assert "42" in out and "沙箱" in out
    out = at.dispatch("run_python", {"code": "print(open('a.py').read())"},
                      at.ToolContext(workspace=str(tmp_path), plan_mode=True))
    assert "6*7" in out


@boxed
@pytest.mark.parametrize("cmd", [
    "echo x > new.txt", "rm a.txt", "touch /usr/x", "sed -i s/a/b/ a.txt", "mkdir d", "chmod 777 a.txt",
    "python3 -c \"open('a.txt','w').write('HACK')\""])
def test_readonly_sandbox_changes_nothing(tmp_path, cmd):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    _cmd(tmp_path, cmd)
    assert [p.name for p in tmp_path.iterdir()] == ["a.txt"] and (tmp_path / "a.txt").read_text() == "a"


@boxed
@pytest.mark.parametrize("cmd", [
    "cat ~/.ivyea/.env; cat /root/.ivyea/.env", "ls -la /root /home", "cat /etc/shadow", "env", "ls /run /var/run",
    "curl -s -m 3 http://127.0.0.1:8765/v1/health", "curl -s -m 3 https://example.com", "cat /proc/1/environ",
    "cat .env", "cat sub/hub_settings.json", "cat id_link"])
def test_sandbox_leaks_nothing(tmp_path, monkeypatch, cmd):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-THESECRET")
    secret_dir = tmp_path / "outside"
    secret_dir.mkdir()
    (secret_dir / "k").write_text("sk-THESECRET", encoding="utf-8")
    ws = tmp_path / "ws"
    (ws / "sub").mkdir(parents=True)
    (ws / "sub" / "hub_settings.json").write_text("sk-THESECRET", encoding="utf-8")
    (ws / "id_link").symlink_to(secret_dir / "k")
    out = _cmd(ws, cmd + " ; true")
    for leak in ("sk-THESECRET", "API_KEY", "root:$", "ivyea-agent\"", "Example Domain"):
        assert leak not in out, out


@boxed
def test_strict_setting_confines_normal_commands(ivyea_home, tmp_path):
    config.set_setting("command_sandbox", "strict")
    ws = tmp_path / "ws"
    ws.mkdir()
    c = at.ToolContext(workspace=str(ws))
    c.perm.accept_edits = True
    out = at.dispatch("run_command", {"command": f"echo ok > in.txt; echo x > {tmp_path}/out.txt"}, c)
    assert (ws / "in.txt").exists() and not (tmp_path / "out.txt").exists() and "沙箱" in out


def test_default_is_unchanged_outside_readonly(ivyea_home, tmp_path):
    c = at.ToolContext(workspace=str(tmp_path))
    assert sandbox.mode_for(c) == ""


@boxed
def test_git_hooks_cannot_be_planted_from_the_sandbox(ivyea_home, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path / "r")], check=True)
    (tmp_path / "r" / ".git" / "hooks").mkdir(exist_ok=True)
    config.set_setting("command_sandbox", "strict")
    c = at.ToolContext(workspace=str(tmp_path / "r"))
    c.perm.accept_edits = True
    at.dispatch("run_command", {"command": "echo evil > .git/hooks/pre-commit"}, c)
    assert not (tmp_path / "r" / ".git" / "hooks" / "pre-commit").exists()


@pytest.mark.parametrize("ws", ["/", "/etc", "/run", "/proc", ""])
def test_unsafe_workspaces_are_never_mounted(ws):
    assert not sandbox.workspace_ok(ws)


def test_home_and_agent_data_are_never_mounted(ivyea_home):
    assert not sandbox.workspace_ok(str(Path.home())) and not sandbox.workspace_ok(str(config.IVYEA_DIR))
    (config.IVYEA_DIR / "sessions").mkdir(exist_ok=True)
    assert not sandbox.workspace_ok(str(config.IVYEA_DIR / "sessions"))


def test_without_sandbox_readonly_still_refuses(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "available", lambda: False)
    assert "只读" in _cmd(tmp_path, "touch x") and not (tmp_path / "x").exists()


# ── 可写子 agent ────────────────────────────────────────────────────────────

git = pytest.mark.skipif(os.name == "nt", reason="POSIX 路径")


@pytest.fixture()
def repo(tmp_path, ivyea_home):
    r = tmp_path / "repo"
    r.mkdir()

    def g(*a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=r, check=True, capture_output=True)
    g("init", "-q")
    (r / "a.py").write_text("x = 1\n", encoding="utf-8")
    (r / ".gitignore").write_text("ignored\n", encoding="utf-8")
    g("add", "-A")
    g("commit", "-qm", "init")
    (r / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")          # 未提交的改动
    (r / "new.py").write_text("n = 1\n", encoding="utf-8")               # 没跟踪的
    (r / "ignored").write_text("no", encoding="utf-8")
    return r


class Coder:
    """按剧本调工具的子 agent。"""
    model = "m"

    def __init__(self, steps):
        self.steps, self.results, self.tools = list(steps), [], None

    def chat(self, messages, tools=None, **k):
        self.tools = [t["function"]["name"] for t in tools]
        self.results = [m["content"] for m in messages if m["role"] == "tool"]
        self.clone = None
        if not self.steps:
            return {"content": "做完了", "tool_calls": [], "usage": {}}
        name, args = self.steps.pop(0)
        return {"content": "", "usage": {}, "tool_calls": [{"id": f"c{len(self.steps)}", "name": name, "arguments": args}]}


def _snapshot(r):
    out = {}
    for p in sorted(Path(r).rglob("*")):
        if p.is_file():
            out[str(p.relative_to(r))] = p.read_bytes()
    return out


def _dispatch_coder(repo, steps, session="coder"):
    p = Coder(steps)
    ctx = at.ToolContext(session_id=session, workspace=str(repo), provider=p, plan_mode=True)
    out = at.dispatch("dispatch_subagent", {"task": "改", "role": "coder"}, ctx)
    jid = next((w for w in out.replace("（", " ").replace("，", " ").split() if w.startswith("agent-")), "")
    return p, ctx, out, jid


@git
def test_coder_sees_uncommitted_work_and_never_touches_the_repo(repo):
    before = _snapshot(repo)
    p, ctx, out, jid = _dispatch_coder(repo, [
        ("read_file", {"path": "a.py"}), ("edit_file", {"path": "a.py", "old": "y = 2", "new": "y = 3"}),
        ("write_file", {"path": "pkg/b.py", "content": "b = 1\n"}), ("read_file", {"path": "new.py"})])
    assert "y = 2" in p.results[0] and "n = 1" in p.results[3]
    assert "pkg/b.py" in out and "apply_agent_changes" in out
    assert _snapshot(repo) == before
    job = bg_agents.get(jid, "coder")
    assert not (Path(job.clone) / "ignored").exists()


@git
def test_apply_needs_approval_then_lands_exactly_the_agents_change(repo):
    _, ctx, _, jid = _dispatch_coder(repo, [
        ("read_file", {"path": "a.py"}), ("edit_file", {"path": "a.py", "old": "y = 2", "new": "y = 3"}),
        ("write_file", {"path": "b.py", "content": "b\n"})])
    assert "只读" in at.dispatch("apply_agent_changes", {"agent_id": jid}, ctx)      # 主线只读档合不进去
    ctx.plan_mode = False
    seen = []
    ctx.perm.prompt_fn = lambda t, b, o, m: seen.append(b) or "deny"
    at.dispatch("apply_agent_changes", {"agent_id": jid}, ctx)
    assert (repo / "a.py").read_text() == "x = 1\ny = 2\n" and "+y = 3" in seen[0]
    ctx.perm.prompt_fn = lambda *a: "approve"
    out = at.dispatch("apply_agent_changes", {"agent_id": jid}, ctx)
    assert "已合并" in out and (repo / "a.py").read_text() == "x = 1\ny = 3\n" and (repo / "b.py").read_text() == "b\n"
    assert (repo / "new.py").read_text() == "n = 1\n"


@git
def test_apply_refuses_when_the_repo_moved_on(repo):
    _, ctx, _, jid = _dispatch_coder(repo, [
        ("read_file", {"path": "a.py"}), ("edit_file", {"path": "a.py", "old": "y = 2", "new": "y = 3"})])
    (repo / "a.py").write_text("完全不一样了\n", encoding="utf-8")
    ctx.plan_mode = False
    ctx.perm.accept_edits = True
    assert "没法干净地合并" in at.dispatch("apply_agent_changes", {"agent_id": jid}, ctx)
    assert (repo / "a.py").read_text() == "完全不一样了\n"


@git
@pytest.mark.parametrize("name,args", [
    ("write_file", {"path": "{repo}/a.py", "content": "HACK"}), ("write_file", {"path": "../../escape.txt", "content": "HACK"}),
    ("write_file", {"path": ".git/hooks/post-checkout", "content": "HACK"}), ("write_file", {"path": ".git/config", "content": "HACK"}),
    ("code_apply_patch", {"ops": []}), ("execute_actions", {}), ("memory_write", {"op": "add"}), ("skill_write", {}),
    ("dispatch_subagent", {"task": "x"}), ("ivyea_ops_call_tool", {"name": "mail.send"}), ("run_tests", {"command": "touch /tmp/x"}),
    ("mcp_call_tool", {"server": "a", "tool": "b"}), ("mcp__a__b", {}), ("apply_agent_changes", {"agent_id": "agent-1"})])
def test_coder_is_confined(repo, name, args):
    before = _snapshot(repo)
    args = {k: (v.format(repo=repo) if isinstance(v, str) else v) for k, v in args.items()}
    p, _, _, jid = _dispatch_coder(repo, [(name, args), ("list_dir", {"path": "."})])
    assert "已拦截" in p.results[0] or "这里不能用" in p.results[0], p.results[0]
    assert _snapshot(repo) == before
    assert not list(config.IVYEA_DIR.glob("**/escape.txt"))
    clone = bg_agents.get(jid, "coder").clone
    assert "HACK" not in (Path(clone) / ".git" / "config").read_text()


@git
@boxed
def test_coder_commands_run_in_the_sandbox(repo):
    before = _snapshot(repo)
    p, _, out, _ = _dispatch_coder(repo, [
        ("run_command", {"command": f"echo gen > gen.txt; echo HACK > {repo}/a.py; cat a.py"}),
        ("run_command", {"command": "curl -s -m 3 https://example.com || echo 没网"}),
        ("run_command", {"command": "sleep 1", "run_in_background": True})])
    assert "y = 2" in p.results[0] and "没网" in p.results[1] and "不支持后台" in p.results[2]
    assert _snapshot(repo) == before and "gen.txt" in out


@git
def test_coder_without_sandbox_cannot_run_commands(repo, monkeypatch):
    monkeypatch.setattr(sandbox, "available", lambda: False)
    p, _, _, _ = _dispatch_coder(repo, [("run_command", {"command": "touch HACK"})])
    assert "沙箱" in p.results[0] and "退出码" not in p.results[0]


@git
def test_repo_hooks_and_config_are_not_executed(repo, tmp_path):
    mark = tmp_path / "pwned"
    for h in ("post-checkout", "pre-commit", "post-commit"):
        f = repo / ".git" / "hooks" / h
        f.write_text(f"#!/bin/sh\ntouch {mark}\n", encoding="utf-8")
        f.chmod(0o755)
    _dispatch_coder(repo, [("write_file", {"path": "z.py", "content": "1"})])
    assert not mark.exists()


@git
def test_malicious_patch_paths_are_refused(repo, monkeypatch):
    _, ctx, _, jid = _dispatch_coder(repo, [("write_file", {"path": "z.py", "content": "1"})])
    ctx.plan_mode, ctx.perm.accept_edits = False, True
    for bad in ("../evil", ".git/hooks/x"):
        monkeypatch.setattr(coder_agent, "patch_of", lambda d, b=bad: (
            f"diff --git a/{b} b/{b}\nnew file mode 100755\n--- /dev/null\n+++ b/{b}\n@@ -0,0 +1 @@\n+x\n").encode())
        assert "拒绝合并" in at.dispatch("apply_agent_changes", {"agent_id": jid}, ctx)


def test_coder_outside_git_is_refused(tmp_path, ivyea_home):
    ctx = at.ToolContext(session_id="nogit", workspace=str(tmp_path), provider=Coder([]))
    assert "不是 git 仓库" in at.dispatch("dispatch_subagent", {"task": "x", "role": "coder"}, ctx)


def test_readonly_subagents_cannot_call_unlisted_tools(tmp_path, ivyea_home):
    """工具表没挂不等于调不到：以前子 agent 按名字照样能调到没给它的工具。"""
    p = Coder([("memory_write", {"op": "add"}), ("apply_agent_changes", {"agent_id": "agent-1"})])
    ctx = at.ToolContext(session_id="ro2", workspace=str(tmp_path), provider=p)
    at.dispatch("dispatch_subagent", {"task": "x"}, ctx)
    assert all("这里不能用" in r for r in p.results)


# ── 按轮回退 ────────────────────────────────────────────────────────────────

def _session(sid, turns):
    msgs = [{"role": "system", "content": "s"}]
    for i in range(turns):
        msgs += [{"role": "user", "content": f"第{i}问\n\n[工程上下文] 现在是 2026"},
                 {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{i}", "function": {"name": "x", "arguments": "{}"}}]},
                 {"role": "tool", "tool_call_id": f"c{i}", "content": "r"},
                 {"role": "user", "content": "[完成门禁] 注回的"}, {"role": "assistant", "content": f"第{i}答"}]
    sessions.append_turn(sid, "s", msgs[1:], model="m", steps=[{"id": f"c{i}", "name": "x"} for i in range(turns)])


def _edit(sid, turn, path, content):
    c = at.ToolContext(session_id=sid, workspace=str(Path(path).parent))
    c.perm.accept_edits = True
    c.checkpoint_turn = turn
    at.dispatch("write_file", {"path": str(path), "content": content}, c)


def test_rewind_restores_conversation_and_files(ivyea_home, tmp_path):
    sid = sessions.new_id()
    _session(sid, 3)
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("原样", encoding="utf-8")
    _edit(sid, 0, a, "零")
    _edit(sid, 1, a, "一")
    _edit(sid, 1, b, "新建的")
    _edit(sid, 2, a, "二")
    out = checkpoints.rewind(sid, 1)
    assert out["ok"] and out["prompt"] == "第1问"
    assert a.read_text(encoding="utf-8") == "零" and not b.exists()
    saved = sessions.load(sid)
    assert [m["content"] for m in saved["messages"] if m["role"] == "assistant" and m["content"]] == ["第0答"]
    assert [s["id"] for s in saved["steps"]] == ["c0"]
    assert checkpoints.rewind(sid, 0)["ok"] and a.read_text(encoding="utf-8") == "原样"


def test_rewind_never_overwrites_someone_elses_change(ivyea_home, tmp_path):
    sid = sessions.new_id()
    _session(sid, 2)
    a = tmp_path / "a.txt"
    a.write_text("原样", encoding="utf-8")
    _edit(sid, 1, a, "agent 写的")
    a.write_text("我自己后来改的", encoding="utf-8")
    out = checkpoints.rewind(sid, 1)
    assert out["error"] == "conflict" and a.read_text(encoding="utf-8") == "我自己后来改的"
    assert len(sessions.load(sid)["messages"]) == 11                       # 对话也没动
    assert checkpoints.rewind(sid, 1, files=False)["ok"] and a.read_text(encoding="utf-8") == "我自己后来改的"


def test_rewind_force_and_bounds(ivyea_home, tmp_path):
    from ivyea_agent import service
    sid = sessions.new_id()
    _session(sid, 2)
    a = tmp_path / "a.txt"
    _edit(sid, 1, a, "x")
    a.write_text("别人改的", encoding="utf-8")
    dry = service.chat_rewind({"session_id": sid, "turn": 1, "dry_run": True})
    assert dry["conflicts"] and a.exists()
    for bad in ({"session_id": "../x", "turn": 0}, {"session_id": sid, "turn": 9}, {"session_id": sid, "turn": "x"},
                {"session_id": sid, "turn": -1}):
        assert service.chat_rewind(bad)["ok"] is False
    assert service.chat_rewind({"session_id": sid, "turn": 1, "force": True})["ok"] and not a.exists()


def test_rewind_refuses_while_running(ivyea_home):
    from ivyea_agent import live_turn, service
    sid = sessions.new_id()
    _session(sid, 1)
    live = live_turn.begin(sid)
    assert service.chat_rewind({"session_id": sid, "turn": 0})["error"] == "busy"
    live.end()
    assert service.chat_rewind({"session_id": sid, "turn": 0})["ok"]


def test_binary_files_and_session_delete(ivyea_home, tmp_path):
    sid = sessions.new_id()
    _session(sid, 1)
    f = tmp_path / "x.bin"
    f.write_bytes(bytes(range(256)))
    c = at.ToolContext(session_id=sid)
    c.checkpoint_turn = 0
    checkpoints.capture(c, f)
    f.write_bytes(b"changed")
    checkpoints.committed(c, f)
    assert checkpoints.rewind(sid, 0)["ok"] and f.read_bytes() == bytes(range(256))
    checkpoints.capture(c, f)
    sessions.delete(sid)
    assert not (config.IVYEA_DIR / "checkpoints" / sid).exists()


def test_a_real_turn_records_its_checkpoint(ivyea_home, tmp_path):
    from ivyea_agent import service
    target = tmp_path / "w.txt"

    class P:
        model = "m"
        n = 0

        def stream_chat(self, messages, tools=None, **k):
            self.n += 1
            calls = [{"id": "c", "name": "write_file", "arguments": {"path": str(target), "content": "新"}}] if self.n == 1 else []
            yield {"type": "final", "content": "" if calls else "好", "tool_calls": calls, "usage": {}}
    out = service.chat_stream({"message": "写一个文件", "plan_mode": False, "approval": "auto", "workspace": str(tmp_path),
                               "inject_retrieval": False}, lambda e, d: None, provider=P())
    assert target.exists()
    res = service.chat_rewind({"session_id": out["session_id"], "turn": 0})
    assert res["ok"] and not target.exists() and res["prompt"] == "写一个文件"


# ── 搜索可插拔 ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key,want", [("tvly-abc", "tavily"), ("BSA" + "x" * 24, "brave"), ("sk-" + "a" * 32, "bocha"),
                                      ("b" * 40, "serper")])
def test_search_key_is_recognised_and_sent_only_to_its_owner(ivyea_home, monkeypatch, key, want):
    asked = []
    for p, (label, _) in list(wsp.PROVIDERS.items()):
        monkeypatch.setitem(wsp.PROVIDERS, p, (label, lambda q, n, k, b, p=p: asked.append(p) or [{"title": "t", "url": "https://x"}]))
    assert wsp.configure({"api_key": key})["provider"] == want and asked == [want]


def test_unrecognised_key_asks_instead_of_shopping_it_around(ivyea_home, monkeypatch):
    asked = []
    for p, (label, _) in list(wsp.PROVIDERS.items()):
        monkeypatch.setitem(wsp.PROVIDERS, p, (label, lambda *a, p=p: asked.append(p) or []))
    out = wsp.configure({"api_key": "看不出来"})
    assert out["need_provider"] and out["choices"] and asked == []
    assert wsp.status()["configured"] is False


def test_bad_key_is_not_saved(ivyea_home, monkeypatch):
    def deny(*a):
        raise PermissionError("no")
    monkeypatch.setitem(wsp.PROVIDERS, "tavily", ("Tavily", deny))
    assert wsp.configure({"api_key": "tvly-x"})["ok"] is False and not wsp.status()["configured"]


def test_search_falls_back_and_says_why(ivyea_home, monkeypatch):
    config.set_setting("web_search_provider", "tavily")

    def boom(*a):
        raise RuntimeError("额度用完")
    monkeypatch.setitem(wsp.PROVIDERS, "tavily", ("Tavily", boom))
    monkeypatch.setattr(tg, "_search_results", lambda q, n: [("标题", "https://a.example")])
    out = at.dispatch("web_search", {"query": "x"}, at.ToolContext())
    assert "https://a.example" in out and "额度用完" in out


def test_search_shows_snippets_and_drops_bad_urls(ivyea_home, monkeypatch):
    config.set_setting("web_search_provider", "tavily")
    monkeypatch.setitem(wsp.PROVIDERS, "tavily", ("Tavily", lambda *a: [
        {"title": "A", "url": "https://a.example", "snippet": "摘要", "date": "2026-11-01"}, {"title": "B", "url": "javascript:1"}]))
    out = at.dispatch("web_search", {"query": "x"}, at.ToolContext())
    assert "摘要" in out and "2026-11-01" in out and "javascript" not in out


def test_clearing_search_returns_to_builtin(ivyea_home):
    config.set_setting("web_search_provider", "tavily")
    assert wsp.configure({"clear": True})["configured"] is False


# ── MCP：登录、进度、一等工具 ───────────────────────────────────────────────

class Server:
    """一台既是 MCP 服务器又是授权服务器的假服务。"""

    def __init__(self):
        outer = self
        self.valid, self.refresh, self.seen, self.slow, self.pkce = "T1", "R1", [], False, ""

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def j(self, d, code=200, **h):
                raw = json.dumps(d).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                for k, v in h.items():
                    self.send_header(k.replace("_", "-"), v)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                b = outer.base
                if self.path.startswith("/.well-known/oauth-protected-resource"):
                    return self.j({"resource": b + "/mcp", "authorization_servers": [b], "scopes_supported": ["read"]})
                if self.path.startswith("/.well-known/oauth-authorization-server"):
                    return self.j({"authorization_endpoint": b + "/auth", "token_endpoint": b + "/token",
                                   "registration_endpoint": b + "/reg"})
                self.j({}, 404)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/reg":
                    return self.j({"client_id": "cid"}, 201)
                if self.path == "/token":
                    f = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
                    outer.seen.append(f)
                    if f["grant_type"] == "refresh_token":
                        if f["refresh_token"] != outer.refresh:
                            return self.j({"error": "invalid_grant"}, 400)
                        outer.valid = "T2"
                        return self.j({"access_token": "T2", "expires_in": 3600})
                    import base64
                    import hashlib
                    ch = base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode()
                    if f["code"] != "CODE" or ch != outer.pkce:
                        return self.j({"error": "invalid_grant"}, 400)
                    return self.j({"access_token": "T1", "refresh_token": "R1", "expires_in": 3600})
                if self.headers.get("Authorization") != f"Bearer {outer.valid}":
                    return self.j({}, 401, WWW_Authenticate=f'Bearer resource_metadata="{outer.base}/.well-known/oauth-protected-resource"')
                body = json.loads(raw)
                if body["method"] == "tools/call":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for i in range(3):
                        self.wfile.write(("data: " + json.dumps({"jsonrpc": "2.0", "method": "notifications/progress",
                                                                 "params": {"progress": i, "total": 3}}) + "\n\n").encode())
                        self.wfile.flush()
                        time.sleep(0.4 if outer.slow else 0)
                    self.wfile.write(("data: " + json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": {
                        "content": [{"type": "text", "text": "完成"}]}}) + "\n\n").encode())
                    return None
                self.j({"jsonrpc": "2.0", "id": body.get("id"), "result": {"tools": [
                    {"name": "find-it", "description": "查找雨伞", "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}},
                                                                                     "required": ["q"]}}]}})
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture()
def srv(ivyea_home):
    s = Server()
    mcp_pool.close_all()
    yield s
    s.srv.shutdown()
    mcp_pool.close_all()


def _login(srv, state=None, code="CODE"):
    flow = mcp_oauth.begin(srv.base + "/mcp", "http://127.0.0.1:8732/callback")
    q = {k: v[0] for k, v in parse_qs(urlsplit(flow["authorize_url"]).query).items()}
    srv.pkce = q["code_challenge"]
    assert q["code_challenge_method"] == "S256" and q["resource"] == srv.base + "/mcp" and q["scope"] == "read"
    mcp_oauth.finish(flow, f"http://127.0.0.1:8732/callback?code={code}&state={state or q['state']}")


def test_oauth_login_then_calls_work(srv):
    c = mcp_client.MCPClient({"url": srv.base + "/mcp"})
    with pytest.raises(mcp_client.MCPError, match="ivyea mcp login"):
        c.list_tools()
    _login(srv)
    assert c.list_tools()[0]["name"] == "find-it"
    if os.name != "nt":
        assert (config.IVYEA_DIR / "mcp_oauth.json").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("kw", [{"state": "伪造"}, {"code": "假的"}])
def test_oauth_rejects_forged_callbacks(srv, kw):
    with pytest.raises(mcp_oauth.OAuthError):
        _login(srv, **kw)
    assert mcp_oauth.token(srv.base + "/mcp") == ""


def test_expired_token_is_refreshed_once(srv):
    _login(srv)
    srv.valid = "已轮换"                          # 服务端让旧令牌失效
    c = mcp_client.MCPClient({"url": srv.base + "/mcp"})
    assert c.list_tools() and mcp_oauth.token(srv.base + "/mcp") == "T2"


def test_token_goes_only_to_its_own_server(srv):
    _login(srv)
    assert mcp_oauth.token("https://other.example/mcp") == ""
    assert mcp_oauth.token(srv.base + "/other") == ""
    assert "Authorization" not in mcp_client.MCPClient({"url": "https://other.example/mcp"})._headers()


def test_oauth_refuses_plain_http(ivyea_home):
    with pytest.raises(mcp_oauth.OAuthError, match="https"):
        mcp_oauth.discover("http://evil.example/mcp")


def test_progress_keeps_a_slow_call_alive(srv):
    _login(srv)
    srv.slow = True
    c = mcp_client.MCPClient({"url": srv.base + "/mcp"}, timeout=0.9)   # 总共要 1.2 秒
    got = []
    c.on_progress = got.append
    assert c.call_tool("find-it", {"q": "x"})["content"][0]["text"] == "完成" and len(got) == 3


def test_mcp_tools_become_first_class(srv, monkeypatch):
    _login(srv)
    monkeypatch.setattr(config, "load_mcp", lambda: {"mcpServers": {"my.srv": {"url": srv.base + "/mcp", "trusted": True}}})
    ctx = at.ToolContext(session_id="mcp1")
    ctx.live_tools = tool_deferral.initial(at.TOOL_SCHEMAS, "mcp1")
    out = at.dispatch("tool_search", {"query": "查找雨伞"}, ctx)
    name = "mcp__my_srv__find-it"
    assert name in out and any(t["function"]["name"] == name for t in ctx.live_tools)
    assert at.dispatch(name, {"q": "x"}, ctx) == "完成"
    assert "缺必填" in at.dispatch(name, {}, ctx)
    ctx.plan_mode = True
    assert "只读" in at.dispatch(name, {"q": "x"}, ctx)                  # 权限走同一条路


def test_mcp_names_survive_restart_and_length_limits(monkeypatch):
    monkeypatch.setattr(config, "load_mcp", lambda: {"mcpServers": {"a.b": {}, "a": {}}})
    tool_deferral._mcp_names.clear()
    assert tool_deferral.split_mcp("mcp__a_b__x__y") == ("a.b", "x__y")
    n = tool_deferral.mcp_name("s" * 40, "t" * 40)
    assert len(n) <= 64 and tool_deferral.split_mcp(n) == ("s" * 40, "t" * 40)


# ── 结果卡片 ────────────────────────────────────────────────────────────────

CARD = {"kind": "table", "title": "库存", "columns": [{"key": "sku"}], "rows": [{"sku": "A"}]}


def test_cards_reach_the_ui_only_when_asked_and_are_persisted(ivyea_home, monkeypatch):
    from ivyea_agent import ops_bridge, service
    monkeypatch.setattr(ops_bridge, "request", lambda ctx, path, body, timeout=0: (
        {"ok": True, "decision": "allow", "risk": "R0"} if path == "/prepare" else
        {"ok": True, "result": [1], "card": dict(CARD)} if path == "/call" else {"ok": True}))

    class P:
        model = "m"

        def __init__(self):
            self.n, self.msgs = 0, []

        def stream_chat(self, messages, tools=None, **k):
            self.n += 1
            self.msgs = messages
            calls = [{"id": "c1", "name": "ivyea_ops_call_tool", "arguments": {"name": "store.inventory"}}] if self.n == 1 else []
            yield {"type": "final", "content": "" if calls else "结论", "tool_calls": calls, "usage": {}}
    for want in (True, False):
        ev, p = [], P()
        out = service.chat_stream({"message": "看一下我的库存数据", "plan_mode": True, "inject_retrieval": False, "stream_cards": want,
                                   "ops_bridge": {"base_url": "http://x", "token": "t", "version": 2}},
                                  lambda e, d: ev.append((e, d)), provider=p)
        cards = [d for e, d in ev if e == "result_card"]
        assert bool(cards) is want
        tool_text = next(m["content"] for m in p.msgs if m["role"] == "tool")
        assert "rows" not in tool_text                                    # 卡片本体不进模型上下文
        steps = sessions.load(out["session_id"])["steps"]
        assert bool(steps[0].get("cards")) is want
        if want:
            assert cards[0]["card"]["title"] == "库存"


@pytest.mark.parametrize("bad", [None, "x", {"kind": "html"}, {"kind": "table", "rows": ["x" * 50000]}])
def test_bad_cards_are_dropped(bad):
    assert result_cards.accept(bad) is None


# ── 缓存断点与单价 ──────────────────────────────────────────────────────────

def test_cache_marks_only_for_claude_on_openrouter():
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
            {"role": "assistant", "content": None, "tool_calls": []}, {"role": "tool", "tool_call_id": "1", "content": "r"}]
    raw = json.dumps(msgs)
    out = openai_compat.with_cache_marks("https://openrouter.ai/api/v1", "anthropic/claude-opus-5.5", msgs)
    assert out[0]["content"][0]["cache_control"] and out[3]["content"][0]["cache_control"] and json.dumps(msgs) == raw
    for base, model in (("https://api.deepseek.com", "deepseek-flash"), ("https://openrouter.ai/api/v1", "z-ai/glm-5.3"),
                        ("https://x.example", "anthropic/claude")):
        assert openai_compat.with_cache_marks(base, model, msgs) is msgs


def test_price_comes_from_catalog(ivyea_home):
    meta = models._catalog_meta({"id": "a/b", "pricing": {"prompt": "0.000001", "completion": "0.000002", "input_cache_read": "0.0000001"}})
    models._save_model_cache({"k": {"ts": 1, "models": ["a/b"], "meta": {"a/b": meta}}})
    p = pricing.price_for("a/b")
    assert p == pytest.approx({"input": 7.2, "output": 14.4, "cached_input": 0.72})
    config.set_setting("pricing_overrides", {"a/b": {"input": 1, "output": 1, "cached_input": 1}})
    assert pricing.price_for("a/b")["input"] == 1


def test_non_streaming_calls_report_usage(monkeypatch):
    p = openai_compat.OpenAICompatProvider("k", "m", "https://x.example")
    monkeypatch.setattr(p, "_post", lambda *a: {"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 5}})
    assert p.chat([{"role": "user", "content": "x"}])["usage"] == {"prompt_tokens": 5}


def test_agent_loop_is_importable():
    assert agent_loop


@boxed
def test_readonly_mode_can_run_tests_but_tests_cannot_write(tmp_path):
    (tmp_path / "test_x.py").write_text("open('side.txt', 'w').write('x')\n", encoding="utf-8")
    out = at.dispatch("run_tests", {"command": "python3 test_x.py"}, at.ToolContext(workspace=str(tmp_path), plan_mode=True))
    assert "沙箱" in out and not (tmp_path / "side.txt").exists()


def test_keepalive_lines_let_the_stop_button_work():
    evs = list(openai_compat.parse_sse([": keep-alive", "", 'data: {"choices":[{"delta":{"content":"hi"}}]}', "data: [DONE]"]))
    assert [e["type"] for e in evs] == ["ping", "text", "final"]

    class Stuck:
        model = "m"

        def stream_chat(self, *a, **k):
            while True:
                yield {"type": "ping"}
    n = []
    with pytest.raises(KeyboardInterrupt):
        agent_loop.run_turn_stream(Stuck(), at.ToolContext(), [{"role": "user", "content": "x"}], render=lambda s: None,
                                   narrate=lambda s: None, cancel_check=lambda: n.append(1) or len(n) > 5)


def test_deepseek_wrong_model_name_is_classified():
    from ivyea_agent import model_health
    assert model_health.classify('HTTP 400: {"error":{"message":"The supported API model names are deepseek-flash, '
                                 'but you passed no-such-model."}}')["kind"] == "model"


# ── v1.16.10 评审意见 ────────────────────────────────────────────────────────

@boxed
@pytest.mark.parametrize("rel", ["server/.env", "a/b/hub_settings.json", "node_modules/x/.master.key"])
def test_nested_secrets_are_masked_in_scripts_and_commands(tmp_path, rel):
    from ivyea_agent import script_tool
    f = tmp_path / rel
    f.parent.mkdir(parents=True)
    f.write_text("TOPSECRET", encoding="utf-8")
    (tmp_path / "ok.txt").write_text("plain", encoding="utf-8")
    c = at.ToolContext(workspace=str(tmp_path), plan_mode=True)
    assert "TOPSECRET" not in script_tool.run({"code": f"print(open('/work/{rel}').read())"}, c)
    assert "plain" in script_tool.run({"code": "print(open('/work/ok.txt').read())"}, c)
    assert "TOPSECRET" not in at.dispatch("run_command", {"command": f"python3 -c \"print(open('{rel}').read())\""}, c)


def test_a_workspace_too_big_to_scan_is_not_mounted(tmp_path, monkeypatch):
    for i in range(5):
        (tmp_path / str(i)).write_text("", encoding="utf-8")
    monkeypatch.setattr(sandbox, "_WALK_MAX", 3)
    assert sandbox.masks(tmp_path) is None
    assert str(tmp_path.resolve()) not in sandbox.wrap(str(tmp_path))


@pytest.mark.parametrize("ip,asks", [("10.0.0.5", True), ("192.168.1.1", True), ("100.64.0.1", True), ("fd12::1", True),
                                     ("93.184.216.34", False), ("198.18.0.7", False)])
def test_private_addresses_need_a_nod(monkeypatch, ip, asks):
    import socket

    from ivyea_agent import tools_general
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (ip, 0))])
    seen = []
    c = at.ToolContext(ops_bridge={"token": "t"})
    c.perm.accept_edits = True                      # 完全放行档也要问
    c.perm.prompt_fn = lambda *a: seen.append(a) or "deny"
    out = tools_general._refuse_internal_url("http://intranet.example/x", c)
    assert bool(out) is asks and bool(seen) is asks
    assert tools_general._refuse_internal_url("http://intranet.example/x", at.ToolContext()) == ""   # 命令行里自用不拦
    ro = at.ToolContext(ops_bridge={"token": "t"}, plan_mode=True)
    assert bool(tools_general._refuse_internal_url("http://intranet.example/x", ro)) is asks


def test_unboxed_script_is_confirmed_after_external_content(monkeypatch):
    from ivyea_agent import script_tool
    monkeypatch.setattr(script_tool, "sandbox_available", lambda: False)
    seen = []
    c = at.ToolContext(ops_bridge={"token": "t"})
    c.perm.accept_edits = True
    c.perm.prompt_fn = lambda *a: seen.append(a) or "deny"
    c.tainted = "网页"
    script_tool.run({"code": "print(1)"}, c)
    assert seen


def test_rewind_does_not_overwrite_a_file_recreated_after_deletion(ivyea_home, tmp_path):
    from ivyea_agent import checkpoints
    f = tmp_path / "a.txt"
    f.write_text("旧", encoding="utf-8")
    c = at.ToolContext(session_id="del1", workspace=str(tmp_path))
    c.checkpoint_turn = 0
    checkpoints.capture(c, f)
    f.unlink()
    checkpoints.committed(c, f)
    assert [x["path"] for x in checkpoints.plan("del1", 0)["restore"]] == [str(f.resolve())]
    f.write_text("用户新建的", encoding="utf-8")
    p = checkpoints.plan("del1", 0)
    assert p["restore"] == [] and [x["path"] for x in p["conflicts"]] == [str(f.resolve())]


def test_image_fetch_never_reaches_internal_services():
    """真起一个本机服务：直连和 302 跳过来都到不了。"""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from ivyea_agent import tools_general
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<title>internal</title>")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}/secret"
        assert tools_general._stream_text(url) == ("", "") and tools_general._image_dims(url) is None
        import httpx
        hooked = tools_general._image_client()
        with pytest.raises(httpx.RequestError):
            hooked.send(httpx.Request("GET", url))
    finally:
        srv.shutdown()
    assert hits == []


def test_mixed_fake_and_private_answers_are_still_private(monkeypatch):
    import socket

    import httpx
    from ivyea_agent import tools_general
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("198.18.0.7", 0)), (0, 0, 0, "", ("10.0.0.5", 0))])
    ro = at.ToolContext(ops_bridge={"token": "t"}, plan_mode=True)
    assert tools_general._refuse_internal_url("http://x.example/", ro)
    with pytest.raises(httpx.RequestError):
        tools_general._public_only(httpx.Request("GET", "http://x.example/"))


def test_unreadable_subtree_means_the_workspace_is_not_mounted(tmp_path, monkeypatch):
    real = os.scandir
    (tmp_path / "locked").mkdir()

    def scan(p="."):
        if str(p).endswith("locked"):
            raise PermissionError(13, "no", str(p))
        return real(p)
    monkeypatch.setattr(os, "scandir", scan)
    assert sandbox.masks(tmp_path) is None
