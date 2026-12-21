"""本机业务端口。没有透传 HTTP、任意路径、任意 method 或让聊天工具签发审批的入口。"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
import threading
import time
from contextlib import closing

from . import amazon_ads, amazon_auth, amazon_listings, amazon_spapi, config

READ = {"listing.definition", "listing.status", "listing.preview", "ads.snapshot"}
WRITE = {"listing.submit", "ads.start", "ads.change"}
_lock = threading.Lock()


def _market(op: str, target: dict) -> dict:
    ads = op.startswith("ads.")
    matches = [m for m in amazon_auth.marketplaces() if m["sid"] == target.get("sid")]
    if len(matches) != 1 or not amazon_auth.is_configured(ads=ads):
        raise ValueError("需先配置凭据，并为每家店填写唯一的店铺编号")
    row = matches[0]
    keys = ("sid", "marketplace_id", "ads_profile_id" if ads else "seller_id")
    if row["region"] != amazon_auth.region() or not all(row[k] and row[k] == target.get(k) for k in keys):
        raise ValueError("区域、店铺或账号与预览不一致，请检查亚马逊设置")
    if ads and op in WRITE:
        # 数字 ID 写错仍可能是授权范围内另一家店。向广告档案核对站点和卖家。
        profiles = [profile for profile in amazon_ads.profiles()
                    if str(profile.get("profileId")) == row["ads_profile_id"]]
        info = (profiles[0].get("accountInfo") or {}) if len(profiles) == 1 else {}
        if (info.get("marketplaceStringId") != row["marketplace_id"] or info.get("type") != "seller"
                or (row.get("seller_id") and str(info.get("id")) != row["seller_id"])):
            raise ValueError("广告档案与店铺、卖家或站点不匹配")
    return {key: row[key] for key in keys}


def _consume(body: dict, token: str) -> None:
    ticket = body.get("ticket")
    if not isinstance(ticket, str) or not re.fullmatch("[a-zA-Z0-9_.:-]{6,150}", ticket):
        raise ValueError("无有效工单")
    actor = body.get("actor")
    if not actor or not isinstance(actor, str) or abs(int(time.time()) - int(body.get("issued_at", 0))) > 180:
        raise ValueError("审批无效或已过期")
    unsigned = {k: v for k, v in body.items() if k != "signature"}
    raw = json.dumps(unsigned, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    expected = hmac.new(token.encode(), b"amazon.operations.v1\n" + raw.encode(), hashlib.sha256).hexdigest()
    if not token or not hmac.compare_digest(expected, str(body.get("signature", ""))):
        raise ValueError("审批签名无效，请从工作台确认")
    # 尝试写入之前即持久消耗。进程崩溃、HTTP 超时一律先对账。
    config.IVYEA_DIR.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(config.IVYEA_DIR / "amazon-operations.db"))) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS attempts(ticket TEXT PRIMARY KEY, op TEXT, actor TEXT, ts INTEGER)")
        try:
            db.execute("INSERT INTO attempts VALUES (?,?,?,?)", (ticket, body["op"], actor, int(time.time())))
        except sqlite3.IntegrityError:
            raise ValueError("此工单已使用，请查回执，不得重复提交") from None


def _execute(op: str, market: dict, params: dict) -> dict:
    if op == "listing.definition":
        return amazon_listings.definition(market, params)
    if op == "listing.status":
        return amazon_listings.current(market, params["sku"])
    if op in {"listing.preview", "listing.submit"}:
        return amazon_listings.listing(market, params, submit=op == "listing.submit")
    from . import amazon_sponsored
    return amazon_sponsored.operate(op, market["ads_profile_id"], params)


def dispatch(body: dict, token: str) -> tuple[int, dict]:
    op = body.get("op")
    if not isinstance(op, str) or op not in READ | WRITE:
        return 400, {"ok": False, "error": "未登记的亚马逊操作"}
    if not token:
        return 403, {"ok": False, "error": "该端口必须先配置本机服务令牌"}
    try:
        params = body["params"]
        if not isinstance(params, dict) or not isinstance(body["target"], dict):
            raise ValueError("缺少业务参数或店铺")
        if op in WRITE:
            with _lock:
                market = _market(op, body["target"])
                _consume(body, token)
                data = _execute(op, market, params)
        else:
            data = _execute(op, _market(op, body["target"]), params)
        return 200, {"ok": True, "data": data}
    except (amazon_spapi.SpApiError, amazon_ads.AdsApiError, amazon_auth.AmazonAuthError) as exc:
        status = getattr(exc, "status", 0)
        return 200, {"ok": False, "kind": "auth" if status in (401, 403) else "upstream",
                     "status": status, "error": str(exc)[:500], "check_first": op in WRITE}
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        return 200, {"ok": False, "kind": "invalid", "error": str(exc)[:500], "check_first": op in WRITE}
    except Exception:
        return 200, {"ok": False, "kind": "unknown", "error": "操作中断，请先核对平台记录",
                     "check_first": op in WRITE}
