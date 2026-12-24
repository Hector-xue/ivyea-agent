"""出站长轮询客户端。任务只领取一次，网络错误后不重试可能已执行的写入。"""
from __future__ import annotations

import getpass
import os
import platform
import re
import sys
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

import httpx

from .. import __version__
from . import member, runner
from .drivers.windows import StopSignal


class Revoked(RuntimeError):
    pass


def server_url(url):
    url = url.strip().rstrip("/")
    parsed = urlsplit(url)
    local = parsed.hostname in ("127.0.0.1", "localhost", "::1")
    if not (parsed.scheme == "https" or (parsed.scheme == "http" and local)) or not parsed.hostname or (
            parsed.username is not None or parsed.query or parsed.fragment or "\\" in url or any(c.isspace() for c in url)):
        raise ValueError("请输入工作台 HTTPS 地址，仅本机回环地址允许 HTTP")
    return url


def _vault():
    if sys.platform != "win32":
        raise ValueError("记住令牌仅支持 Windows 凭据管理器")
    try:
        from keyring.backends.Windows import WinVaultKeyring
    except ImportError:
        raise ValueError("请先安装 keyring，或去掉 --remember 后手动输入") from None
    return WinVaultKeyring()


def credential(url, remember=False, forget=False):
    """不收命令行明文，不允许把凭据管理器里的令牌发送到另一个地址。"""
    name = "IvyeaDesk:" + url
    if forget:
        vault = _vault()
        if vault.get_password(name, "node"):
            vault.delete_password(name, "node")
        return ""
    token = os.environ.get("IVYEA_NODE_TOKEN", "").strip()
    if not token and sys.platform == "win32" and not remember:
        try:
            token = _vault().get_password(name, "node") or ""
        except ValueError:
            token = ""
    if not token:
        if not sys.stdin.isatty():
            raise ValueError("请在本机终端输入令牌，或先运行 ivyea node pair --server 工作台地址")
        token = getpass.getpass("粘贴一次性显示的电脑令牌（输入隐藏）：").strip()
    if not re.fullmatch(r"ivnode_[A-Za-z0-9_-]{32,100}", token):
        raise ValueError("令牌格式不正确")
    return token


def remember_verified(url, token):
    _vault().set_password("IvyeaDesk:" + server_url(url), "node", token)


def local_confirm(step):
    """关键步骤用本机独立弹窗，默认选否，超时按拒绝。"""
    if sys.platform != "win32":
        return False
    import ctypes
    summary = step.get("summary", "")[:400]
    window = step.get("window", "")[:120]
    timeout = int(step.get("timeout_s", 60))
    if step.get("readback"):
        summary += "\n" + "\n".join(f"{k}  {str(v)[:90]}" for k, v in step["readback"].items())
    text = f"目标窗口：{window}\n\n请求：{summary}\n\n仅允许本次操作？{timeout} 秒后自动拒绝。"
    try:
        return ctypes.windll.user32.MessageBoxTimeoutW(None, text, "Ivyea · 本机确认",
                                                       0x104 | 0x30 | 0x40000, 0, timeout * 1000) == 6
    except (AttributeError, OSError):
        return False


@contextmanager
def connection(url, token):
    with httpx.Client(base_url=server_url(url) + "/api/desk-node/",
                      headers={"Authorization": "Bearer " + token},
                      follow_redirects=False, trust_env=False, timeout=httpx.Timeout(40, connect=10)) as client:
        yield client


