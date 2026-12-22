"""Sponsored Products v3。修改前读回原值，批量回执逐项核对，起步活动始终暂停。"""
from __future__ import annotations

import math
import re
from typing import Any

from . import amazon_ads

# 路径、数组、响应 ID、媒体类型各自来自官方模型，三种命名并非一一对应。
_RESOURCES = {
    "campaigns": ("campaigns", "campaignId", "spCampaign"),
    "adGroups": ("adGroups", "adGroupId", "spAdGroup"),
    "productAds": ("productAds", "adId", "spProductAd"),
    "keywords": ("keywords", "keywordId", "spKeyword"),
    "negativeKeywords": ("negativeKeywords", "negativeKeywordId", "spNegativeKeyword"),
    "campaignNegativeKeywords": ("campaignNegativeKeywords", "campaignNegativeKeywordId", "spCampaignNegativeKeyword"),
    "targets": ("targetingClauses", "targetId", "spTargetingClause"),
}
_MODIFY = {
    "campaign_budget": ("campaigns", "daily_budget"),
    "adgroup_bid": ("adGroups", "defaultBid"),
    "keyword_bid": ("keywords", "bid"),
    "target_bid": ("targets", "bid"),
}


def _identity(value: Any) -> str:
    if not re.fullmatch("[0-9]{1,30}", str(value)):
        raise ValueError("广告对象 ID 不合法")
    return str(value)


def _text(value: Any, size: int = 128) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > size or any(ord(c) < 32 for c in value):
        raise ValueError("广告名称、SKU 或关键词不合法")
    return value.strip()


def _amount(value: Any) -> float:
    amount = float(value)
    if isinstance(value, bool) or not math.isfinite(amount) or amount <= 0 or round(amount, 2) != amount:
        raise ValueError("出价和预算必须是最多两位小数的正数")
    return amount


def _budget(value: Any) -> dict:
    return {"budgetType": "DAILY", "budget": _amount(value)}


def _call(profile: str, resource: str, body: dict, method: str = "POST", *, read: bool = False) -> dict:
    media = f"application/vnd.{_RESOURCES[resource][2]}.v3+json"
    path = "/sp/" + resource + ("/list" if read else "")
    return amazon_ads._call(method, path, profile, body=body, media=media)


def _send(profile: str, resource: str, rows: list[dict], log: list[dict], method: str = "POST") -> list[str]:
    key, id_field, _ = _RESOURCES[resource]
    data = _call(profile, resource, {key: rows}, method)
    result = data.get(key) or {}
    ok: dict[int, str] = {}
    for item in result.get("success", []):
        idx = item["index"]
        if type(idx) is not int or idx in ok or idx < 0 or idx >= len(rows):
            raise ValueError("广告回执行号无效，请核对平台")
        entity = _identity(item[id_field])
        if method == "PUT" and entity != rows[idx].get(id_field, rows[idx].get("keywordId")):
            raise ValueError("广告回执对象与请求不一致")
        ok[idx] = entity
        log.append({"resource": resource, "index": idx, "id": entity})
    if result.get("error") or len(ok) != len(rows):
        raise ValueError(f"{resource} 仅确认 {len(ok)}/{len(rows)} 项，请核对平台。"
                         + str(result.get("error") or "")[:350])
    return [ok[i] for i in range(len(rows))]


def _lookup(profile: str, resource: str, entity: str) -> dict:
    key, field, _ = _RESOURCES[resource]
    result = _call(profile, resource, {field + "Filter": {"include": [entity]}}, read=True)
    rows = result.get(key) or []
    if len(rows) != 1 or rows[0].get(field, rows[0].get("keywordId")) != entity:
        raise ValueError("无法唯一定位广告对象")
    if rows[0].get("state") not in ("ENABLED", "PAUSED"):
        raise ValueError("对象状态不支持修改")
    return rows[0]


def snapshot(profile: str, p: dict) -> dict:
    res, field = _MODIFY[p["op_type"]]
    row = _lookup(profile, res, _identity(p["target_id"]))
    amount = row["budget"]["budget"] if field == "daily_budget" else row.get(field)
    if field == "daily_budget" and row["budget"]["budgetType"] != "DAILY":
        raise ValueError("只支持日预算")
    return {"state": row["state"].lower(), field: amount}


