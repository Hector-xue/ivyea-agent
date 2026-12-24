"""首批固定表单剧本。服务端只能给字段值，标签、动作、按钮完全在本机定义。"""
from __future__ import annotations

import io
import json
import re
import tempfile
import time
from pathlib import Path

from . import gate, tree
from .commands import Command
from .protocol import DriverError

TEMPLATES = {
    "seller.listing": ("seller_central", ("提交", "提交商品", "发布商品", "保存并完成", "submit", "save and finish")),
    "lingxing.listing": ("lingxing", ("发布", "立即刊登", "刊登", "发布商品", "publish")),
    "ads.create": ("ads_console", ("创建广告活动", "创建活动", "create campaign", "save as paused")),
    "ads.change": ("ads_console", ("应用更改", "保存", "保存更改", "save", "apply changes")),
}
LISTING = {
    "sku": ("sku", "seller sku", "卖家 sku", "卖家sku", "卖家库存单位"),
    "item_name": ("item name", "product title", "title", "商品名称", "标题", "商品标题"),
    "brand": ("brand", "brand name", "品牌", "品牌名称"),
    "product_type": ("商品类型", "产品类型", "product type"),
    "condition": ("condition", "item condition", "商品状况", "商品成色"),
    "generic_keyword": ("搜索关键词", "搜索词", "generic keyword", "search terms"),
    "product_description": ("描述", "商品描述", "产品描述", "product description"),
    "gtin": ("external product id", "product id", "商品编码", "商品 id", "商品id", "upc", "gtin", "ean"),
    "exemption": ("我没有商品编码", "gtin exemption", "gtin 豁免", "i don't have a product id"),
    "price": ("价格", "售价", "您的价格", "price", "your price", "standard price"),
    "stock": ("数量", "库存", "可售数量", "quantity", "available quantity"),
    **{f"bullet_{n}": (f"bullet point {n}", f"卖点 {n}", f"要点 {n}", f"五点描述 {n}") for n in range(1, 6)},
}
ADS = {
    "sku": LISTING["sku"],
    "campaign": ("活动名称", "广告活动名称", "campaign name"),
    "group": ("广告组名称", "ad group name"),
    "budget": ("每日预算", "日预算", "daily budget"),
    "bid": ("竞价", "默认竞价", "出价", "default bid", "bid"),
    "match": ("匹配类型", "match type", "投放类型", "targeting type"),
    "keywords": ("输入关键词", "关键词", "enter keywords", "keywords"),
    "state": ("广告活动状态", "campaign state", "状态", "status"),
}
NORMAL = {"new_new": ("new", "新品", "全新"), "PAUSED": ("paused", "暂停", "已暂停"),
          "EXACT": ("exact", "精准", "精确"), "PHRASE": ("phrase", "词组"), "AUTO": ("auto", "automatic", "自动投放")}
COUNTRY = {"US": ("united states", "美国"), "UK": ("united kingdom", "英国"), "JP": ("japan", "日本"),
           "CA": ("canada", "加拿大"), "DE": ("germany", "德国"), "FR": ("france", "法国"),
           "MX": ("mexico", "墨西哥"), "IT": ("italy", "意大利"), "ES": ("spain", "西班牙")}
INPUTS = {"edit", "spin", "combo", "check", "radio"}
CHALLENGE = re.compile("captcha|verify you are human|账号警告|账户警告|验证码|登录失效|安全验证|sign in to continue", re.I)


def _norm(text):
    return " ".join(text.casefold().strip("* :：").split())