class Node:
    def __init__(self, client, driver, cfg, *, local=local_confirm, brain=None, scripts=None, stop=None):
        self.http, self.driver, self.cfg = client, driver, cfg
        self.local, self.brain, self.scripts = local, brain, scripts
        self.stop = stop or StopSignal()
        self.last_info = None

    def post(self, path, data=None):
        response = self.http.post(path, json=data or {})
        if response.status_code in (401, 403):
            raise Revoked("电脑令牌无效或已吊销，请到系统配置重新配对")
        response.raise_for_status()
        return response.json()

    def info(self):
        ready, _ = self.driver.available()
        allowed = [t for t in self.cfg.types if ready or t == "desk.ping"]
        scopes = member.scopes() if ready and platform.system() == "Windows" else []
        allowed.extend(member.enabled_types(scopes))
        health = self.scripts.health() if self.scripts and hasattr(self.scripts, "health") else {}
        return {"platform": platform.system() + " " + platform.release(), "version": __version__,
                "drivers": [self.driver.name] if ready else [], "apps": list(self.cfg.apps),
                "types": allowed, "member_scopes": scopes, "script_health": health,
                "locked": self.driver.locked() if ready else False}

    def hello(self):
        info = self.info()
        data = self.post("hello", info)
        self.last_info = info
        return data

    def once(self, wait=25):
        if self.info() != self.last_info:
            self.hello()
        task = self.post(f"poll?wait={wait}").get("task")
        if not task:
            return None
        tid = task.get("id")
        if not isinstance(tid, str) or not re.fullmatch(r"t_[a-f0-9]{16}", tid):
            raise ValueError("工作台返回的任务编号无效")
        path = f"tasks/{tid}/"

        def report(kind, body=None):
            res = self.post(path + "report", {"kind": kind, "body": body or {}})
            if res.get("cancel") is not False:
                raise runner.Stopped("任务已取消或已过期")
            return res

        def confirm(body):
            end = time.monotonic() + self.cfg.confirm_timeout
            cid = report("confirm", body).get("confirm_id")
            if not isinstance(cid, str) or not re.fullmatch(r"c_[a-f0-9]{12}", cid):
                return False
            while time.monotonic() < end and not self.stop.interrupted():
                answer = self.post(path + f"confirms/{cid}/wait?wait=2")
                if answer.get("cancel") or self.stop.interrupted():
                    return False
                if answer.get("decision") is not None:
                    return answer["decision"] == "approve" and time.monotonic() < end
            return False

        def download(index):
            data = bytearray()
            with self.http.stream("GET", path + f"images/{index}") as response:
                response.raise_for_status()
                if response.headers.get("content-type") not in ("image/jpeg", "image/png", "image/webp"):
                    raise runner.Stopped("成图响应不是可用的图片")
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 15_000_000 or self.stop.interrupted():
                        raise runner.Stopped("成图过大或已中断")
            return bytes(data)

        hooks = runner.Hooks(download=download, report=lambda s: report("step", s), check=lambda: report("check"),
                              confirm=confirm, local=self.local, interrupted=self.stop.interrupted)
        if hasattr(self.driver, "disarm"):
            self.driver.disarm()
        report("start")
        if str(task.get("type")).startswith("member."):
            if task["type"] not in self.info()["types"] or self.driver.locked():
                result = {"ok": False, "error": "本机会员授权未开启或电脑已锁屏"}
            else:
                def check_member():
                    if self.driver.locked():
                        raise member.browser.Halt("电脑已锁屏，已停止会员查询")
                    report("check")
                hooks.check = check_member
                result = member.run(task, hooks, self.brain)
        else:
            result = runner.run(task, self.driver, self.cfg, hooks=hooks, brain=self.brain, scripts=self.scripts)
        if hasattr(self.driver, "disarm"):
            self.driver.disarm()
        if result.get("suspend"):
            report("suspend", {"reason": result["reason"]})
            self.hello()
        else:
            self.post(path + "finish", result)
        return result

    def loop(self, once=False):
        backoff = 1
        while not self.stop.interrupted():
            try:
                self.once(0 if once else 25)
                if once:
                    return
                backoff = 1
            except Revoked:
                raise
            except (httpx.HTTPError, runner.Stopped, ValueError) as e:
                if once:
                    raise
                self.last_info = None
                print(f"节点通信中断（{type(e).__name__}），{backoff} 秒后重连。未完成的写入不会重做。", file=sys.stderr)
                self.stop.stop.wait(backoff)
                backoff = min(backoff * 2, 60)
