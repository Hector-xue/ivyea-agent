"""工具桥：权限由 ops 判、agent 只弹卡；老 ops 上自己拦；长任务陪跑；结果分页。

前四条对应 2026-11-30 体检实测到的四个洞：只读档直接执行写操作、无人值守档同样执行、
目录接口一坏审批被跳过、点一次「同类都批准」放行全部写类能力。
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ivyea_agent import agent_tools as at, ops_bridge, permission


class FakeOps:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.reply = {}
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
                path = self.path.rsplit("/", 1)[-1]
                outer.calls.append((path, body))
                r = outer.reply.get(path, {"ok": True})
                r = r(body) if callable(r) else r
                code = 200
                if isinstance(r, tuple):
                    code, r = r
                raw = json.dumps(r).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/b"

    def paths(self):
        return [p for p, _ in self.calls]


@pytest.fixture()
def ops():
    f = FakeOps()
    yield f
    f.srv.shutdown()


WRITE = {"name": "w", "title": "写", "destructive": True}
WRITE2 = {"name": "w2", "title": "写二", "destructive": True}
READ = {"name": "r", "title": "读", "destructive": False}


def _ctx(ops, version=None, **kw):
    c = at.ToolContext(workspace="/tmp", **kw)
    c.ops_bridge = {"base_url": ops.url, "token": "t", **({"version": version} if version else {})}
    return c


def _call(c, name="w", args=None):
    return at.dispatch_result("ivyea_ops_call_tool", {"name": name, "arguments": args or {}}, c).text


# ── 老 ops：agent 自己拦 ────────────────────────────────────────────────────

def test_v1_readonly_blocks_writes_but_not_reads(ops):
    ops.reply["tools"] = {"ok": True, "tools": [WRITE, READ]}
    c = _ctx(ops, plan_mode=True)
    assert "只读" in _call(c) and "call" not in ops.paths()
    _call(c, "r")
    assert "call" in ops.paths()


def test_v1_unattended_policy_mode_blocks_writes(ops):
    ops.reply["tools"] = {"ok": True, "tools": [WRITE]}
    c = _ctx(ops, plan_mode=False)
    c.perm.policy_auto = True
    _call(c)
    assert "call" not in ops.paths()


@pytest.mark.parametrize("bad", [(500, {"detail": "x"}), {"ok": False, "error": "x"}])
def test_v1_catalog_failure_fails_closed(ops, bad):
    ops.reply["tools"] = bad
    c = _ctx(ops, plan_mode=False)
    c.perm.prompt_fn = lambda *a: "approve"
    assert "已拦截" in _call(c) and "call" not in ops.paths()


def test_v1_session_approval_is_per_tool(ops):
    ops.reply["tools"] = {"ok": True, "tools": [WRITE, WRITE2]}
    asked = []
    c = _ctx(ops, plan_mode=False)
    c.perm.prompt_fn = lambda t, b, o, m: asked.append(m) or "session"
    _call(c)
    _call(c)
    _call(c, "w2")
    assert len(asked) == 2


# ── 新 ops：ops 说了算 ──────────────────────────────────────────────────────

def test_v2_grant_id_is_the_card_id_and_travels_to_call(ops):
    ops.reply["prepare"] = {"ok": True, "decision": "ask", "grant_id": "G1", "title": "发信",
                            "preview": "收件人", "risk": "R3", "allow_session": False}
    seen = {}
    c = _ctx(ops, 2, plan_mode=False)
    c.perm.prompt_fn = lambda t, b, o, m: seen.update(opts=[x[0] for x in o], meta=m) or "approve"
    _call(c, args={"text": "hi"})
    assert seen["meta"]["request_id"] == "G1" and "session" not in seen["opts"]
    body = dict(ops.calls)["call"]
    assert body["grant"] == "G1" and body["arguments"] == {"text": "hi"}


@pytest.mark.parametrize("choice", ["deny", "abort"])
def test_v2_refusal_never_calls(ops, choice):
    ops.reply["prepare"] = {"ok": True, "decision": "ask", "grant_id": "G", "title": "x"}
    c = _ctx(ops, 2)
    c.perm.prompt_fn = lambda *a: choice
    _call(c)
    assert "call" not in ops.paths() and c.perm.aborted is (choice == "abort")


def test_v2_auto_mode_still_asks_when_ops_says_so(ops):
    ops.reply["prepare"] = {"ok": True, "decision": "ask", "grant_id": "G", "title": "发信"}
    asked = []
    c = _ctx(ops, 2)
    c.perm.accept_edits = True
    c.perm.prompt_fn = lambda *a: asked.append(1) or "approve"
    _call(c)
    assert asked


def test_v2_no_channel_refuses(ops):
    ops.reply["prepare"] = {"ok": True, "decision": "ask", "grant_id": "G", "title": "发信"}
    assert "已拦截" in _call(_ctx(ops, 2)) and "call" not in ops.paths()


def test_v2_denied_by_ops(ops):
    ops.reply["prepare"] = {"ok": False, "error": "not_allowed", "detail": "只读档", "page": "/mail"}
    c = _ctx(ops, 2, plan_mode=True)
    assert "只读档" in _call(c) and c.readonly_blocks == 1 and "call" not in ops.paths()


def test_v2_readonly_context_refuses_side_effects(ops):
    ops.reply["prepare"] = {"ok": True, "decision": "allow", "risk": "R2", "title": "写"}
    c = _ctx(ops, 2)
    c.ops_readonly = True
    _call(c)
    assert "call" not in ops.paths()


def test_v2_prepare_failure_fails_closed(ops):
    ops.reply["prepare"] = (500, {"detail": "x"})
    _call(_ctx(ops, 2))
    assert "call" not in ops.paths()


def test_v2_follows_long_task(ops):
    ops.reply["prepare"] = {"ok": True, "decision": "allow", "risk": "R1"}
    ops.reply["call"] = {"ok": True, "pending": True, "task_id": "T"}
    n = []
    ops.reply["task"] = lambda b: n.append(1) or ({"ok": True, "pending": True, "task_id": "T"}
                                                  if len(n) < 3 else {"ok": True, "result": "完成"})
    assert "完成" in _call(_ctx(ops, 2)) and len(n) == 3


def test_v2_long_task_is_cancellable(ops):
    ops.reply["prepare"] = {"ok": True, "decision": "allow", "risk": "R1"}
    ops.reply["call"] = {"ok": True, "pending": True, "task_id": "T"}
    c = _ctx(ops, 2)
    c.cancel_check = lambda: True
    with pytest.raises(KeyboardInterrupt):
        _call(c)


def test_v2_long_task_gives_up_without_losing_the_id(ops, monkeypatch):
    ops.reply["prepare"] = {"ok": True, "decision": "allow", "risk": "R1"}
    ops.reply["call"] = {"ok": True, "pending": True, "task_id": "T9"}
    ops.reply["task"] = {"ok": True, "pending": True, "task_id": "T9"}
    monkeypatch.setattr(ops_bridge, "_task_timeout", lambda: 0.0)
    out = _call(_ctx(ops, 2))
    assert "T9" in out and "不要重新发起" in out


def test_release_only_for_v2(ops):
    ops_bridge.release({"base_url": ops.url, "token": "t"})
    ops_bridge.release({"base_url": ops.url, "token": "t", "version": 2})
    for t in threading.enumerate():
        if t.name == "ops-bridge-release":
            t.join(5)
    assert ops.paths() == ["release"]


def test_arguments_as_json_string(ops):
    ops.reply["prepare"] = {"ok": True, "decision": "allow", "risk": "R0"}
    _call(_ctx(ops, 2), args='{"a": 1}')
    assert dict(ops.calls)["call"]["arguments"] == {"a": 1}


def test_listing_renders_params_compactly(ops):
    ops.reply["tools"] = {"ok": True, "total": 30, "tools": [
        {"name": "mail.send", "board": "买家来信", "title": "发送回复", "description": "发", "risk": "R3",
         "parameters": {"properties": {"mid": {"type": "string"}, "text": {"type": "string", "description": "正文"}},
                        "required": ["mid"]}}]}
    out = at.dispatch("ivyea_ops_list_tools", {"query": "回信"}, _ctx(ops, 2))
    assert "mail.send" in out and "mid*:string" in out and "对外动作" in out and "30" in out
    assert len(out) < 400


def test_remote_approval_uses_given_card_id():
    from ivyea_agent import service
    sent = []

    def send(ev, data):
        sent.append(data)
        service.resolve_permission(data["request_id"], "approve")
    r = service.RemoteApproval(send, "s", timeout=5)
    assert r.prompt("t", "b", [("approve", "批准"), ("deny", "拒绝")], {"request_id": "CARD7", "risk": "R3"}) == "approve"
    assert sent[0]["request_id"] == "CARD7" and sent[0]["risk"] == "R3"


def test_permission_engine_untouched():
    assert permission.APPROVE == "approve"
