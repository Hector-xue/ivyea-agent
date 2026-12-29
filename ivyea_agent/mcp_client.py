"""通用 MCP 客户端（极简 JSON-RPC over Streamable HTTP / SSE）。

只依赖 httpx，兼容 Python 3.9，不引官方 mcp SDK（其要求 3.10+ 且体积大）。
支持 http / sse / stdio 三种传输（远程 MCP 如领星网关，或本地 stdio server）。
协议覆盖 tools/resources/prompts；sampling/roots 暂不支持（运营场景用不到）。

通用设计：不写死任何厂商的工具名/字段——连上后 list_tools 自动发现，调用由
mcp.json 里的 dataSource 映射驱动（见 mcp_source.py）。
"""
from __future__ import annotations

import json
import subprocess
import time
from typing import Any, Optional

import httpx

from . import subproc_env


#: 一次工具调用最长多久（收到进度就一直等，到这里为止）
CALL_MAX = 15 * 60.0


class MCPError(Exception):
    pass


class MCPClient:
    def __init__(self, spec: dict[str, Any], timeout: float = 60.0):
        transport = (spec.get("transport") or "http").lower()
        if transport not in ("http", "sse", "stdio"):
            raise MCPError(f"不支持的 MCP 传输：{transport}")
        if transport in ("http", "sse") and not spec.get("url"):
            raise MCPError("MCP 服务器缺少 url")
        if transport == "stdio" and not spec.get("command"):
            raise MCPError("stdio MCP 服务器缺少 command")
        self.transport = transport
        self.command = spec.get("command", "")
        self.args = list(spec.get("args") or [])
        self.url: str = spec.get("url", "")
        self.headers: dict[str, str] = dict(spec.get("headers") or {})
        self.query: dict[str, str] = dict(spec.get("query") or {})
        # stdio 子进程的环境。这三个字段此前一个都没读 —— mcp.json 里早就写着
        # env 的服务器（如 sellersprite）其实一直没拿到密钥，只是因为多数
        # server 到真正调用工具时才校验，list_tools 能过，所以没人发现。
        self.env: dict[str, Any] = dict(spec.get("env") or {})
        self.env_passthrough: list[str] = [str(k) for k in (spec.get("env_passthrough") or [])]
        # **只有 `inherit_env: false` 才收紧。** 没写就继承全部环境，也就是
        # 这些字段存在之前的行为；`env` / `env_passthrough` 一律是**叠加**。
        #
        # 为什么不能拿"写过 env"当收紧信号（v1.15.8 的错）：`env` 这个字段在
        # v1.15.7 之前是**被静默忽略**的。用户在 mcp.json 里写它的时候，
        # 既不知道有"收紧"这回事，也没打算收紧 —— 他只是想给服务器加一个变量，
        # 而那个服务器同时还在靠 shell / systemd 里的其它变量工作。
        # 把"写过 env"读成"要收紧"，等于替他做了一个他从没做过的决定。
        #
        # 所以：升级完什么都不用改，原来能跑的照样跑，而且 env 从此真的生效
        # （以前写了也没用）。收紧走两条主动路径 —— `ivyea mcp add` 向导给新
        # 服务器写 `inherit_env: false`，以及 `ivyea mcp env <名> --secure`。
        self.inherit_env: bool = bool(spec.get("inherit_env", True))
        self.env_policy_declared: bool = "inherit_env" in spec
        self.timeout = timeout
        self.session_id: Optional[str] = None
        self._id = 0
        self._proc: subprocess.Popen | None = None
        #: 收到进度通知时调用；None = 不关心
        self.on_progress: Any = None

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json",
             "Accept": "application/json, text/event-stream", **self.headers}
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        # 登录得来的令牌。配置里自己写了 Authorization 的以配置为准。
        if self.url and not any(k.lower() == "authorization" for k in self.headers):
            from . import mcp_oauth
            tok = mcp_oauth.token(self.url)
            if tok:
                h["Authorization"] = f"Bearer {tok}"
        return h

    def _stream_call(self, body: dict[str, Any]) -> httpx.Response | dict[str, Any]:
        """工具调用：边收边看。对面只要还在发进度，就不算超时（总时长另有上限）。

        以前一次性等完整响应，60 秒没收完就当失败 —— 报告类工具在对面其实还跑着。
        """
        deadline = time.time() + max(self.timeout, CALL_MAX)
        with httpx.stream("POST", self.url, params=self.query or None, headers=self._headers(),
                          json=body, timeout=self.timeout) as resp:
            if resp.status_code >= 400 or "text/event-stream" not in resp.headers.get("content-type", ""):
                resp.read()
                return resp
            sid = resp.headers.get("mcp-session-id")
            if sid:
                self.session_id = sid
            for line in resp.iter_lines():
                if time.time() > deadline:
                    raise MCPError(f"调用超过 {int(CALL_MAX)} 秒")
                if not line.startswith("data:"):
                    continue
                try:
                    msg = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("method") == "notifications/progress" and self.on_progress:
                    try:
                        self.on_progress(msg.get("params") or {})
                    except Exception:  # noqa: BLE001 —— 画进度失败不能影响调用
                        pass
                elif msg.get("id") == body["id"]:
                    return msg
        raise MCPError("连接断开，没有收到结果")

    @staticmethod
    def _parse_response(resp: httpx.Response) -> Optional[dict[str, Any]]:
        ctype = resp.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            payload = None
            for line in resp.text.splitlines():
                if line.startswith("data:"):
                    try:
                        payload = json.loads(line[5:].strip())
                    except Exception:
                        pass
            return payload
        try:
            return resp.json()
        except Exception:
            return None

    def _rpc(self, method: str, params: Optional[dict] = None) -> Any:
        self._id += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            body["params"] = params
        if self.transport == "stdio":
            return self._rpc_stdio(body)
        resp = self._send(body)
        if isinstance(resp, dict):
            if resp.get("error"):
                raise MCPError(f"MCP 错误：{resp['error']}")
            return resp.get("result")
        if resp.status_code == 401:
            from . import mcp_oauth
            if mcp_oauth.token(self.url) and mcp_oauth.refresh(self.url):
                resp = self._send(body)
                if isinstance(resp, dict):
                    if resp.get("error"):
                        raise MCPError(f"MCP 错误：{resp['error']}")
                    return resp.get("result")
            if resp.status_code == 401 and "authorization" not in {k.lower() for k in self.headers}:
                raise MCPError("需要登录：在终端跑 `ivyea mcp login <名字>`（服务器上加 --no-browser）")
        sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
        if sid:
            self.session_id = sid
        if resp.status_code >= 400:
            raise MCPError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        data = self._parse_response(resp)
        if data is None:
            raise MCPError("空/不可解析的响应")
        if data.get("error"):
            raise MCPError(f"MCP 错误：{data['error']}")
        return data.get("result")

    def _send(self, body: dict[str, Any]) -> httpx.Response | dict[str, Any]:
        try:
            if body.get("method") == "tools/call":
                return self._stream_call(body)
            return httpx.post(self.url, params=self.query or None,
                              headers=self._headers(), json=body, timeout=self.timeout)
        except MCPError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise MCPError(f"连接失败：{exc}") from exc

    def child_env(self) -> dict[str, str]:
        """stdio server 子进程的环境：白名单 + 本服务器显式声明的那些。

        独立成方法而不是内联进 Popen，是为了能单独测 —— 直接断言"密钥不在里面"
        比起一个进程再去读它自己的环境要可靠得多。
        """
        return subproc_env.build_env(
            self.env,
            passthrough=self.env_passthrough,
            inherit_all=self.inherit_env,
        )

    def _ensure_stdio(self) -> subprocess.Popen:
        if self._proc and self._proc.poll() is None:
            return self._proc
        try:
            self._proc = subprocess.Popen(
                [self.command, *self.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                # 不带 env= 的话子进程会拿到父进程全部环境（含各家 API key）。
                env=self.child_env(),
            )
        except OSError as exc:
            raise MCPError(f"stdio 启动失败：{exc}") from exc
        return self._proc

    def _rpc_stdio(self, body: dict[str, Any]) -> Any:
        proc = self._ensure_stdio()
        if not proc.stdin or not proc.stdout:
            raise MCPError("stdio 管道不可用")
        proc.stdin.write(json.dumps(body, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        target_id = body.get("id")
        while True:
            line = proc.stdout.readline()
            if not line:
                err = proc.stderr.read() if proc.stderr else ""
                raise MCPError(f"stdio 连接已关闭：{err[:300]}")
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict) or type(data.get("id")) is not type(target_id) or data["id"] != target_id:
                continue
            if data.get("error"):
                raise MCPError(f"MCP 错误：{data['error']}")
            result = data.get("result")
            if body["method"] == "tools/call" and (
                not isinstance(result, dict)
                or not isinstance(result.get("isError", False), bool)
                or not (isinstance(result.get("content"), list) or isinstance(result.get("structuredContent"), dict))
            ):
                raise MCPError("MCP 错误：stdio 工具响应无效")
            return result

    def _notify(self, method: str, params: Optional[dict] = None) -> None:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if self.transport == "stdio":
            try:
                proc = self._ensure_stdio()
                if proc.stdin:
                    proc.stdin.write(json.dumps(body, ensure_ascii=False) + "\n")
                    proc.stdin.flush()
            except MCPError:
                pass
            return
        try:
            httpx.post(self.url, params=self.query or None,
                       headers=self._headers(), json=body, timeout=self.timeout)
        except Exception:
            pass  # 通知失败不致命

    def initialize(self) -> dict[str, Any]:
        res = self._rpc("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "ivyea-agent", "version": "0.1"},
        })
        self._notify("notifications/initialized")
        return res or {}

    def list_tools(self) -> list[dict[str, Any]]:
        res = self._rpc("tools/list")
        return (res or {}).get("tools", []) if isinstance(res, dict) else []

    def call_tool(self, name: str, arguments: Optional[dict] = None) -> dict[str, Any]:
        if arguments is not None and not isinstance(arguments, dict):
            raise MCPError("arguments 必须是 JSON 对象")
        params: dict[str, Any] = {"name": name, "arguments": {} if arguments is None else arguments}
        if self.transport != "stdio":
            params["_meta"] = {"progressToken": f"p{self._id + 1}"}
        return self._rpc("tools/call", params)

    def list_resources(self) -> list[dict[str, Any]]:
        res = self._rpc("resources/list")
        return (res or {}).get("resources", []) if isinstance(res, dict) else []

    def read_resource(self, uri: str) -> list[dict[str, Any]]:
        res = self._rpc("resources/read", {"uri": uri})
        return (res or {}).get("contents", []) if isinstance(res, dict) else []

    def list_prompts(self) -> list[dict[str, Any]]:
        res = self._rpc("prompts/list")
        return (res or {}).get("prompts", []) if isinstance(res, dict) else []

    def get_prompt(self, name: str, arguments: Optional[dict] = None) -> dict[str, Any]:
        return self._rpc("prompts/get", {"name": name, "arguments": arguments or {}}) or {}

    def close(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._proc.kill()
