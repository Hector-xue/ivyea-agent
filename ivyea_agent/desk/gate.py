"""本机策略。允许的目标由本机决定，服务端不能下发驱动、命令或配置。"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

from .commands import Command
from .protocol import Element, Window

DEFAULT_TYPES = ("desk.ping", "desk.inspect", "desk.goal", "desk.form")
BROWSERS = ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "superbrowser.exe", "ziniao.exe")
DEFAULT_APPS = {
    "lingxing": {"label": "领星 ERP", "hosts": ["lingxing.com"]},
    "seller_central": {"label": "亚马逊卖家后台", "hosts": [
        "sellercentral.amazon.com", "sellercentral.amazon.co.uk", "sellercentral-europe.amazon.com",
        "sellercentral.amazon.co.jp", "sellercentral.amazon.ca", "sellercentral.amazon.com.mx"]},
    "ads_console": {"label": "亚马逊广告控制台", "hosts": [
        "advertising.amazon.com", "advertising.amazon.co.uk", "advertising.amazon.co.jp", "advertising.amazon.ca"]},
}
# 紫鸟只是浏览器，标题里写着「紫鸟」不能证明当前站点可信。
DEFAULT_APPS["ziniao"] = {"label": "紫鸟浏览器", "processes": ["superbrowser.exe", "ziniao.exe"],
                          "hosts": [h for a in DEFAULT_APPS.values() for h in a["hosts"]]}
FORBIDDEN = re.compile(
    r"付款方式|收款|银行账[户号]|信用卡|payment (method|info)|bank account|credit card|deposit method|"
    r"删[除掉].{0,8}(商品|listing|产品|链接)|delete.{0,12}(listing|product)|关闭账[户号]|close (your )?account|"
    r"账[户号](信息|设置)|account (settings|info)|(?:接受|同意).{0,10}(条款|协议)|(?:accept|agree).{0,20}(terms|agreement)|"
    r"密码|口令|验证码|支付信息|password|passcode|captcha|one.time (code|password)|two.step|两步验证|二次验证|"
    r"地址栏|地址和搜索栏|address and search|omnibox|javascript:|file://|data:text/|powershell|cmd\.exe", re.I)
CONFIRM = re.compile(
    r"提交|发布|保存|确认|付款|支付|购买|删除|移除|发送|归档|启动|上架|下架|启用|停用|暂停|新建|创建|同意|"
    r"价格|改价|出价|竞价|预算|库存|应用更改|完成|更新|订单|授权|上传|"
    r"\b(submit|publish|save|launch|create|place order|pay|buy|delete|remove|send|confirm|archive|go live|apply|"
    r"bid|budget|price|update|finish|enable|disable|pause|activate|upload|authorize|agree|accept)\b", re.I)
_SAFE_NAV = re.compile(
    r"^(搜索|查[找询]|筛选|展开|收起|下一页|上一页|查看(详情)?|广告报表|广告活动|广告管理|编辑|添加筛选|"
    r"search|find|filter|next( page)?|previous( page)?|expand|collapse|view( details)?|edit|campaigns|reports)$", re.I)
ALLOWED_KEYS = ("escape", "pageup", "pagedown", "ctrl+s")


@dataclass
class Config:
    types: Tuple[str, ...] = DEFAULT_TYPES
    apps: Dict[str, Dict[str, Any]] = field(default_factory=lambda: copy.deepcopy(DEFAULT_APPS))
    confirm_timeout: int = 300
    takeover: bool = False
    vision: bool = False
    max_steps: int = 40
    handle: str = ""


def load(path: Optional[Path] = None) -> Config:
    if path is None:
        from .. import config
        path = Path(config.IVYEA_DIR) / "desk.json"
    try:
        raw = json.loads(Path(path).read_text("utf-8-sig"))
    except FileNotFoundError:
        return Config()
    except (OSError, ValueError) as e:
        raise ValueError("desk.json 读取失败，已停用节点。请检查配置") from e
    if not isinstance(raw, dict):
        raise ValueError("desk.json 必须是对象")
    apps = raw.get("apps", copy.deepcopy(DEFAULT_APPS))
    types = raw.get("types", list(DEFAULT_TYPES))
    if not isinstance(apps, dict) or not isinstance(types, list):
        raise ValueError("desk.json 的 apps 应为对象，types 应为列表")
    for name, spec in apps.items():
        if not isinstance(spec, dict) or not spec.get("hosts"):
            raise ValueError(f"请为 {name} 配置允许的 hosts")
        for k in ("hosts", "processes"):
            vals = spec.get(k, [])
            if not isinstance(vals, list) or not all(isinstance(v, str) and v.strip() for v in vals):
                raise ValueError(f"{name} 的 {k} 必须是字符串列表")
    return Config(types=tuple(t for t in types if t in DEFAULT_TYPES), apps=apps,
                  confirm_timeout=max(30, min(int(raw.get("confirm_timeout", 300)), 3600)),
                  takeover=raw.get("takeover") is True, vision=raw.get("vision") is True,
                  max_steps=max(1, min(200, int(raw.get("max_steps", 40)))), handle=str(raw.get("handle") or ""))


@dataclass(frozen=True)
class Decision:
    kind: str
    reason: str = ""


def check_task(cfg: Config, task: Dict[str, Any]) -> Optional[str]:
    kind = task.get("type")
    if kind not in cfg.types or kind not in DEFAULT_TYPES:
        return "本机没有允许这类任务"
    if kind == "desk.ping":
        return None
    p = task.get("params")
    if not isinstance(p, dict) or not isinstance(p.get("app"), str) or p["app"] not in cfg.apps:
        return "目标不在本机允许的应用中"
    if kind == "desk.form":
        if set(p) != {"app", "packet"} or not isinstance(p["packet"], str) or len(p["packet"]) > 64000:
            return "只接受已登记的业务表单"
        return None
    if kind == "desk.inspect":
        if not isinstance(p.get("region", ""), str):
            return "读取区域必须是文字"
        return None
    if not isinstance(p.get("goal"), str) or not 0 < len(p["goal"].strip()) <= 2000:
        return "请填写目标，最多 2000 字"
    if p.get("mode", "background") not in ("background", "dry", "takeover"):
        return "未知操作模式"
    if p.get("mode") == "takeover" and not cfg.takeover:
        return "本机未启用接管模式，请先在 desk.json 允许并在电脑旁确认"
    if type(p.get("max_steps", 40)) is not int:
        return "步数必须是整数"
    return None


def window_ok(cfg: Config, app: str, window: Window) -> Optional[str]:
    spec = cfg.apps.get(app) or {}
    if cfg.handle and cfg.handle != window.handle:
        return "窗口与本机指定的窗口不符"
    processes = spec.get("processes", BROWSERS)
    if window.process.lower() not in {p.lower() for p in processes}:
        return "浏览器进程不在允许列表中"
    try:
        url = urlsplit(window.url)
        host = (url.hostname or "").lower()
        if url.scheme != "https" or url.username is not None or url.port not in (None, 443) or not host:
            return "无法确认当前网页是允许的 HTTPS 站点"
    except ValueError:
        return "无法核实当前网页地址"
    if not any(host == h.lower() or host.endswith("." + h.lower()) for h in spec.get("hosts", [])):
        return "当前网页不在允许的网站里"
    return None


def classify(cmd: Command, element: Optional[Element]) -> Decision:
    if cmd.verb in ("read", "wait", "done", "fail", "ask"):
        return Decision("allow")
    if cmd.verb == "key":
        if cmd.value.lower() not in ALLOWED_KEYS:
            return Decision("deny", "本机不允许这个快捷键")
        if cmd.value.lower() == "ctrl+s":
            return Decision("confirm", "保存可能会修改数据")
        return Decision("allow")
    if cmd.verb not in ("click", "type", "select", "toggle", "expand", "collapse", "scroll"):
        return Decision("deny", "未知动作")
    if not element or not element.enabled or element.password:
        return Decision("deny", "控件不可用或属于敏感输入框")
    name = element.name.strip()
    if FORBIDDEN.search(f"{name} {element.value} {cmd.value}"):
        return Decision("deny", "账户、支付信息、删商品、条款或登录验证均禁止操作")
    if cmd.verb == "type" and element.role not in ("edit", "combo", "spin"):
        return Decision("deny", "只允许向输入框写入文字")
    if cmd.verb in ("scroll", "collapse", "expand"):
        return Decision("allow")
    # 没有把握的按钮一律停下，避免模型通过未知语言、图标或指向父容器绕过确认。
    if (not name or CONFIRM.search(name) or
            (cmd.verb in ("click", "toggle", "select") and not _SAFE_NAV.fullmatch(name))):
        return Decision("confirm", f"请核对「{name or '无名称控件'}」的操作及影响")
    return Decision("allow")
