"""所有 HTTP 都在进程内替代，参数、媒体类型和 207 回执取自 scripts/amazon_contracts.py。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from ivyea_agent import amazon_auth as auth, amazon_listings as ls, amazon_operations as ops
from ivyea_agent import amazon_spapi as sp, amazon_sponsored as ads

SPEC = json.loads(Path(__file__).with_name("amazon_contracts.json").read_text(encoding="utf8"))
MARKET = {"sid": "44", "marketplace_id": "ATVPDKIKX0DER", "seller_id": "ASELLER"}
SKU = "x/a #2"
ATTRS = {"item_name": [{"value": "Light"}]}
INPUT = {"intent": "create", "sku": SKU, "product_type": "LAMP", "attributes": ATTRS}


def check(data, schema):
    if isinstance(schema, str):
        assert type(data) in {"string": (str,), "object": (dict,), "boolean": (bool,),
                              "number": (float, int), "integer": (int,)}[schema]
    elif isinstance(schema, list):
        assert isinstance(data, list)
        for row in data:
            check(row, schema[0])
    elif "enum" in schema:
        assert data in schema["enum"]
    else:
        assert {s[:-1] for s in schema if s.endswith("!")} <= set(data) <= {s.rstrip("!") for s in schema}
        for key, val in data.items():
            check(val, schema.get(key, schema.get(key + "!")))


@pytest.fixture()
def market(ivyea_home, monkeypatch):
    monkeypatch.setattr(auth, "creds", lambda **kw: ("client", "secret", "refresh"))
    monkeypatch.setattr(auth, "marketplaces", lambda: [dict(MARKET, ads_profile_id="888", region="na")])
    monkeypatch.setattr(auth, "region", lambda: "na")
    monkeypatch.setattr(auth, "access_token", lambda **kw: "lwa")
    monkeypatch.setattr(sp, "_throttle", lambda: None)
    return MARKET


@pytest.fixture()
def listing_http(market, monkeypatch):
    state = {"existing": False, "writes": [], "old": "source"}

    def request(client, method, url, headers, params, json):
        assert headers["x-amz-access-token"] == "lwa" and "Authorization" not in headers
        contract = SPEC[method.lower() + "ListingsItem"]
        assert urlsplit(url).path == contract["path"].format(sellerId="ASELLER", sku="x%2Fa%20%232")
        check({k: v.split(",") if k in ("marketplaceIds", "includedData") else v for k, v in params.items()},
              contract["query"])
        if method == "GET":
            if not state["existing"]:
                return httpx.Response(404, json={"errors": [{"code": "NOT_FOUND", "message": "missing"}]})
            return httpx.Response(200, json={"sku": SKU, "attributes": {"item_name": [{"value": state["old"]}]},
                                  "summaries": [{"marketplaceId": market["marketplace_id"], "productType": "LAMP"}]})
        check(json, contract["body"])
        state["writes"].append((params, json))
        status = "VALID" if "mode" in params else "ACCEPTED"
        assert status in contract["statuses"]
        return httpx.Response(200, json={"sku": SKU, "status": status, "submissionId": "1", "issues": []})
    monkeypatch.setattr(httpx.Client, "request", request)
    return state


@pytest.mark.parametrize("intent", ["create", "edit"])
def test_frozen_listing_request(intent, listing_http):
    listing_http["existing"] = intent == "edit"
    params = dict(INPUT, intent=intent)
    preview = ls.listing(MARKET, params)
    assert preview["method"] == ("PUT" if intent == "create" else "PATCH")
    params["preview"] = preview["preview"]
    assert ls.listing(MARKET, params, submit=True)["status"] == "ACCEPTED"
    (q1, b1), (q2, b2) = listing_http["writes"]
    assert b1 == b2 and q1["mode"] == "VALIDATION_PREVIEW" and "mode" not in q2
    listing_http["existing"] = True
    listing_http["old"] = "changed"
    with pytest.raises(ValueError):
        ls.listing(MARKET, params, submit=True)
    assert len(listing_http["writes"]) == 2


@pytest.mark.parametrize("attrs", [{"item_name": []}, {"item_name": [{"marketplace_id": "OTHER"}]},
                                   {"item_name/xx": [{"value": 1}]}, {"brand": [{"value": 1}]}])
def test_patch_limits(attrs, listing_http):
    listing_http["existing"] = True
    with pytest.raises(ValueError):
        ls.listing(MARKET, dict(INPUT, intent="edit", attributes=attrs))
    assert not listing_http["writes"]


def test_no_write_retry(monkeypatch, market):
    calls = []

    def request(*a, **kw):
        calls.append(1)
        raise httpx.ReadTimeout("ambiguous")
    monkeypatch.setattr(httpx.Client, "request", request)
    with pytest.raises(sp.SpApiError):
        sp.call("/listings", method="PUT", body={})
    assert calls == [1]


def test_definition_schema(monkeypatch):
    schema = {"properties": {"brand": {"items": {"properties": {"value": {"type": "string"}}}}},
              "required": ["brand"], "allOf": [{}]}
    raw = json.dumps(schema).encode()
    ref = {"link": {"verb": "GET", "resource": "https://example.s3.us-east-1.amazonaws.com/file"},
           "checksum": base64.b64encode(hashlib.md5(raw, usedforsecurity=False).digest()).decode()}

    def call(path, query):
        if path.endswith("/LAMP"):
            check(query, SPEC["getDefinitionsProductType"]["query"])
            return {"schema": ref, "productType": "LAMP", "marketplaceIds": [MARKET["marketplace_id"]],
                    "productTypeVersion": {"version": "v"}}
        check(query, SPEC["searchDefinitionsProductTypes"]["query"])
        return {"productTypes": [{"name": "LAMP", "displayName": "Lamp"}]}
    from contextlib import nullcontext
    monkeypatch.setattr(sp, "call", call)
    monkeypatch.setattr(httpx, "stream", lambda *a, **kw: nullcontext(httpx.Response(200, content=raw)))
    assert ls.definition(MARKET, {"title": "Lamp"})["types"][0]["name"] == "LAMP"
    assert ls.definition(MARKET, INPUT)["required"] == ["brand"]
    ref["checksum"] = "wrong"
    with pytest.raises(ValueError, match="校验和"):
        ls.definition(MARKET, INPUT)
    ref["link"]["resource"] = "https://bucket.s3.amazonaws.com.example.org/file"
    with pytest.raises(ValueError, match="可信"):
        ls.definition(MARKET, INPUT)


def test_dispatch_requires_one_fresh_bound_confirmation(listing_http):
    packet = {"op": "listing.preview", "target": MARKET, "params": dict(INPUT)}
    assert ops.dispatch(packet, "")[0] == 403
    token = "bridge-token"
    digest = ops.dispatch(packet, token)[1]["data"]["preview"]
    packet["params"]["preview"] = digest
    packet.update(op="listing.submit", actor="admin", ticket="test:one", issued_at=int(time.time()))
    assert not ops.dispatch(packet, token)[1]["ok"]
    raw = json.dumps(packet, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    packet["signature"] = hmac.new(token.encode(), b"amazon.operations.v1\n" + raw, hashlib.sha256).hexdigest()
    assert not ops.dispatch(dict(packet, actor="agent"), token)[1]["ok"]
    assert not ops.dispatch(dict(packet, target=dict(MARKET, seller_id="OTHER")), token)[1]["ok"]
    assert ops.dispatch(packet, token)[1]["ok"]
    assert not ops.dispatch(packet, token)[1]["ok"]
    assert len(listing_http["writes"]) == 2
    assert ops.dispatch({"op": "listing.delete"}, token)[0] == 400


@pytest.fixture()
def ads_http(market, monkeypatch):
    state = {"writes": [], "partial": False}

    def request(client, method, url, headers, json):
        path = urlsplit(url).path
        c = SPEC[method + " " + path]
        assert headers["Authorization"] == "Bearer lwa"
        assert headers["Amazon-Advertising-API-Scope"] == "888"
        assert headers["Amazon-Advertising-API-ClientId"] == "client"
        assert headers["Accept"] == headers["Content-Type"] == c["media"]
        check(json, c["body"])
        if path.endswith("/list"):
            obj = SPEC["PUT " + path[:-5]]
            row = {"state": "ENABLED", "targetingClauses": None, "bid": 1, "defaultBid": 1,
                   "budget": {"budgetType": "DAILY", "budget": 1}, obj["id"]: "123"}
            row.update(state.get("current", {}))
            return httpx.Response(c["code"], json={obj["array"]: [row]})
        state["writes"].append((method, path, json))
        size = len(json[c["array"]])
        partial = state["partial"] and size > 1
        successes = [{"index": i, c["id"]: "123"} for i in range(size - int(partial))]
        return httpx.Response(c["code"], json={c["array"]: {"success": successes,
                              "error": [{"index": 1, "errors": []}] if partial else []}})
    monkeypatch.setattr(httpx.Client, "request", request)
    return state


@pytest.mark.parametrize("match", ["EXACT", "PHRASE", "AUTO"])
def test_new_campaign_stays_paused(ads_http, match):
    args = {"name": "Trial", "match": match, "sku": "A", "bid": .5, "budget": 10,
            "keywords": ["lamp", "light"] if match != "AUTO" else []}
    outcome = ads.operate("ads.start", "888", args)
    assert outcome["complete"]
    assert ads_http["writes"][0][2]["campaigns"][0]["state"] == "PAUSED"
    assert len(outcome["receipts"]) == 3 + len(args["keywords"])


def test_partial_207_keeps_prior_ids(ads_http):
    ads_http["partial"] = True
    args = {"name": "Trial", "match": "EXACT", "sku": "A", "bid": .3, "budget": 10, "keywords": ["x", "y"]}
    outcome = ads.operate("ads.start", "888", args)
    assert not outcome["complete"] and len(outcome["receipts"]) == 4
    assert len(ads_http["writes"]) == 4


@pytest.mark.parametrize("op,field", [("target_bid", "bid"), ("keyword_bid", "bid"),
                                      ("campaign_budget", "daily_budget"), ("adgroup_bid", "defaultBid")])
def test_snapshot_prevents_stale_bid(ads_http, op, field):
    params = {"op_type": op, "target_id": "123", "before": {field: 1}, "change": {field: .89}}
    assert ads.operate("ads.change", "888", params)["complete"]
    params.update(before={field: 3})
    assert not ads.operate("ads.change", "888", params)["complete"]
    assert len(ads_http["writes"]) == 1


@pytest.mark.parametrize("rollback", [False, True])
def test_last_platform_read_for_activation_must_match_daily_budget(ads_http, rollback):
    ads_http["current"] = {"state": "PAUSED", "budget": {"budgetType": "DAILY", "budget": 12}}
    params = {"op_type": "campaign_budget", "target_id": "123", "change": {"state": "enabled"},
              "before": {"state": "paused"}, "rollback": rollback}
    for amount in (None, -1, 10, 30):
        params["before"]["daily_budget"] = amount
        result = ads.operate("ads.change", "888", params)
        assert not result["complete"] and "日预算" in result["error"]
    assert not ads_http["writes"]
    params["before"]["daily_budget"] = 12
    assert ads.operate("ads.change", "888", params)["complete"]
    assert len(ads_http["writes"]) == 1
    assert ads_http["writes"][0][2]["campaigns"] == [{"campaignId": "123", "state": "ENABLED"}]


@pytest.mark.parametrize("op,group", [("add_keyword", "6"), ("negate_keyword", "6"), ("negate_keyword", "")])
def test_keyword_scopes(ads_http, op, group):
    params = {"op_type": op, "campaign_id": "5", "ad_group_id": group, "keyword_text": "desk lamp",
              "match_type": "EXACT" if op == "add_keyword" else "negativePhrase"}
    assert ads.operate("ads.change", "888", params)["complete"]
    assert len(ads_http["writes"]) == 1


def test_first_connection_probe_only_sends_unchanged_preview(monkeypatch):
    item = {"sku": "A", "summaries": [{"marketplaceId": MARKET["marketplace_id"], "productType": "LAMP"}],
            "attributes": ATTRS}
    writes = []

    def call(path, query, *, method="GET", body=None):
        if path.endswith("ASELLER"):
            check(query, SPEC["searchListingsItems"]["query"])
            return {"items": [item]}
        if method == "GET":
            return item
        writes.append((method, query["mode"], body))
        return {"sku": "A", "submissionId": "1", "status": "VALID"}
    monkeypatch.setattr(sp, "call", call)
    assert "未修改" in ls.probe(MARKET)
    assert len(writes) == 1 and writes[0][:2] == ("PATCH", "VALIDATION_PREVIEW")
    assert writes[0][2]["patches"][0]["value"] == ATTRS["item_name"]


def test_ads_does_not_accept_another_sellers_profile(market, monkeypatch):
    target = dict(MARKET, ads_profile_id="888")
    monkeypatch.setattr(ops.amazon_ads, "profiles", lambda: [
        {"profileId": 888, "accountInfo": {"id": "OTHER", "type": "seller", "marketplaceStringId": MARKET["marketplace_id"]}}])
    with pytest.raises(ValueError, match="广告档案"):
        ops._market("ads.change", target)
