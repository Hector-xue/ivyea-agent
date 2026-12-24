"""Listings Items 2021-08-01 和 Product Type Definitions 2020-09-01。

只接受已配置的卖家/站点。创建前确认 SKU 不存在，编辑只替换点名的顶层属性。
预校验和提交共用构造器。提交前重新读同一 SKU 并校验预览指纹。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from typing import Any
from urllib.parse import quote, urlsplit

from . import amazon_spapi as sp

DEFINITIONS = "/definitions/2020-09-01/productTypes"
ITEMS = "/listings/2021-08-01/items"
EDITABLE = frozenset({"item_name", "bullet_point", "product_description", "generic_keyword",
                      "purchasable_offer", "fulfillment_availability", "main_product_image_locator",
                      *(f"other_product_image_locator_{n}" for n in range(1, 9))})


def _name(value: Any, pattern: str, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(pattern, value) or value in {".", ".."}:
        raise ValueError(f"{label} 不合法")
    return value


def _fingerprint(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def _schema(ref: dict) -> dict:
    """只从 PTD 返回的 Amazon S3 签名链接下载，不转发 LWA 或跟随跳转。"""
    import httpx

    link = ref["link"]
    url = link["resource"]
    parts = urlsplit(url)
    if (link.get("verb") != "GET" or parts.scheme != "https" or parts.username is not None
            or parts.port not in (None, 443) or not re.fullmatch(
                r"(?:[a-z0-9.-]+\.)?s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com", parts.hostname or "")):
        raise ValueError("商品类型定义不是可信的 Amazon S3 链接")
    raw = bytearray()
    try:
        with httpx.stream("GET", url, timeout=25, follow_redirects=False) as res:
            if res.status_code != 200:
                raise ValueError(f"下载商品类型定义失败（HTTP {res.status_code}）")
            for part in res.iter_bytes():
                raw.extend(part)
                if len(raw) > 12_000_000:
                    raise ValueError("商品类型定义超过大小限制")
    except httpx.HTTPError:
        raise ValueError("下载商品类型定义失败，请稍后重试") from None
    # PTD 模型指定的传输校验和，不用作鉴权。
    checksum = base64.b64encode(hashlib.md5(raw, usedforsecurity=False).digest()).decode()
    if not hmac.compare_digest(checksum, ref["checksum"]):
        raise ValueError("商品类型定义校验和不符")
    schema = json.loads(raw)
    if not isinstance(schema.get("properties"), dict):
        raise ValueError("商品类型缺少字段定义")
    return schema


def definition(market: dict, params: dict) -> dict:
    query = {"marketplaceIds": [market["marketplace_id"]]}
    if not params.get("product_type"):
        title = _name(params.get("title"), r"[^\x00-\x1f]{1,200}", "商品名")
        data = sp.call(DEFINITIONS, {**query, "itemName": title})
        return {"types": [{"name": row["name"], "label": row["displayName"]}
                          for row in data["productTypes"][:40]]}
    product = _name(params["product_type"], "[A-Z0-9_]{1,100}", "商品类型")
    data = sp.call(DEFINITIONS + "/" + product, {
        **query, "sellerId": market["seller_id"], "requirements": "LISTING",
        "requirementsEnforced": "ENFORCED", "parentageLevel": "NONE",
    })
    if data.get("productType") != product or market["marketplace_id"] not in data["marketplaceIds"]:
        raise ValueError("商品类型或站点不匹配")
    schema = _schema(data["schema"])
    required = set(schema.get("required", []))
    fields = []
    for key, prop in schema["properties"].items():
        props = prop.get("items", {}).get("properties", {})
        value = props.get("value", {})
        fields.append({"key": key, "label": prop.get("title") or key, "required": key in required,
                       "options": value.get("enum", [])[:80], "kind": value.get("type", ""),
                       "parts": list(props), "example": prop.get("examples", [])[:1]})
    return {"product_type": product, "version": data["productTypeVersion"]["version"],
            "fields": fields, "required": sorted(required),
            "conditional": bool(schema.get("allOf") or schema.get("anyOf"))}


def _path(market: dict, sku: str) -> str:
    seller = _name(market["seller_id"], "[A-Za-z0-9]{1,50}", "卖家 ID")
    sku = _name(sku, r"[^\x00-\x1f\x7f]{1,40}", "SKU")
    return f"{ITEMS}/{seller}/{quote(sku, safe='')}"


def current(market: dict, sku: str) -> dict:
    try:
        item = sp.call(_path(market, sku), {"marketplaceIds": [market["marketplace_id"]],
                                           "includedData": ["summaries", "attributes", "issues"]})
    except sp.SpApiError as exc:
        if exc.status == 404 and exc.code.upper().replace("_", "") == "NOTFOUND":
            return {"exists": False, "sku": sku}
        raise
    if item.get("sku") != sku:
        raise ValueError("返回的 SKU 不匹配")
    summaries = [row for row in item.get("summaries", []) if row["marketplaceId"] == market["marketplace_id"]]
    if not summaries:
        raise ValueError("没有找到本站点的商品摘要")
    return {"exists": True, "sku": sku, "summary": summaries[0], "issues": item.get("issues", []),
            "attributes": item.get("attributes", {})}


def _check_markets(value: Any, mid: str) -> None:
    if isinstance(value, dict):
        if value.get("marketplace_id", mid) != mid:
            raise ValueError("商品属性含其他站点")
        for v in value.values():
            _check_markets(v, mid)
    elif isinstance(value, list):
        for v in value:
            _check_markets(v, mid)


def _request(market: dict, params: dict, old: dict) -> tuple[str, dict]:
    product = _name(params.get("product_type"), "[A-Z0-9_]{1,100}", "商品类型")
    attrs = params.get("attributes")
    if not isinstance(attrs, dict) or not attrs or len(attrs) > 500:
        raise ValueError("缺少有效的商品属性")
    for key, values in attrs.items():
        _name(key, "[a-z0-9_]{1,150}", "属性名")
        if not isinstance(values, list) or not values or not all(isinstance(v, dict) and v for v in values):
            raise ValueError(f"{key} 需要非空属性数组")
        _check_markets(values, market["marketplace_id"])
    if params["intent"] == "create":
        if old["exists"]:
            raise ValueError("SKU 已存在。请改为编辑并重新预览")
        return "PUT", {"productType": product, "requirements": "LISTING", "attributes": attrs}
    if params["intent"] != "edit" or not old["exists"] or old["summary"]["productType"] != product:
        raise ValueError("编辑需要已存在且商品类型一致的 SKU")
    if not set(attrs) <= EDITABLE:
        raise ValueError("编辑仅允许文案、报价、库存和商品图片")
    return "PATCH", {"productType": product, "patches": [
        {"op": "replace", "path": "/attributes/" + key, "value": attrs[key]} for key in sorted(attrs)]}


def listing(market: dict, params: dict, *, submit: bool = False) -> dict:
    sku, mid = params["sku"], market["marketplace_id"]
    old = current(market, sku)
    method, body = _request(market, params, old)
    before = {k: old.get("attributes", {}).get(k) for k in params["attributes"]}
    digest = _fingerprint([market, sku, method, body, before, old.get("summary")])
    query: dict[str, Any] = {"marketplaceIds": [mid]}
    if submit:
        if params.get("preview") != digest:
            raise ValueError("商品、店铺或待提交内容已变更，请重新预校验")
    else:
        query["mode"] = "VALIDATION_PREVIEW"
    res = sp.call(_path(market, sku), query, method=method, body=body)
    if res.get("sku") != sku or not res.get("submissionId") or res.get("status") not in {"VALID", "INVALID", "ACCEPTED"}:
        raise ValueError("亚马逊回执不完整，请先查询商品状态")
    issues = res.get("issues", [])
    valid = res["status"] == "VALID" and not any(i.get("severity") == "ERROR" for i in issues)
    return {"method": method, "before": before, "sku": sku, "status": res["status"],
            "issues": issues, "submission_id": res["submissionId"],
            "preview": digest if valid and not submit else ""}


def probe(market: dict) -> str:
    """连接中心深查。对已有标题进行原值预校验，永远不走正式提交。"""
    seller = _name(market["seller_id"], "[A-Za-z0-9]{1,50}", "卖家 ID")
    mid = market["marketplace_id"]
    products = sp.call(f"{ITEMS}/{seller}", {"marketplaceIds": [mid], "pageSize": 5,
                                            "includedData": ["summaries", "attributes"]})
    for item in products.get("items", []):
        summary = next((s for s in item.get("summaries", []) if s["marketplaceId"] == mid), None)
        title = item.get("attributes", {}).get("item_name")
        if not title or not summary:
            continue
        result = listing(market, {"intent": "edit", "product_type": summary["productType"],
                                  "sku": item["sku"], "attributes": {"item_name": title}})
        if not result["preview"]:
            issue = next((i.get("message") for i in result.get("issues", []) if i.get("severity") == "ERROR"), "")
            raise ValueError("原值预校验未通过。" + str(issue)[:250])
        return "已读取现有商品并对原始标题通过预校验，未修改店铺"
    raise ValueError("未找到可读取标题的样本。请在刊登页选定一个已有 SKU 预校验")
