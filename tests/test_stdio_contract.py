"""Verify the public catalogue independently from the dispatch table."""
import io
import json
from unittest.mock import Mock

import pytest

from ivyea_agent import mcp_server as server


SEARCH = ("knowledge_search", "retrieval_search", "skill_search", "workspace_search")
CODE = ("code_plan", "code_context", "code_bundle", "code_repair")
TASK = ("task_detail", "task_resume")
REQUIRED = {**dict.fromkeys(SEARCH, "query"), **dict.fromkeys(CODE[:3], "goal"),
            "code_repair": "output", **dict.fromkeys(TASK, "id")}
LIMIT = {**dict.fromkeys(SEARCH[:3], 50), "workspace_search": 80, "code_bundle": 30,
         "code_context": 30, "task_list": 100, "trace_list": 500, "trace_stats": 5000}
TOOLS = (*SEARCH, *CODE, *TASK, "task_list", "trace_list", "trace_stats", "workspace_inspect",
         "health", "manifest", "knowledge_audit", "system_doctor")


def invoke(tool, args, ident=0):
    reply = server.handle_message({"jsonrpc": "2.0", "id": ident, "method": "tools/call",
                                   "params": {"name": "ivyea_" + tool, "arguments": args}})
    assert reply["id"] == ident
    result = reply["result"]
    body = result["structuredContent"]
    assert json.loads(result["content"][0]["text"]) == body
    assert result["isError"] is (not body["ok"])
    return body


def spy(monkeypatch, tool):
    owner, name = {
        "knowledge_search": (server.knowledge, "search"),
        "retrieval_search": (server.retrieval, "search"),
        "task_resume": (server.task_runner, "load"),
    }.get(tool, (server.service, tool))
    handler = Mock(side_effect=AssertionError("business handler reached"))
    monkeypatch.setattr(owner, name, handler)
    return handler


@pytest.mark.parametrize("tool", TOOLS)
def test_preflight_never_reaches_handler(monkeypatch, tool):
    handler = spy(monkeypatch, tool)
    schema = server.TOOL_DEFS["ivyea_" + tool]["inputSchema"]
    key = REQUIRED.get(tool)
    assert schema["required"] == ([key] if key else [])
    assert schema["additionalProperties"] is False
    good = {key: "fixture"} if key else {}
    invalid = [None, [], False, 0, "", "{}", [1], {**good, "typo": 1}]
    if key:
        invalid += [{}] + [{key: x} for x in ("", " \t\n", False, 3, None, [], {})]
    if tool in LIMIT:
        assert schema["properties"]["limit"] == {"type": "integer", "minimum": 1, "maximum": LIMIT[tool]}
        invalid += [{**good, "limit": x} for x in (0, -1, LIMIT[tool]+1, True, 1.5, "2", None)]
    if tool == "retrieval_search":
        invalid += [{**good, "sources": x} for x in ("memory", ["other"], ["knowledge", 1], None)]
    if tool == "task_list":
        invalid += [{"status": x} for x in ("unknown", True, None)]
    if tool in TASK:
        invalid += [{"id": x} for x in ("nested/name", "nested\\name", "bad\x00id", "abc\n")]
    for opt in ("session_id", "root", "test_output"):
        if opt in schema["properties"]:
            invalid += [{**good, opt: x} for x in (False, [], None)]
    if "root" in schema["properties"]:
        invalid += [{**good, "root": x} for x in (" ", __file__, __file__ + ".absent")]
    for i, args in enumerate(invalid):
        result = invoke(tool, args, f"{tool}-{i}")
        handler.assert_not_called()
        assert result["ok"] is False and result["error"]
    assert set(server.TOOL_DEFS) == {"ivyea_" + n for n in TOOLS}


@pytest.mark.parametrize("tool,key", zip(SEARCH, ("results", "hits", "skills", "results")))
def test_no_hits_is_success(ivyea_home, tmp_path, tool, key):
    server.service.config.set_setting("retrieval_embedding_backend", "sparse")
    server.service.config.set_setting("skill_semantic_search", False)
    args = {"query": "qqzzxxyyqqzzxx", "limit": 1}
    if tool == "workspace_search":
        args["root"] = str(tmp_path)
    if tool == "retrieval_search":
        args["sources"] = ["memory"]
    result = invoke(tool, args)
    assert result["ok"] is True and result[key] == []


