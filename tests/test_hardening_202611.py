"""2026-11-30 体检的回归：只读命令白名单、凭据文件、内网地址、MCP、模型健康、上下文清理。"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from ivyea_agent import agent_tools as at, config, context, mcp_pool, model_health, models, policy, tools_general as tg


# ── 只读命令白名单：每一条都真跑一遍看有没有副作用 ──────────────────────────

@pytest.mark.skipif(os.name == "nt", reason="bash 命令")
@pytest.mark.parametrize("cmd", [
    "git diff --output={d}/o", "git log --output={d}/o", "git show --outpu={d}/o", "git -c core.pager=x log",
    "sort -o {d}/o {d}/v", "sort -o{d}/o {d}/v", "sort --output={d}/o {d}/v", "sort -uo {d}/o {d}/v",
    "env touch {d}/o", "env", "uniq {d}/v {d}/o", "tree -o {d}/o", "rg --pre touch x {d}", "date -s 2020-01-01",
    "ls\ntouch {d}/o", "ls\rtouch {d}/o", "ls $(touch {d}/o)", "ls ${{IFS}}", "cat {d}/v > {d}/o",
    "cat {d}/v | tee {d}/o", "ls & touch {d}/o", "hostname evil", "git diff --ext-diff", "ls 'a",
])
def test_commands_with_side_effects_are_not_readonly(tmp_path, cmd):
    (tmp_path / "v").write_text("x\n", encoding="utf-8")
    cmd = cmd.format(d=tmp_path)
    assert policy.is_readonly_command(cmd) is False
    c = at.ToolContext(plan_mode=True, workspace=str(tmp_path))
    at.dispatch_result("run_command", {"command": cmd}, c)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["v"]


@pytest.mark.parametrize("cmd", [
    "ls -la", "cat README.md", "git status", "git diff HEAD~1 -- a.py", "git log --oneline -5", "grep -rn foo .",
    "sort -u a.txt", "sort -k2 -n a.txt", "wc -l a.txt", "head -n 5 a.txt", "rg -n foo src", "date +%F",
    "uniq -c a.txt", "echo 'a b'", "git show HEAD:a.py",
])
def test_ordinary_readonly_commands_still_pass(cmd):
    # 这些是 bash 写法；cmd 里 % 和单引号是别的意思，Windows 那组在文件末尾
    assert policy.is_readonly_command(cmd, windows=False) is True


# ── 凭据文件 ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("rel", [".env", "auth.json", "mcp.json", "lingxing_token.json"])
def test_credentials_are_never_readable(ivyea_home, rel):
    (config.IVYEA_DIR / rel).write_text("KEY=abcdef", encoding="utf-8")
    c = at.ToolContext(workspace=str(config.IVYEA_DIR))
    for out in (at.dispatch("read_file", {"path": str(config.IVYEA_DIR / rel)}, c),
                at.dispatch("read_file", {"path": rel}, c),
                at.dispatch("grep", {"pattern": "abcdef"}, c)):
        assert "abcdef" not in out
    assert not policy.is_readonly_command(f"cat {config.IVYEA_DIR}/{rel}")
    assert not policy.is_readonly_command(f"cat {config.IVYEA_DIR}/{rel[:2]}*")
    assert not policy.is_readonly_command(f"cat {rel}", str(config.IVYEA_DIR))
    assert not policy.is_readonly_command("cat {" + rel + ",x}", str(config.IVYEA_DIR))
    assert not policy.is_readonly_command("cat $HOME/.ivyea/" + rel)
    assert not policy.is_readonly_command(f"grep -r KEY {config.IVYEA_DIR}")


def test_symlink_to_credentials_is_blocked(ivyea_home, tmp_path):
    (config.IVYEA_DIR / ".env").write_text("KEY=abcdef", encoding="utf-8")
    link = tmp_path / "innocent.txt"
    try:
        link.symlink_to(config.IVYEA_DIR / ".env")
    except OSError:
        pytest.skip("没有建软链的权限")
    assert "abcdef" not in at.dispatch("read_file", {"path": str(link)}, at.ToolContext())


def test_normal_files_are_still_readable(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("hello", encoding="utf-8")
    assert "hello" in at.dispatch("read_file", {"path": str(f)}, at.ToolContext())


# ── 抓网页不许碰内部服务 ────────────────────────────────────────────────────

class _Resp:
    def __init__(self, status=200, text="机密", location=""):
        self.status_code, self.text = status, text
        self.headers = {"location": location} if location else {}


def test_web_fetch_refuses_metadata_and_embedded_loopback(monkeypatch):
    import httpx
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Resp())
    emb = at.ToolContext()
    emb.ops_bridge = {"token": "t"}
    for url in ("http://169.254.169.254/latest", "http://127.0.0.1:8765/v1/health", "http://localhost:8001/",
                "http://[::1]:8765/", "http://0.0.0.0:8765/", "http://[::ffff:127.0.0.1]/"):
        assert "机密" not in tg.t_web_fetch({"url": url}, emb), url
    assert "元数据" in tg.t_web_fetch({"url": "http://169.254.169.254/"}, None)
    assert "机密" in tg.t_web_fetch({"url": "http://127.0.0.1:3000/"}, at.ToolContext())   # 命令行调本机是正常需求


def test_web_fetch_checks_every_redirect_hop(monkeypatch):
    import httpx
    import socket
    seen = []

    def get(url, **k):
        seen.append(url)
        return _Resp(302, location="http://127.0.0.1:8765/secret") if len(seen) == 1 else _Resp()
    monkeypatch.setattr(httpx, "get", get)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, *a, **k: (
        [(2, 1, 6, "", ("93.184.216.34", 0))] if h == "evil.example" else real(h, *a, **k)))
    c = at.ToolContext()
    c.ops_bridge = {"token": "t"}
    assert "机密" not in tg.t_web_fetch({"url": "http://evil.example/"}, c) and len(seen) == 1


# ── 工具结果 ────────────────────────────────────────────────────────────────

def test_read_file_returns_far_more_than_4000_chars_and_tells_where_to_continue(tmp_path):
    f = tmp_path / "big.txt"
    f.write_text("\n".join(f"第{i}行 " + "x" * 40 for i in range(3000)), encoding="utf-8")
    c = at.ToolContext()
    out = at.dispatch("read_file", {"path": str(f)}, c)
    assert len(out) > 15000 and "offset=" in out
    nxt = int(out.rsplit("offset=", 1)[1].split("）")[0])
    out2 = at.dispatch("read_file", {"path": str(f), "offset": nxt}, c)
    assert f"第{nxt - 1}行 " in out2 and f"第{nxt - 2}行 " not in out2


def test_oversized_result_of_any_tool_is_spilled(ivyea_home, monkeypatch):
    monkeypatch.setitem(at._DISPATCH, "recall", lambda a, c: "数" * 90000)
    out = at.dispatch("recall", {}, at.ToolContext(session_id="s"))
    assert len(out) < 30000 and "全文已存" in out
    path = out.split("全文已存：")[1].split("，")[0]
    assert "数数数" in at.dispatch("read_file", {"path": path}, at.ToolContext())


# ── MCP ─────────────────────────────────────────────────────────────────────

class Fake:
    made = 0

    def __init__(self, spec, **k):
        Fake.made += 1
        self.spec, self.transport, self.closed, self.fail = spec, "http", False, 0

    def initialize(self):
        return {}

    def list_tools(self):
        return [{"name": "search", "description": "查", "inputSchema": {
                    "properties": {"keyword": {"type": "string", "description": "词"}}, "required": ["keyword"]}},
                {"name": "peek", "annotations": {"readOnlyHint": True}}, {"name": "write"}]

    def call_tool(self, name, arguments=None):
        return {"content": [{"type": "text", "text": f"{name}:{json.dumps(arguments, ensure_ascii=False)}"}]}

    def close(self):
        self.closed = True


@pytest.fixture()
def mcp(monkeypatch):
    from ivyea_agent import mcp_client
    mcp_pool.close_all()
    Fake.made = 0
    conf = {"plain": {"url": "http://a"}, "tr": {"url": "http://b", "trusted": True},
            "ro": {"url": "http://c", "trusted": True, "readOnly": True}}
    monkeypatch.setattr(mcp_client, "MCPClient", Fake)
    monkeypatch.setattr(config, "load_mcp", lambda: {"mcpServers": conf})
    yield conf
    mcp_pool.close_all()


def _mcp(server, tool, args=None, **kw):
    return at.dispatch("mcp_call_tool", {"server": server, "tool": tool, "arguments": args or {}},
                       at.ToolContext(**kw))


def test_mcp_listing_shows_parameters(mcp):
    out = at.dispatch("mcp_list_tools", {"server": "ro"}, at.ToolContext())
    assert "keyword*:string(词)" in out and "只读" in out


def test_mcp_connection_is_reused(mcp):
    for _ in range(5):
        _mcp("ro", "search", {"keyword": "a"})
    assert Fake.made == 1
    mcp["ro"]["url"] = "http://changed"
    _mcp("ro", "search", {"keyword": "a"})
    assert Fake.made == 2


@pytest.mark.parametrize("server,tool,ok", [
    ("ro", "search", True), ("tr", "peek", True), ("tr", "write", False),
    ("plain", "peek", False), ("tr", "search", False)])
def test_mcp_in_readonly_mode(mcp, server, tool, ok):
    out = _mcp(server, tool, {"keyword": "a"}, plan_mode=True)
    assert out.startswith(tool) is ok, out


def test_mcp_missing_argument_and_wrong_name_are_caught_locally(mcp):
    assert "缺必填参数：keyword" in _mcp("ro", "search")
    assert "search" in _mcp("ro", "serach", {"keyword": "a"}) and "没有工具" in _mcp("ro", "serach")


def test_mcp_misnamed_argument_is_caught_before_the_paid_call(mcp):
    """2026-12-03：模型把 site 写成 amz_site，Sorftime 静默丢参照扣点、回空数据。调用前就拦。"""
    Fake.calls = []
    orig = Fake.call_tool
    Fake.call_tool = lambda self, name, arguments=None: (Fake.calls.append(name), orig(self, name, arguments))[1]
    try:
        out = _mcp("ro", "search", {"keyword": "a", "keywrd_site": "US", "keywords": "b"})
        assert "不认识参数" in out and "keywords（应为 keyword）" in out and Fake.calls == []
        # 和哪个参数都不像的，schema 又没说不许多给：照常调用（只声明了部分参数的服务器不误伤）
        assert _mcp("ro", "search", {"keyword": "a", "page": 1}).startswith("search:") and Fake.calls == ["search"]
    finally:
        Fake.call_tool = orig


def test_unknown_params_rules():
    from ivyea_agent.tools_general import _unknown_params
    schema = {"properties": {"asin": {}, "site": {}}}
    assert _unknown_params({"asin": "B0", "amz_site": "US"}, schema) == ["amz_site（应为 site）"]
    assert _unknown_params({"asin": "B0", "page": 1}, schema) == []
    assert _unknown_params({"asin": "B0", "page": 1}, dict(schema, additionalProperties=False)) == ["page"]
    assert _unknown_params({"x": 1}, {}) == []                    # 没声明参数的工具不查


def test_mcp_approval_is_per_tool(mcp):
    asked = []
    c = at.ToolContext()
    c.perm.prompt_fn = lambda t, b, o, m: asked.append(m["op_type"]) or "session"
    for tool in ("write", "write", "peek"):
        at.dispatch("mcp_call_tool", {"server": "plain", "tool": tool}, c)
    assert asked == ["mcp_call_tool:plain.write", "mcp_call_tool:plain.peek"]


def test_mcp_writes_are_never_retried():
    from ivyea_agent.mcp_client import MCPError
    n = []

    class Flaky(Fake):
        pass

    def fn(c):
        n.append(1)
        raise MCPError("连接失败：reset")
    for retry, want in ((False, 1), (True, 2)):
        n.clear()
        with pytest.raises(MCPError):
            mcp_pool.run("f", {"url": "x"}, fn, Flaky, retry=retry)
        assert len(n) == want
    mcp_pool.close_all()


# ── 模型健康 ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("err,kind", [
    ('HTTP 400: {"error":{"message":"deepseek-flash is not a valid model ID","code":400}}', "model"),
    ("HTTP 402: Insufficient Balance", "balance"), ("HTTP 401: invalid api key", "auth"),
    ("HTTP 429: rate limit", "rate"), ("连接失败：timed out", "network"),
    ("This model's maximum context length is 65536 tokens", "context"), ("怪事", "other")])
def test_failure_is_classified_with_next_step(err, kind):
    c = model_health.classify(err)
    assert c["kind"] == kind and c["hint"]
    assert c["label"] in model_health.friendly(err)


def test_health_reflects_last_real_call(ivyea_home):
    from ivyea_agent import service
    cfg = config.get_model_config()
    assert service.health()["model_health"]["ok"] is None
    model_health.record(cfg, "HTTP 400: x is not a valid model ID")
    h = service.health()["model_health"]
    assert h["ok"] is False and h["kind"] == "model" and h["hint"]
    model_health.record(cfg)
    assert service.health()["model_health"]["ok"] is True
    assert model_health.status({**cfg, "model": "另一个"})["ok"] is None


def test_wrong_model_name_is_flagged_on_save(ivyea_home, monkeypatch):
    from ivyea_agent import service
    monkeypatch.setattr(models, "live_models", lambda *a, **k: ["~deepseek/deepseek-flash-latest", "x/y"])
    out = service.model_configure({"provider": "openrouter", "model": "deepseek-flash", "api_key": "sk-x"})
    assert out["ok"] and out["model_check"]["ok"] is False
    assert "~deepseek/deepseek-flash-latest" in out["model_check"]["suggestions"]
    assert service.health()["model_health"]["ok"] is False


def test_catalog_unreachable_does_not_block_saving(ivyea_home, monkeypatch):
    from ivyea_agent import service
    monkeypatch.setattr(models, "live_models", lambda *a, **k: None)
    out = service.model_configure({"provider": "openrouter", "model": "a/b", "api_key": "sk-x"})
    assert out["ok"] and out["model_check"]["ok"] is None


@pytest.mark.parametrize("stream", [True, False])
def test_failed_turn_leaves_a_visible_message(ivyea_home, stream):
    from ivyea_agent import service, sessions
    from ivyea_agent.providers import LLMError

    class Bad:
        model = "m"

        def stream_chat(self, *a, **k):
            raise LLMError("HTTP 402: Insufficient Balance")
            yield

        def chat(self, *a, **k):
            raise LLMError("HTTP 402: Insufficient Balance")
    sent = []
    payload = {"message": "你看看这个词的搜索量", "plan_mode": True, "inject_retrieval": False}
    out = (service.chat_stream(payload, lambda e, d: sent.append((e, d)), provider=Bad()) if stream
           else service.chat_run(payload, provider=Bad()))
    assert out["ok"] is False and out["error_kind"] == "balance" and out["hint"]
    msgs = sessions.load(out["session_id"])["messages"]
    assert msgs[-1]["role"] == "assistant" and "余额不足" in msgs[-1]["content"]


# ── 上下文 ──────────────────────────────────────────────────────────────────

def _history(n, size=4000):
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "问"}]
    for i in range(n):
        msgs.append({"role": "assistant", "content": None, "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": f"#{i} " + "数" * size})
    return msgs


def test_old_tool_results_are_cleared_once_and_pairs_survive(monkeypatch):
    monkeypatch.setattr(context, "current_window", lambda: 100_000)
    msgs = _history(40)
    saved = context.clear_old_tool_results(msgs, context.estimate_tokens(msgs))
    assert saved > 50_000
    tools = [m for m in msgs if m["role"] == "tool"]
    assert len(tools) == 40
    assert all("数" * 4000 in m["content"] for m in tools[-context.CLEAR_KEEP_RECENT:])
    assert all(m["content"].startswith(context.CLEARED_MARK) for m in tools[:-context.CLEAR_KEEP_RECENT])
    assert context.clear_old_tool_results(msgs, context.estimate_tokens(msgs)) == 0


def test_nothing_is_cleared_below_threshold(monkeypatch):
    monkeypatch.setattr(context, "current_window", lambda: 1_000_000)
    msgs = _history(20)
    before = json.dumps(msgs)
    assert context.clear_old_tool_results(msgs, context.estimate_tokens(msgs)) == 0
    assert json.dumps(msgs) == before


def test_thresholds_follow_the_window(ivyea_home, monkeypatch):
    for win in (32_000, 128_000, 1_000_000):
        monkeypatch.setattr(context, "current_window", lambda w=win: w)
        assert context.clear_threshold() < context.compact_threshold() < context.hard_ceiling() < win
    config.set_setting("compact_at_tokens", 5000)
    assert context.compact_threshold() == 5000


def test_window_comes_from_provider_catalog(ivyea_home):
    models._save_model_cache({"k": {"ts": 1, "models": ["怪模型"], "meta": {"怪模型": {"window": 777_000}}}})
    assert context.window_for("怪模型") == 777_000


@pytest.mark.parametrize("item,win", [
    ({"id": "a", "context_window": 1048576, "input_modalities": ["text", "image"]}, 1048576),
    ({"id": "a", "context_length": 200000, "architecture": {"input_modalities": ["text"]}}, 200000),
    ({"id": "a", "max_input_tokens": 5}, 5), ({"id": "a"}, None)])
def test_catalog_meta_fields(item, win):
    assert models._catalog_meta(item).get("window") == win


def test_system_prompt_is_byte_stable_within_a_day():
    from datetime import datetime
    from ivyea_agent import agent_loop
    a = agent_loop.runtime_context_note(datetime(2026, 11, 30, 9, 1))
    assert a == agent_loop.runtime_context_note(datetime(2026, 11, 30, 21, 47))
    n = agent_loop.turn_context_note({"board": "/bi"}, datetime(2026, 11, 30, 9, 1))
    assert "09:01" in n and "/bi" in n


def test_turn_context_never_reaches_the_public_transcript():
    from ivyea_agent import agent_loop, transcript
    note = agent_loop.turn_context_note()
    rows = transcript.strip_injected([{"role": "user", "content": "你好" + note},
                                      {"role": "user", "content": [{"type": "text", "text": "图" + note}]}])
    assert rows[0]["content"] == "你好" and rows[1]["content"][0]["text"] == "图"


def test_module_imports_clean():
    assert subprocess.run([sys.executable, "-c", "import ivyea_agent.service"], check=False).returncode == 0


def test_lingxing_token_is_bound_to_credentials(ivyea_home, monkeypatch, tmp_path):
    from ivyea_agent import lingxing_openapi as lx
    monkeypatch.setattr(lx, "_TOKEN_FILE", tmp_path / "t.json")
    cur = {"id": "A"}
    monkeypatch.setattr(lx, "_appid", lambda: cur["id"])
    lx._save_token({"access_token": "旧"})
    assert lx._load_token()["access_token"] == "旧"
    cur["id"] = "B"
    assert lx._load_token() == {}


# ── 同一个凭据文件的其他写法 ─────────────────────────────────────────────────

def test_credentials_are_matched_case_insensitively(ivyea_home):
    assert policy.is_secret_path(config.IVYEA_DIR / ".ENV")
    assert policy.is_secret_path(config.IVYEA_DIR / "Auth.JSON")


@pytest.mark.parametrize("raw", [r"C:\u\.ivyea\.env::$DATA", r"C:\u\.ivyea\.env:x", r"C:\u\.ivyea\.env.", r"C:\u\.ivyea\.env ",
                                 r"\\?\C:\u\.ivyea\.env", "/c/u/.ivyea/.env".replace("/c/", "/C/")])
def test_windows_aliases_are_reduced_to_the_plain_name(raw):
    assert policy._plain_name(raw, windows=True) == "C:/u/.ivyea/.env"


def test_windows_commands_keep_their_backslashes():
    assert policy._split_command(r'cat C:\a\.env "D:\b c\x"', windows=True) == ["cat", r"C:\a\.env", r"D:\b c\x"]


@pytest.mark.parametrize("cmd", [r"cat %USERPROFILE%\.ivyea\.env", r"cat C:\a\.e^nv", "sort in.txt /O out.txt", "date 2020-01-01",
                                 'cat "C:\\a'])
def test_windows_only_tricks_are_not_readonly(cmd):
    assert not policy.is_readonly_command(cmd, windows=True)


@pytest.mark.parametrize("cmd", ["git status", "cat a.txt", r"ls src\app", "sort a.txt"])
def test_ordinary_windows_commands_stay_readonly(cmd):
    assert policy.is_readonly_command(cmd, windows=True)


def test_drive_and_filesystem_roots_are_never_a_workspace(tmp_path):
    from ivyea_agent import sandbox, script_tool
    root = tmp_path.anchor
    assert not sandbox.workspace_ok(root) and not script_tool._safe_workspace(root)


def test_default_location_is_recognised_under_any_prefix():
    assert policy.is_secret_path("//localhost/C$/Users/me/.ivyea/.env")
    assert policy.is_secret_path("/mnt/backup/home/me/.ssh/id_ed25519")
