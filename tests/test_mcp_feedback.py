"""A rejected MCP request must stay rejected through both model tool names."""
from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from ivyea_agent import agent_loop, config, mcp_client, mcp_pool, permission
from ivyea_agent.agent_tools import ToolContext, dispatch_result


def test_client_only_defaults_optional_none(monkeypatch):
    client = mcp_client.MCPClient({"transport": "stdio", "command": "unused"})
    rpc = Mock(return_value={})
    monkeypatch.setattr(client, "_rpc", rpc)
    for invalid in ([], False, 0, "", ["query"]):
        with pytest.raises(mcp_client.MCPError):
            client.call_tool("health", invalid)
    rpc.assert_not_called()
    client.call_tool("health", None)
    rpc.assert_called_once_with("tools/call", {"name": "health", "arguments": {}})


@pytest.fixture
def peer(ivyea_home, monkeypatch):
    spec = {"transport": "stdio", "command": "unused", "trusted": True}
    monkeypatch.setattr(config, "load_mcp", lambda: {"mcpServers": {"fixture": spec}})
    client = Mock()
    client.call_tool.return_value = {"content": [{"type": "text", "text": "[]"}]}
    client.list_tools.return_value = [
        {"name": "search", "inputSchema": {"required": ["query"], "properties": {"query": {"type": "string"}}}},
        {"name": "health", "inputSchema": {"properties": {}, "additionalProperties": False}},
    ]
    monkeypatch.setattr(mcp_client, "MCPClient", lambda _: client)
    try:
        yield client
    finally:
        mcp_pool.drop("fixture")


@pytest.fixture(params=["wrapped", "direct"])
def request_args(request):
    def make(tool, args):
        if request.param == "wrapped":
            return "mcp_call_tool", {"server": "fixture", "tool": tool, "arguments": args}
        return "mcp__fixture__" + tool, args
    return make


def test_invalid_or_denied_calls_never_run(peer, request_args, monkeypatch):
    for bad in ([], False, 0, "", "[]", "null", None):
        assert not dispatch_result(*request_args("health", bad), ToolContext()).ok
    assert not dispatch_result(*request_args("search", {}), ToolContext()).ok
    assert not dispatch_result(*request_args("health", {}), ToolContext(plan_mode=True)).ok
    assert not dispatch_result(*request_args("health", {}), ToolContext(ops_readonly=True)).ok
    config.load_mcp()["mcpServers"]["fixture"]["trusted"] = False
    approval = Mock(return_value=permission.DENY)
    monkeypatch.setattr(permission, "request_intent", approval)
    assert not dispatch_result(*request_args("health", {}), ToolContext()).ok
    approval.assert_called_once()
    peer.call_tool.assert_not_called()


def test_mcp_error_then_empty_success_reaches_model_and_events(peer, request_args):
    name, args = request_args("search", {"query": "none"})
    ctx = ToolContext(session_id="feedback")
    messages, events = [], []
    for ident, data in (("first", {"ok": False, "error": "invalid query"}),
                        ("next", {"ok": True, "results": []})):
        ok = data["ok"]
        peer.call_tool.return_value = {
            "isError": not ok, "structuredContent": data,
            "content": [{"type": "text", "text": json.dumps(data)}],
        }
        ctx.tainted = ""
        result = dispatch_result(name, args, ctx)
        assert result.ok is ok and ctx.tainted
        tc = {"name": name, "id": ident, "arguments": args}
        agent_loop._record_tool_result(ctx, messages, tc, result, 1, lambda _: None, events.append)
        assert messages[-1] == {"role": "tool", "tool_call_id": ident, "content": result.text}
        assert json.dumps(data) in result.text
        assert ("工具返回错误" in result.text) is (not ok)
        block = events[-2]["message"]["content"][0]
        assert block["tool_use_id"] == events[-1]["id"] == ident
        assert block["content"] == result.text and block["is_error"] is (not ok)
        assert events[-1]["status"] == ("ok" if ok else "error")
    assert peer.call_tool.call_count == 2


def test_legacy_json_object_argument(peer):
    result = dispatch_result("mcp_call_tool", {
        "server": "fixture", "tool": "search", "arguments": '{"query":"none"}',
    }, ToolContext())
    assert result.ok and result.text == "[]"
    peer.call_tool.assert_called_once_with("search", {"query": "none"})


def test_first_class_tool_takes_object_only(peer):
    result = dispatch_result("mcp__fixture__health", "{}", ToolContext())
    assert not result.ok and "JSON" in result.text
    peer.call_tool.assert_not_called()