def _validate(app, raw):
    try:
        packet = json.loads(raw)
        template = packet["template"]
        cfg = TEMPLATES[template]
        labels = ADS if template.startswith("ads.") else LISTING
        fields = packet["fields"]
        images = packet.get("images", [])
        if (cfg[0] != app or set(packet) - {"template", "fields", "images", "shop", "site", "intent", "sku",
                                           "expires", "target_id", "sid", "before"}
                or not isinstance(fields, dict) or (not fields and not images) or set(fields) - labels.keys()
                or not isinstance(images, list) or len(images) > 9
                or any(not isinstance(i, str) or not re.fullmatch(r"[\w-]{43}", i) for i in images)
                or not 0 < packet["expires"] - time.time() <= 2100
                or not re.fullmatch("[A-Z]{2}", packet["site"])
                or not isinstance(packet["shop"], str) or not packet["shop"].strip()
                or any(not isinstance(v, str) or not v or len(v) > 5000 or "\x00" in v for v in fields.values())):
            raise ValueError
        if (template != "ads.change" and "target_id" in packet) or (template == "ads.change" and "sku" in packet):
            raise ValueError
        if template.startswith("ads.") and (not isinstance(packet["sid"], str) or not packet["sid"].strip()):
            raise ValueError
        if "before" in packet and template != "ads.change":
            raise ValueError
        if template == "ads.create":
            if images or not {"sku", "campaign", "group", "bid", "budget", "match", "state"} <= fields.keys() \
                    or fields.get("state") != "PAUSED":
                raise ValueError
        elif template == "ads.change":
            if (images or not packet["target_id"] or len(fields) != 1 or not set(fields) <= {"bid", "budget"}
                    or not isinstance(packet["before"], dict) or packet["before"].keys() != fields.keys()):
                raise ValueError
            key = next(iter(fields))
            old, new = float(packet["before"][key]), float(fields[key])
            if (not 0 < old < float("inf") or not 0 < new < float("inf") or
                    (key == "bid" and abs(new / old - 1) > .15 + 1e-9)):
                raise ValueError
        elif packet["intent"] == "create":
            if (not {"sku", "brand", "product_type", "item_name", "price", "stock", "condition"} <= fields.keys()
                    or not images or fields["sku"] != packet["sku"]):
                raise ValueError
        elif packet["intent"] != "edit" or not packet["sku"] or set(fields) & {
                "brand", "product_type", "sku", "condition", "gtin", "exemption"}:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise DriverError("表单任务无效、已过期或不在本机允许范围") from None
    return packet, labels, cfg[1]


def _page(s, packet):
    s.current(unchanged=True)
    if time.time() >= packet["expires"]:
        raise DriverError("表单任务已过期")
    elements = list(tree.walk(s.root))
    if any(CHALLENGE.search(e.name) for e in elements):
        raise DriverError("遇到验证码、登录失效或账号警告，立即停止")
    identities = {_norm(e.name) for e in elements if e.role in {"button", "heading", "text", "cell", "combo", "status"}}
    identities.update(_norm(e.value) for e in elements if e.role == "combo")
    if _norm(packet["shop"]) not in identities:
        raise DriverError("无法核对店铺，请切到工单指定的店铺页面")
    site = packet["site"]
    if not identities.intersection({site.lower(), *COUNTRY.get(site, ())}):
        raise DriverError("无法核对站点，已停止")
    if packet.get("intent") == "edit" or packet["template"] == "ads.change":
        identity = packet["target_id"] if packet["template"] == "ads.change" else packet["sku"]
        if identity not in {e.value or e.name for e in elements if e.role in {"edit", "cell", "text", "heading"}}:
            raise DriverError("无法核对原 SKU 或广告对象编号")
    return [(i, tree.find(s.root, ref)) for i, ref in s.refs.items()]


def _match(s, p, names, roles):
    hit = [(i, e) for i, e in _page(s, p) if e and not e.password and e.role in roles and _norm(e.name) in names]
    return hit[0] if len(hit) == 1 else (None, None)


def _value(element):
    if element.role in {"check", "radio"}:
        return "" if element.checked is None else str(element.checked).lower()
    return element.value


def _equal(k, actual, expected):
    if k in {"price", "stock", "budget", "bid"}:
        try:
            from decimal import Decimal, InvalidOperation
            return Decimal(actual).is_finite() and Decimal(actual) == Decimal(expected)
        except InvalidOperation:
            return False
    if k in {"condition", "state", "match"} and expected in NORMAL:
        return _norm(actual) in NORMAL[expected] or actual == expected
    return actual == expected