@pytest.mark.parametrize("tool", LIMIT)
def test_valid_integer_boundaries(monkeypatch, tool):
    handler = spy(monkeypatch, tool)
    handler.side_effect = None
    handler.return_value = [] if tool == "knowledge_search" else {"ok": True}
    for bound in (1, float(LIMIT[tool])):
        args = {REQUIRED[tool]: "test"} if tool in REQUIRED else {}
        assert invoke(tool, {**args, "limit": bound})["ok"]
        positional, named = handler.call_args
        actual = named["limit"] if "limit" in named else positional[0]["limit"]
        assert actual == bound and type(actual) is int


def test_stdio_rejection_then_large_reply(monkeypatch):
    handler = Mock(return_value={"ok": True, "tasks": ["测" * 13000]})
    monkeypatch.setattr(server.service, "task_list", handler)
    call = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "ivyea_task_list"}}
    requests = [call, dict(call, id=0, params={**call["params"], "arguments": False}),
                dict(call, id="0")]
    out = io.StringIO()
    assert server.serve_stdio(io.StringIO("".join(json.dumps(r)+"\n" for r in requests)), out) == 0
    bad, good = map(json.loads, out.getvalue().splitlines())
    assert bad["id"] == 0 and bad["result"]["isError"] is True
    assert good["id"] == "0" and good["result"]["isError"] is False
    assert json.loads(good["result"]["content"][0]["text"]) == good["result"]["structuredContent"]
    handler.assert_called_once_with(limit=20, status="")


def test_cli_preserves_failure(ivyea_home, monkeypatch, capsys):
    from ivyea_agent import cli, config, mcp_client
    config.save_mcp({"mcpServers": {"fixture": {"transport": "stdio", "command": "unused"}}})
    monkeypatch.setattr(mcp_client.MCPClient, "initialize", lambda self: {})
    call = Mock(return_value={"isError": True, "content": [{"type": "text", "text": "missing field"}]})
    monkeypatch.setattr(mcp_client.MCPClient, "call_tool", call)
    args = ["mcp", "call", "fixture", "ivyea_code_plan"]
    assert cli.main(args + ["--args", "null"]) == 2
    call.assert_not_called()
    assert cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)["isError"]
    assert cli.main(["mcp", "suggest", *args[2:]]) == 1
    call.return_value = {"isError": False, "structuredContent": {"ok": True, "results": []}}
    assert cli.main(args) == 0


def test_bad_request_ids_cannot_dispatch(monkeypatch):
    handler = spy(monkeypatch, "task_list")
    for ident in (True, False, 1.5, [], {}):
        response = server.handle_message({"id": ident, "method": "tools/call",
                                          "params": {"name": "ivyea_task_list"}})
        assert response["id"] is None and response["error"]["code"] == -32600
    handler.assert_not_called()


def test_stdio_invalid_frames_cannot_match_or_succeed(monkeypatch):
    from ivyea_agent.mcp_client import MCPClient, MCPError
    client = MCPClient({"transport": "stdio", "command": "unused"})
    proc = Mock(stdin=io.StringIO())
    monkeypatch.setattr(client, "_ensure_stdio", lambda: proc)
    frames = [{"id": True, "result": {"content": ["wrong"]}}, [],
              {"id": "1", "result": {"content": ["wrong"]}}, {"id": 1, "result": {"content": []}},
              {"id": 2, "result": None}, {"id": 3}, {"id": 4, "result": {}},
              {"id": 5, "result": {"content": [], "isError": 0}},
              {"id": 6, "result": {"structuredContent": {"ok": True}}}]
    proc.stdout = io.StringIO("".join(json.dumps({"jsonrpc": "2.0", **f} if isinstance(f, dict) else f) + "\n" for f in frames))
    assert client.call_tool("health") == {"content": []}
    for _ in range(4):
        with pytest.raises(MCPError):
            client.call_tool("health")
    assert client.call_tool("health") == {"structuredContent": {"ok": True}}
