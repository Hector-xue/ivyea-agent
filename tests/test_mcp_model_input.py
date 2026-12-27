"""Synthetic provider responses only. A malformed tool call must never become an empty read."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ivyea_agent import agent_loop, traces
from ivyea_agent.providers import (
    anthropic_provider, bedrock_provider, codex_provider, deepseek, gemini_provider, openai_compat,
)

TOOL = "mcp__fixture__ivyea_task_list"


def _parse(kind, raw, monkeypatch, name=TOOL):
    call = {"id": "a", "function": {"name": name, "arguments": raw}}
    if kind == "stream":
        delta = {"tool_calls": [call]}
        events = openai_compat.parse_sse(["data: " + json.dumps({"choices": [{"delta": delta}]})])
        return list(events)[-1]["tool_calls"][0]
    if kind in ("openai", "deepseek"):
        data = {"choices": [{"message": {"tool_calls": [call]}}]}
        response = SimpleNamespace(status_code=200, json=lambda: data)
        monkeypatch.setattr(deepseek.httpx, "post", lambda *a, **kw: response)
        provider = (openai_compat.OpenAICompatProvider("test", "fixture", "https://example.invalid")
                    if kind == "openai" else deepseek.DeepSeekProvider("test", "fixture"))
        return provider.chat([])["tool_calls"][0]
    if kind == "codex":
        item = {"type": "function_call", "call_id": "a", "name": name, "arguments": raw}
        frame = {"type": "response.completed", "response": {"output": [item]}}
        return list(codex_provider.parse_responses_sse(["data: " + json.dumps(frame)]))[-1]["tool_calls"][0]
    if kind == "anthropic":
        block = SimpleNamespace(type="tool_use", name=name, input=raw, id="a")
        return anthropic_provider._extract(SimpleNamespace(content=[block]))["tool_calls"][0]
    if kind == "bedrock":
        block = {"toolUse": {"toolUseId": "a", "name": name, "input": raw}}
        data = {"output": {"message": {"content": [block]}}}
        return bedrock_provider.extract_response(data)["tool_calls"][0]
    part = {"functionCall": {"name": name, "args": raw}}
    data = {"candidates": [{"content": {"parts": [part]}}]}
    return gemini_provider._extract_response(data)["tool_calls"][0]


@pytest.mark.parametrize("kind", ["stream", "openai", "deepseek", "codex", "anthropic", "bedrock", "gemini"])
def test_reject_malformed_then_accept_empty_object(ivyea_home, kind, monkeypatch):
    native = kind in ("anthropic", "bedrock", "gemini")
    bad = _parse(kind, [] if native else '{"limit":', monkeypatch)
    good = _parse(kind, {} if native else "{}", monkeypatch)
    good["id"] = "b"
    dispatch = Mock(return_value=agent_loop.ToolResult(True, "ok"))
    monkeypatch.setattr(agent_loop, "dispatch_result", dispatch)
    ctx = agent_loop.ToolContext(session_id="fixture")
    messages, events = [], []
    agent_loop._dispatch_tool_calls(ctx, messages, agent_loop.TurnStatus(2), [bad, good],
                                    0, 2, lambda _: None, events.append)
    dispatch.assert_called_once_with(TOOL, {}, ctx)
    assert [m["tool_call_id"] for m in messages] == [bad["id"], "b"]
    assert "JSON" in messages[0]["content"] and messages[1]["content"] == "ok"
    blocks = [e["message"]["content"][0] for e in events if e["type"] == "user"]
    assert [(b["tool_use_id"], b["is_error"]) for b in blocks] == [(bad["id"], True), ("b", False)]
    assert [r["ok"] for r in traces.recent(session_id="fixture")] == [1, 0]


@pytest.mark.parametrize("raw", ['["a"]', '"{}"', "false", "null", "", [1]])
def test_mcp_non_object_does_not_break_rendering(raw, monkeypatch, ivyea_home):
    call = _parse("stream", raw, monkeypatch)
    dispatch = Mock(return_value=agent_loop.ToolResult(True, "unexpected"))
    monkeypatch.setattr(agent_loop, "dispatch_result", dispatch)
    messages = []
    agent_loop._dispatch_tool_calls(agent_loop.ToolContext(), messages, agent_loop.TurnStatus(1),
                                    [call], 0, 1, lambda _: None)
    dispatch.assert_not_called()
    assert "JSON" in messages[0]["content"]


def test_keep_legacy_nested_arguments(monkeypatch):
    for name, args in ((TOOL, {"arguments": {"query": "ok"}}),
                       ("mcp_call_tool", {"server": "fixture", "tool": "search", "arguments": '{"query":"ok"}'})):
        assert _parse("stream", json.dumps(args), monkeypatch, name)["arguments"] == args
    assert _parse("stream", "{", monkeypatch, "read_file")["arguments"] == {}


def test_stream_preserves_null_preamble_and_rejects_invalid_turn(ivyea_home, monkeypatch):
    def frame(index, **fields):
        call = {"index": index, "id": str(index), "function": fields}
        return "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [call]}}]})

    non_mcp = list(openai_compat.parse_sse([
        frame(0, name="read_file", arguments=None), frame(0, arguments='{"path":"x"}'),
    ]))[-1]
    assert non_mcp["tool_calls"][0]["arguments"] == {"path": "x"}

    def stream(messages, tools):
        if messages[-1]["role"] == "user":
            yield from openai_compat.parse_sse([
                frame(0, name=TOOL, arguments='{"limit":'), frame(1, name=TOOL, arguments=None),
                frame(1, arguments='{"limit":'), frame(1, arguments="2}"),
            ])
        else:
            assert messages[-3]["tool_calls"][0]["function"]["arguments"] == "{}"
            assert [m["tool_call_id"] for m in messages[-2:]] == ["0", "1"]
            assert "JSON" in messages[-2]["content"] and messages[-1]["content"] == "ok"
            yield {"type": "final", "content": "done"}

    dispatch = Mock(return_value=agent_loop.ToolResult(True, "ok"))
    monkeypatch.setattr(agent_loop, "dispatch_result", dispatch)
    ctx = agent_loop.ToolContext(session_id="stream")
    events = []
    result = agent_loop.run_turn_stream(
        SimpleNamespace(stream_chat=stream), ctx, [{"role": "user", "content": "hi"}],
        render=lambda _: None, narrate=lambda _: None, emit=events.append, max_steps=4,
    )
    dispatch.assert_called_once_with(TOOL, {"limit": 2}, ctx)
    assert result["text"] == "done"
    calls = next(e["message"]["content"] for e in events if e["type"] == "assistant")
    assert [c["id"] for c in calls] == ["0", "1"]
    assert [e["status"] for e in events if e["type"] == "step"] == ["running", "error", "running", "ok"]


def test_codex_false_is_not_an_empty_call(monkeypatch):
    assert _parse("codex", False, monkeypatch)["arguments"] is None