def _change(profile: str, p: dict, log: list) -> None:
    op = p["op_type"]
    if op in ("add_keyword", "negate_keyword"):
        negative = op == "negate_keyword"
        row = {"campaignId": _identity(p["campaign_id"]), "keywordText": _text(p["keyword_text"], 80),
               "state": "ENABLED"}
        if p.get("ad_group_id") or not negative:
            row["adGroupId"] = _identity(p["ad_group_id"])
        if negative:
            res = "negativeKeywords" if "adGroupId" in row else "campaignNegativeKeywords"
            row["matchType"] = {"negativeExact": "NEGATIVE_EXACT", "negativePhrase": "NEGATIVE_PHRASE"}[p["match_type"]]
        else:
            res = "keywords"
            if p["match_type"] not in {"EXACT", "PHRASE", "BROAD"}:
                raise ValueError("无效的关键词匹配方式")
            row["matchType"] = p["match_type"]
            if p.get("bid") is not None:
                row["bid"] = _amount(p["bid"])
        if p.get("undo_id"):
            entity = _identity(p["undo_id"])
            actual = _lookup(profile, res, entity)
            if any(actual.get(k) != v for k, v in row.items()):
                raise ValueError("新增词已变化，取消回滚")
            _send(profile, res, [{"keywordId": entity, "state": "PAUSED"}], log, "PUT")
        else:
            _send(profile, res, [row], log)
        return
    res, field = _MODIFY[op]
    change, before = p["change"], snapshot(profile, p)
    if not change or set(change) - {field, "state"}:
        raise ValueError("未登记的变更字段")
    if field == "daily_budget" and change.get("state") == "enabled":
        # 状态写入前的最后一次平台回读也要覆盖预算，包括撤回暂停的情况。
        amount = p["before"].get(field)
        if type(amount) not in (int, float) or not math.isfinite(amount) or amount <= 0 or amount != before[field]:
            raise ValueError("启用前日预算缺失或变化，请重新复核")
    item: dict[str, Any] = {_RESOURCES[res][1]: _identity(p["target_id"])}
    for key, value in change.items():
        if before[key] is None or p["before"].get(key) != before[key]:
            raise ValueError("原值已变化，请重新复核")
        if key == "state":
            item[key] = {"enabled": "ENABLED", "paused": "PAUSED"}[value]
        elif key == "daily_budget":
            item["budget"] = _budget(value)
        else:
            amount = _amount(value)
            if not p.get("rollback") and abs(amount - before[key]) > before[key] * .15 + 1e-9:
                raise ValueError("单次竞价变化超过 15%")
            item[key] = amount
    _send(profile, res, [item], log, "PUT")


def _start(profile: str, p: dict, log: list) -> None:
    # 一张工单只建一个暂停活动。所有子项先校验，再开始第一笔写入。
    name, sku = _text(p["name"]), _text(p["sku"], 40)
    bid, budget = _amount(p["bid"]), _budget(p["budget"])
    match = p["match"]
    terms = p.get("keywords", [])
    if (match not in {"AUTO", "EXACT", "PHRASE"} or not isinstance(terms, list)
            or (match == "AUTO" and terms) or (match != "AUTO" and not 1 <= len(terms) <= 100)):
        raise ValueError("自动投放不带词，手动投放需要 1–100 个词")
    words = [_text(term, 80) for term in terms]
    if len({s.casefold() for s in words}) != len(words):
        raise ValueError("起步关键词有重复")
    campaign = {"name": name, "budget": budget, "state": "PAUSED",
                "targetingType": "AUTO" if match == "AUTO" else "MANUAL",
                "dynamicBidding": {"strategy": "LEGACY_FOR_SALES"}}
    cid, = _send(profile, "campaigns", [campaign], log)
    group = {"campaignId": cid, "name": name, "defaultBid": bid, "state": "ENABLED"}
    gid, = _send(profile, "adGroups", [group], log)
    common = {"campaignId": cid, "adGroupId": gid, "state": "ENABLED"}
    _send(profile, "productAds", [{**common, "sku": sku}], log)
    if words:
        _send(profile, "keywords", [{**common, "keywordText": text, "matchType": match, "bid": bid}
                                    for text in words], log)


def operate(op: str, profile: str, params: dict) -> dict:
    _identity(profile)
    if op == "ads.snapshot":
        return snapshot(profile, params)
    fn = {"ads.start": _start, "ads.change": _change}[op]
    log: list[dict] = []
    try:
        fn(profile, params, log)
    except (ValueError, KeyError, TypeError, AttributeError, amazon_ads.AdsApiError, amazon_ads.amazon_auth.AmazonAuthError) as exc:
        return {"complete": False, "receipts": log, "error": str(exc)[:500],
                "status": getattr(exc, "status", 0)}
    return {"complete": True, "receipts": log}
