"""会员查询的本机开关、独立配置目录、限额和字段变更核对。默认零个授权。"""
from __future__ import annotations

import importlib.util
import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import browser, mapping


def root() -> Path:
    from ... import config
    return Path(config.IVYEA_DIR) / "member"


def _folder(provider):
    if provider not in mapping.SOURCES:
        raise browser.Halt("未支持的会员网站")
    return root() / provider


def _read(provider):
    try:
        obj = json.loads((_folder(provider) / "settings.json").read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(provider, data):
    folder = _folder(provider)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = folder / "settings.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(folder / "settings.json")


def scopes():
    """只公布已登记的来源、查询类型和站点，不带本机目录或网站地址。"""
    if importlib.util.find_spec("playwright") is None:
        return []
    out = []
    for provider in mapping.SOURCES:
        cfg = _read(provider)
        if cfg.get("enabled") is not True:
            continue
        for key, entry in (cfg.get("recipes") or {}).items():
            if not entry or not isinstance(entry, dict):
                continue
            parts = key.split(":", 2)
            if len(parts) < 2 or parts[0] not in ("asin", "keyword") or parts[1] not in mapping.DOMAINS:
                continue
            if provider == "lingxing":
                if (len(parts) != 3 or parts[0] != "asin" or not mapping.valid_shop(parts[2])
                        or entry.get("shop") != parts[2]):
                    continue
            elif len(parts) != 2:
                continue
            scope = f"{provider}:{parts[0]}:{parts[1]}"
            if scope not in out:
                out.append(scope)
    return out


def enabled_types(grants=None):
    return sorted({"member." + scope.split(":")[0] for scope in (scopes() if grants is None else grants)})


def _reserve(provider, task_id, limit, now):
    with closing(sqlite3.connect(str(_folder(provider) / "usage.db"))) as c, c:
        c.execute("CREATE TABLE IF NOT EXISTS lookups(id TEXT PRIMARY KEY,ts REAL)")
        c.execute("BEGIN IMMEDIATE")
        today = int(now // 86400) * 86400
        n = c.execute("SELECT COUNT(*) FROM lookups WHERE ts>=?", (today,)).fetchone()[0]
        last = c.execute("SELECT MAX(ts) FROM lookups").fetchone()[0]
        if not 1 <= limit <= 40 or n >= limit or (last and now - last < 15):
            raise browser.Halt("会员查询达到本机限制，已停止")
        try:
            c.execute("INSERT INTO lookups VALUES(?,?)", (task_id, now))
        except sqlite3.IntegrityError:
            raise browser.Halt("同一会员任务不能重复执行") from None


def _propose(provider, kind, fields, brain):
    if brain is None:
        from .. import planner
        try:
            brain = planner.default_brain()
        except Exception:
            return {}
    return mapping.propose(provider, kind, fields, brain)


def _validate(task):
    provider = task["type"].removeprefix("member.")
    p = task["params"]
    keys = {"kind", "site", "query", "expires"}
    if provider == "lingxing":
        if not mapping.valid_shop(p.get("shop")) or p.get("kind") != "asin":
            raise browser.Halt("领星只接受指定店铺的单个 ASIN")
        keys.add("shop")
    if (provider not in mapping.SOURCES or not task["type"].startswith("member.")
            or set(p) != keys or p["kind"] not in ("asin", "keyword")
            or p["site"] not in mapping.DOMAINS or not isinstance(p["query"], str)
            or not 0 < int(p["expires"]) - time.time() <= 130):
        raise browser.Halt("未登记、过期或无效的会员任务")
    q = p["query"]
    if ((p["kind"] == "asin" and not re.fullmatch("[A-Z0-9]{10}", q))
            or not 1 <= len(q) <= 120 or not q.strip() or not q.isprintable() or re.search(r"@|https?://|[,，;]", q, re.I)):
        raise browser.Halt("每次仅接受一个 ASIN 或关键词")
    return provider, p["kind"], q, p["site"]


def run(task, hooks, brain=None):
    provider = cfg = None
    try:
        provider, kind, query, site = _validate(task)
        cfg = _read(provider)
        shop = task["params"].get("shop", "")
        recipe = cfg.get("recipes", {}).get(mapping.recipe_key(kind, site, shop), {})
        if provider == "lingxing" and recipe.get("shop") != shop:
            return {"ok": False, "error": "请核对本机登记的领星店铺全名与站点。未打开浏览器"}
        if cfg.get("enabled") is not True or not recipe:
            raise browser.Halt("本机未授权该会员通道、站点或查询类型")
        if (recipe["page"] != mapping.page_path(provider, recipe["page"]) or cfg["channel"] not in ("msedge", "chrome")):
            raise browser.Halt("查询页面需要重新登记")

        def check():
            if hooks.interrupted() or int(task["params"]["expires"]) <= time.time() or _read(provider) != cfg:
                raise browser.Halt("本机已停止、授权变更或会员任务过期")
            hooks.check()

        check()
        _reserve(provider, task["id"], cfg.get("limit", 0), time.time())
        hooks.report({"kind": "observation", "action": "read", "note": "在会员专用浏览器核对站点与查询条件"})
        try:
            with browser.profile(_folder(provider) / "browser", cfg["channel"]) as page:
                values, source = browser.lookup(page, provider, kind, query, site, recipe, check)
        except browser.Changed as exc:
            if provider != "lingxing" and cfg.get("suggest") and exc.columns and _read(provider) == cfg:
                changes = _propose(provider, kind, exc.columns, brain)
                if changes and _read(provider) == cfg:
                    cfg["pending"] = {"kind": kind, "site": site, "columns": exc.columns, "mapping": changes}
                    cfg["enabled"] = False
                    _save(provider, cfg)
            raise
        check()
        return {"ok": True, "result": {"provider": provider, "query": query, "kind": kind, "site": site,
                **({"shop": shop} if shop else {}),
                "values": values, "channel": source, "revision": recipe["revision"], "summary": "已核对会员查询结果"}}
    except Exception as exc:
        message = str(exc) if isinstance(exc, browser.Halt) else "会员浏览器未能完成核对，已停止。请检查本机授权或页面"
        if provider in mapping.SOURCES and cfg and _read(provider) == cfg:
            if cfg.get("enabled") is True:
                cfg["enabled"] = False
                try:
                    _save(provider, cfg)
                except OSError:
                    pass
            if cfg.get("pending"):
                message += "。有待确认的字段映射，请在电脑上查看"
        return {"ok": False, "error": message}


def configure(args):
    provider = args.app
    folder = _folder(provider)
    cfg = _read(provider)
    if args.disable:
        _save(provider, {"enabled": False})
        print("本机授权已关闭。浏览器登录状态可在专用浏览器中手动退出。")
        return 0
    if args.approve:
        pending = cfg.get("pending")
        if not pending:
            raise ValueError("没有待确认的映射")
        print(json.dumps(pending, ensure_ascii=False, indent=2))
        changes = mapping.validate_mapping(provider, pending["kind"], pending["columns"], pending["mapping"])
        if not changes or input("逐项核对列名和单位。输入 APPROVE 确认并恢复原有授权，其他输入取消。").strip() != "APPROVE":
            return 1
        recipe = cfg["recipes"][pending["kind"] + ":" + pending["site"]]
        recipe.update(mapping=changes, revision=recipe["revision"] + 1)
        cfg.pop("pending", None)
        cfg["enabled"] = True
        _save(provider, cfg)
        print("已批准本机字段映射。工作台如已暂停，请另行恢复。")
        return 0
    if args.site not in mapping.DOMAINS or not 1 <= args.limit <= 40:
        raise ValueError("请检查站点和每天查询次数（1 至 40）")
    if provider == "lingxing" and (args.lookup != "asin" or args.suggest_mapping):
        raise ValueError("领星只支持指定店铺的 ASIN 可见表格，不启用模型建议")
    print("仅供获准的只读查询。网站条款可能限制自动访问，有停用账号风险。"
          "请在专用浏览器上自己登录，不要把凭据发给工作台。")
    if input(f"确认已获 {provider} 的访问许可，允许每天最多 {args.limit} 次查询，请输入 ALLOW。").strip() != "ALLOW":
        return 1
    channel = args.browser
    shop = ""
    try:
        with browser.profile(folder / "browser", channel) as page:
            page.goto("https://" + mapping.SOURCES[provider]["hosts"][0], wait_until="domcontentloaded")
            target = "ASIN 查询页" if args.lookup == "asin" else "关键词查询页"
            if provider == "lingxing":
                target = "领星 Listing 列表"
                print("请显示店铺、ASIN、MSKU 以及 FBA可售、近30天销量或售价中的至少一项。")
            input(f"请在刚打开的浏览器登录，进入 {args.site} 站的{target}，只留这个标签页。准备好后按回车。")
            page = page.context.pages[0]
            browser.guard(page, provider, args.site)
            browser.search_controls(page, args.lookup)
            if provider == "lingxing":
                shop = input("请输入列表里这家店铺的完整名称（每次只登记一家）。").strip()
                if not mapping.valid_shop(shop):
                    raise browser.Halt("店铺名限 1 至 64 个字，请勿输入登录账号、邮箱或密码")
            url = mapping.page_path(provider, page.url)
            print("仅在此电脑保存工具地址（不含查询串）", url)
            if input("确认当前工具、站点和账号无误，输入 SAVE 保存。").strip() != "SAVE":
                return 1
    except browser.Halt:
        raise
    except Exception:
        raise ValueError("无法登记查询页。请检查本机浏览器和 member 扩展") from None
    recipes = cfg.get("recipes", {}) if cfg.get("channel") == channel else {}
    key = mapping.recipe_key(args.lookup, args.site, shop)
    recipes[key] = {"page": url, "revision": recipes.get(key, {}).get("revision", 0)+1,
                    **({"shop": shop} if shop else {})}
    _save(provider, {"enabled": True, "channel": channel, "limit": args.limit, "recipes": recipes,
                     "suggest": args.suggest_mapping})
    print("本机已登记。请启动或重新连接电脑节点，到工作台的「系统配置 → 本机数据仓 → 接入来源」开启该来源。")
    return 0
