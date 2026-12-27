"""领星广告数据集注册 + 取数（agent 自有，直连领星 OpenAPI）。

路由/参数移植自 ivyea-ops `lingxing_data.py` 的 READ_DATASETS（广告+利润子集）。
M1 不做缓存层，直连取数；行抽取兼容 data 为 list 或 data.{list,records,rows,items}。
"""
from __future__ import annotations

import math
from typing import Any

from .lingxing_openapi import LingXingError, call
from .metrics import num

# 数据集 → {route, method, 必填校验交给上层}
DATASETS: dict[str, dict[str, Any]] = {
    "sp_search_term_report": {"route": "/pb/openapi/newad/queryWordReports", "method": "POST"},
    "sp_keyword_report":     {"route": "/pb/openapi/newad/spKeywordReports", "method": "POST"},
    "sp_campaign_report":    {"route": "/pb/openapi/newad/spCampaignReports", "method": "POST"},
    "sp_keywords":           {"route": "/pb/openapi/newad/spKeywords", "method": "POST"},
    "sp_campaigns":          {"route": "/pb/openapi/newad/spCampaigns", "method": "POST"},
    "sp_product_ads":        {"route": "/pb/openapi/newad/spProductAds", "method": "POST"},
    "asin_profit":           {"route": "/bd/profit/statistics/open/asin/list", "method": "POST"},
    # 以下路由取自 ivyea-ops `lingxing_data.py`（权威规格），本机已实签核实可调用
    "sp_ad_groups":          {"route": "/pb/openapi/newad/spAdGroups", "method": "POST"},
    "sp_targets":            {"route": "/pb/openapi/newad/spTargets", "method": "POST"},
    "sp_target_report":      {"route": "/pb/openapi/newad/spTargetReports", "method": "POST"},
    "fba_stock":             {"route": "/erp/sc/routing/fba/fbaStock/fbaList", "method": "POST"},
    # 促销活动四类 + ASIN 维度。本机 2026-08-23 实签调用全部 code=0（该账号无促销
    # 数据，返回空，但契约成立）。注意 promo_manage 路由里的 "manage" 是业务名词
    # （管理促销），不是写动作 —— ops 那边的读写判定曾因为子串匹配把它当成写路由拒掉。
    "promo_coupon":          {"route": "/basicOpen/promotionalActivities/coupon/list", "method": "POST"},
    "promo_seckill":         {"route": "/basicOpen/promotionalActivities/secKill/list", "method": "POST"},
    "promo_manage":          {"route": "/basicOpen/promotionalActivities/manage/list", "method": "POST"},
    "promo_vip_discount":    {"route": "/basicOpen/promotionalActivities/vipDiscount/list", "method": "POST"},
    "promo_listing":         {"route": "/basicOpen/promotion/listingList", "method": "POST"},
}

SELLER_ROUTE = "/erp/sc/data/seller/lists"


def _profit_sid(value: Any) -> int:
    if isinstance(value, str):
        value = value.strip()
        if value.isascii() and value.isdigit():
            try:
                value = int(value)
            except ValueError:
                raise LingXingError("ASIN 利润店铺编号无效") from None
    if type(value) is not int or value <= 0:
        raise LingXingError("ASIN 利润店铺编号必须是正整数")
    return value


def profit_params(params: dict[str, Any]) -> dict[str, Any]:
    """ASIN 利润只接受非空整数数组，不能丢掉错误项后按另一组店铺取数。"""
    if not isinstance(params, dict) or "sid" in params:
        raise LingXingError("ASIN 利润请用 sids 指定店铺")
    raw = params.get("sids")
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list):
        raw = [raw]
    if not raw:
        raise LingXingError("ASIN 利润必须指定店铺")
    return {**params, "sids": [_profit_sid(value) for value in raw]}


def _check_profit_scope(record: dict[str, Any], sids: list[int]) -> None:
    if (str(record.get("success", True)).lower() not in ("true", "1")
            or record.get("error") or record.get("errors")):
        raise LingXingError("领星 ASIN 利润查询失败")
    if "sid" in record and _profit_sid(record["sid"]) not in sids:
        raise LingXingError("领星 ASIN 利润返回了未请求的店铺")


def _profit_rows(payload: Any, sids: list[int]) -> list[dict[str, Any]]:
    # 通用适配层还会放行 code=1，利润接口实测这种响应是业务失败。
    if not isinstance(payload, dict) or str(payload.get("code")) not in ("0", "200"):
        raise LingXingError("领星 ASIN 利润查询失败")
    _check_profit_scope(payload, sids)
    rows = payload.get("data")
    if isinstance(rows, dict):
        _check_profit_scope(rows, sids)
        rows = next((rows[k] for k in ("list", "records", "rows", "items") if k in rows), None)
    if not isinstance(rows, list):
        raise LingXingError("领星 ASIN 利润响应缺少有效行列表")
    fields = ("totalSalesAmount", "totalAdsCost", "grossProfit", "grossRate")
    for row in rows:
        if not isinstance(row, dict):
            raise LingXingError("领星 ASIN 利润行格式错误")
        _check_profit_scope(row, sids)
        # 无 ASIN 的结算行也可能带金额。缺少可用指标时不能当作整行零值。
        if not any(math.isfinite(num(row.get(k), math.nan)) for k in fields):
            raise LingXingError("领星 ASIN 利润行缺少有效指标")
    return rows


def _extract_rows(payload: Any) -> list[dict[str, Any]]:
    data = payload.get("data") if isinstance(payload, dict) else payload
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        for k in ("list", "records", "rows", "items"):
            if isinstance(data.get(k), list):
                return [r for r in data[k] if isinstance(r, dict)]
    return []


def fetch_dataset(name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """调一个数据集（单页/单日），返回行数组。未知数据集抛错。"""
    spec = DATASETS.get(name)
    if not spec:
        raise LingXingError(f"未知数据集: {name}")
    if name == "asin_profit":
        params = profit_params(params)
        try:
            payload = call(spec["route"], params, method=spec["method"])
        except Exception:
            # 上游异常可能带请求地址及响应原文，不能放入巡检缺口或报告。
            raise LingXingError("领星 ASIN 利润查询失败") from None
        return _profit_rows(payload, params["sids"])
    payload = call(spec["route"], params, method=spec["method"])
    return _extract_rows(payload)


def list_sellers() -> list[dict[str, Any]]:
    """店铺列表（无副作用）。返回 [{sid,name,country,marketplace,...}]。"""
    payload = call(SELLER_ROUTE, {}, method="GET")
    data = payload.get("data")
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
