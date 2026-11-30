"""远程 MCP 服务器的授权登录（OAuth 2.1：资源元数据发现 + 动态注册 + PKCE）。

    ivyea mcp login <名字>              浏览器登录，本机回调
    ivyea mcp login <名字> --no-browser  打印链接，登录后把回调地址粘回来（服务器上用这个）

令牌存 ~/.ivyea/mcp_oauth.json（0600），只按服务器地址发给对应的那一家；过期自动续。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import threading
import time
import urllib.parse
from typing import Any, Callable

import httpx

from . import config

_lock = threading.RLock()
_T = 20.0


class OAuthError(Exception):
    pass


def _file():
    return config.IVYEA_DIR / "mcp_oauth.json"


def _load() -> dict[str, Any]:
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict[str, Any]) -> None:
    import os
    config.ensure_dirs()
    tmp = _file().with_suffix(".json.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False))
    tmp.replace(_file())


def key_of(url: str) -> str:
    u = urllib.parse.urlsplit(url)
    return f"{u.scheme}://{u.netloc}{u.path.rstrip('/')}"


def _secure(url: str) -> bool:
    u = urllib.parse.urlsplit(url)
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1"))


def _get_json(url: str) -> dict[str, Any] | None:
    if not _secure(url):
        raise OAuthError(f"授权地址不是 https，拒绝：{url}")
    try:
        r = httpx.get(url, timeout=_T, headers={"Accept": "application/json"}, follow_redirects=False)
    except httpx.HTTPError as e:
        raise OAuthError(f"连不上 {url}：{e}") from e
    if r.status_code != 200:
        return None
    try:
        d = r.json()
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def discover(url: str, www_authenticate: str = "") -> dict[str, Any]:
    """找授权服务器的元数据。"""
    u = urllib.parse.urlsplit(url)
    origin = f"{u.scheme}://{u.netloc}"
    meta = None
    m = re.search(r'resource_metadata="?([^",\s]+)', www_authenticate or "")
    cands = ([m.group(1)] if m else []) + [
        f"{origin}/.well-known/oauth-protected-resource{u.path.rstrip('/')}",
        f"{origin}/.well-known/oauth-protected-resource"]
    for c in dict.fromkeys(cands):
        meta = _get_json(c)
        if meta:
            break
    issuer = str(((meta or {}).get("authorization_servers") or [origin])[0])
    i = urllib.parse.urlsplit(issuer)
    base, path = f"{i.scheme}://{i.netloc}", i.path.rstrip("/")
    for c in dict.fromkeys((f"{base}/.well-known/oauth-authorization-server{path}",
                            f"{base}/.well-known/openid-configuration{path}",
                            f"{issuer.rstrip('/')}/.well-known/openid-configuration")):
        d = _get_json(c)
        if d and d.get("authorization_endpoint") and d.get("token_endpoint"):
            for k in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
                if d.get(k) and not _secure(str(d[k])):
                    raise OAuthError(f"授权服务器给的 {k} 不是 https，拒绝")
            return {"as": d, "resource": str((meta or {}).get("resource") or key_of(url)),
                    "scopes": (meta or {}).get("scopes_supported") or []}
    raise OAuthError("这个服务器没有提供授权信息，可能要用密钥而不是登录。")


def _post_form(url: str, data: dict[str, str]) -> dict[str, Any]:
    try:
        r = httpx.post(url, data=data, timeout=_T, headers={"Accept": "application/json"})
    except httpx.HTTPError as e:
        raise OAuthError(f"连不上授权服务器：{e}") from e
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 400 or not isinstance(d, dict) or not d.get("access_token"):
        raise OAuthError(f"授权失败：{(d or {}).get('error_description') or (d or {}).get('error') or r.status_code}")
    return d


def begin(url: str, redirect_uri: str, www_authenticate: str = "") -> dict[str, Any]:
    info = discover(url, www_authenticate)
    meta = info["as"]
    client = (_load().get(key_of(url)) or {}).get("client") or {}
    if client.get("redirect_uri") != redirect_uri:
        reg = meta.get("registration_endpoint")
        if not reg:
            raise OAuthError("授权服务器不支持自动注册客户端，没法登录。")
        try:
            r = httpx.post(reg, timeout=_T, json={
                "client_name": "Ivyea Agent", "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                "token_endpoint_auth_method": "none"})
            d = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise OAuthError(f"注册客户端失败：{e}") from e
        if r.status_code >= 400 or not d.get("client_id"):
            raise OAuthError(f"注册客户端失败：HTTP {r.status_code}")
        client = {"client_id": d["client_id"], "client_secret": d.get("client_secret") or "",
                  "redirect_uri": redirect_uri}
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    q = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect_uri,
         "code_challenge": challenge, "code_challenge_method": "S256", "state": state, "resource": info["resource"]}
    if info["scopes"]:
        q["scope"] = " ".join(info["scopes"])
    sep = "&" if "?" in meta["authorization_endpoint"] else "?"
    return {"url": url, "authorize_url": meta["authorization_endpoint"] + sep + urllib.parse.urlencode(q),
            "state": state, "verifier": verifier, "client": client, "token_endpoint": meta["token_endpoint"],
            "resource": info["resource"]}


def finish(flow: dict[str, Any], callback: str) -> None:
    """callback：完整回调地址。state 对不上一律拒绝（防串号）。"""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(callback).query)
    if q.get("error"):
        raise OAuthError("对方拒绝了授权：" + (q.get("error_description") or q["error"])[0])
    if not secrets.compare_digest((q.get("state") or [""])[0].encode(), flow["state"].encode()):
        raise OAuthError("回调的 state 对不上，已拒绝。请重新登录。")
    code = (q.get("code") or [""])[0]
    if not code:
        raise OAuthError("回调里没有授权码。")
    c = flow["client"]
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": c["redirect_uri"],
            "client_id": c["client_id"], "code_verifier": flow["verifier"], "resource": flow["resource"]}
    if c.get("client_secret"):
        data["client_secret"] = c["client_secret"]
    _store(flow["url"], _post_form(flow["token_endpoint"], data),
           {"client": c, "token_endpoint": flow["token_endpoint"], "resource": flow["resource"]})


def _store(url: str, tok: dict[str, Any], extra: dict[str, Any] | None = None) -> None:
    with _lock:
        d = _load()
        row = {**(d.get(key_of(url)) or {}), **(extra or {})}
        row["access_token"] = tok["access_token"]
        if tok.get("refresh_token"):
            row["refresh_token"] = tok["refresh_token"]
        try:
            row["expires_at"] = time.time() + float(tok.get("expires_in") or 0) if tok.get("expires_in") else 0
        except (TypeError, ValueError):
            row["expires_at"] = 0
        d[key_of(url)] = row
        _save(d)


def token(url: str) -> str:
    """现用令牌；快过期就续。没登录过返回空串。"""
    with _lock:
        row = _load().get(key_of(url)) or {}
        if not row.get("access_token"):
            return ""
        if row.get("expires_at") and row["expires_at"] - time.time() < 60 and row.get("refresh_token"):
            return refresh(url) or row["access_token"]
        return row["access_token"]


def refresh(url: str) -> str:
    with _lock:
        row = _load().get(key_of(url)) or {}
        if not row.get("refresh_token") or not row.get("client"):
            return ""
        data = {"grant_type": "refresh_token", "refresh_token": row["refresh_token"],
                "client_id": row["client"]["client_id"], "resource": row.get("resource") or key_of(url)}
        if row["client"].get("client_secret"):
            data["client_secret"] = row["client"]["client_secret"]
        try:
            _store(url, _post_form(row["token_endpoint"], data))
        except OAuthError:
            return ""
        return (_load().get(key_of(url)) or {}).get("access_token", "")


def logout(url: str) -> bool:
    with _lock:
        d = _load()
        had = d.pop(key_of(url), None) is not None
        if had:
            _save(d)
        return had


def login(url: str, *, browser: bool = True, say: Callable[[str], None] = print,
          ask: Callable[[str], str] = input, timeout: float = 300.0) -> None:
    """命令行登录。"""
    if not browser:
        flow = begin(url, "http://127.0.0.1:8732/callback")
        say("在任意浏览器打开下面的链接登录。登录完会跳到一个打不开的 127.0.0.1 页面，"
            "把地址栏里的整条地址复制回来：\n" + flow["authorize_url"])
        finish(flow, ask("回调地址：").strip())
        return
    import webbrowser
    from http.server import BaseHTTPRequestHandler, HTTPServer
    got: dict[str, str] = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            pass

        def do_GET(self) -> None:  # noqa: N802
            ok = self.path.startswith("/callback")
            if ok:
                got["path"] = self.path
            raw = "<meta charset=utf-8>登录完成，可以关掉这个页面了。".encode() if ok else b""
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(raw)

    srv = HTTPServer(("127.0.0.1", 0), H)
    srv.timeout = 1
    try:
        flow = begin(url, f"http://127.0.0.1:{srv.server_port}/callback")
        say("正在打开浏览器登录；没弹出来就手动打开：\n" + flow["authorize_url"])
        webbrowser.open(flow["authorize_url"])
        end = time.time() + timeout
        while "path" not in got and time.time() < end:
            srv.handle_request()
    finally:
        srv.server_close()
    if "path" not in got:
        raise OAuthError("等待登录超时。")
    finish(flow, "http://127.0.0.1" + got["path"])