def _upload(s, packet):
    from PIL import Image

    n = len(packet["images"])
    _, button = _match(s, packet, {"上传图片", "选择图片", "上传商品图片", "upload images", "upload photos",
                                   "add images", "choose files"}, {"button"})
    if not button or not button.enabled or not s.hooks.download or not hasattr(s.driver, "upload"):
        return []
    summary = f"向 {packet['shop']} 的 {packet['sku']} 上传 {n} 张本次工单的商品图"
    action = {"kind": "act", "action": "upload", "summary": summary, "risk": "R3", "window": s.window.title}
    if gate.classify(Command("click"), button).kind == "deny":
        raise DriverError("该上传控件无法安全使用")
    with tempfile.TemporaryDirectory(prefix="ivyea-") as tmp:
        files = []
        for i in range(n):
            s.stop_check()
            data = s.hooks.download(i)
            target = Path(tmp) / f"image-{i+1:02d}.jpg"
            with Image.open(io.BytesIO(data)) as img:
                if img.format not in {"JPEG", "PNG", "WEBP"} or img.width * img.height > 40_000_000:
                    raise DriverError("仅可上传有效的商品图片")
                img.convert("RGB").save(target, "JPEG", quality=97, subsampling=0)
            files.append(target)
        _page(s, packet)
        s._permission(action, button, gate.Decision("confirm", "只允许上传本次工单的成图"))
        s.acted = True
        s.driver.upload(s.window, button.ref, files, s.hooks.check)
        s.steps += 1
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            s.current(unchanged=True)
            s.observe()
            names = {v for _, e in _page(s, packet) if e and not e.password for v in [e.name, e.value]}
            if all(f.name in names for f in files):
                s.hooks.report({**action, "note": "已核对网页上的图片文件名", "ok": True})
                return [f.name for f in files]
            time.sleep(.5)
    return []


def execute(s, raw):
    p, labels, buttons = _validate(s.app, raw)
    s.expires = p["expires"]
    fields = p["fields"]
    seen = [e.name for _, e in _page(s, p) if e and not e.password and e.role in INPUTS
            and not gate.FORBIDDEN.search(e.name)]
    missing, done = [], {}
    for key, previous in p.get("before", {}).items():
        _, element = _match(s, p, labels[key], INPUTS)
        if not element or not _equal(key, _value(element), previous):
            raise DriverError("未能核对广告原值或原值已改变，拒绝覆盖")
    # 不执行页面文字或服务端发来的步骤。遍历顺序固定，对已满足的字段只读。
    for key in labels:
        if key not in fields:
            continue
        expected = fields[key]
        index, element = _match(s, p, labels[key], INPUTS)
        if not element or _equal(key, _value(element), expected):
            continue
        if not element.enabled or element.role not in {"edit", "spin"} or key in {"state", "condition", "match", "exemption"}:
            continue
        if element.value and p.get("intent") == "create" and key == "sku":
            raise DriverError("当前页面已填其他 SKU，拒绝覆盖")
        s.execute(Command("type", index, expected))
    for key, value in fields.items():
        _, element = _match(s, p, labels[key], INPUTS)
        if element and _equal(key, _value(element), value):
            done[element.name] = _value(element)
        else:
            missing.append(labels[key][0])
    files = []
    if not missing and p.get("images"):
        files = _upload(s, p)
        if not files:
            missing.append("图片上传和文件名回读")
        else:
            done["图片"] = "、".join(files)
    submit, button = _match(s, p, buttons, {"button"})
    if not button or not button.enabled:
        missing.append("唯一可用的提交按钮")
    result = {"template": p["template"], "revision": 1, "seen": seen, "readback": done,
              "missing": missing, "submitted": False}
    if missing:
        return {**result, "summary": "已停在提交前，请核对未匹配字段或按钮：" + "、".join(missing)}
    # 图片回传或页面联动也可能使刚填好的值改变。
    for key, value in fields.items():
        _, element = _match(s, p, labels[key], INPUTS)
        if not element or not _equal(key, _value(element), value):
            raise DriverError("提交前字段已改变，请重新核对")
    identity = {"店铺": p["shop"], "站点": p["site"], "对象": p.get("target_id") or p.get("sku", "")}
    if p.get("before"):
        identity["原值"] = str(next(iter(p["before"].values())))
    s.execute(Command("click", submit), readback={**identity, **done})
    return {**result, "submitted": True, "summary": "已点击提交，请核对平台状态"}
