"""闭网测试。Playwright 用路由替身提供整个站点，不需要真实账号、网络或凭据。"""
import json
import shutil
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from ivyea_agent.desk import member, runner
from ivyea_agent.desk.member import browser, mapping

SOURCE = "sellersprite"
ASIN = "B0ABC00123"
URL = "https://www.sellersprite.com/v3/product-research"


@pytest.fixture(autouse=True)
def empty(monkeypatch, tmp_path):
    monkeypatch.setattr(member, "root", lambda: tmp_path)


def enable(**kwargs):
    config = {**{"enabled": True, "channel": "chrome", "limit": 10,
                "recipes": {"asin:US": {"page": URL, "revision": 1}}}, **kwargs}
    member._save(SOURCE, config)
    return config


def task():
    return {"type": "member.sellersprite", "id": "t_dafe0021002",
            "params": {"query": ASIN, "kind": "asin", "site": "US", "expires": int(time.time()+90)}}


@contextmanager
def fake(*args):
    yield object()


def test_default_denies_every_source(monkeypatch):
    assert member.enabled_types() == []
    monkeypatch.setattr(browser, "profile", lambda *_: pytest.fail("禁止打开浏览器"))
    assert not member.run(task(), runner.Hooks())["ok"]
    assert not member.run(dict(task(), type="member.unknown"), runner.Hooks())["ok"]


@pytest.mark.parametrize("url", ["http://www.sellersprite.com/v3", "https://www.sellersprite.com.example.com/x",
                                 "https://user:password@www.sellersprite.com/x", "https://www.sellersprite.com/login",
                                 "https://127.0.0.1/private", "https://www.sellersprite.com/user/session"])
def test_forbidden_origin_or_page(url):
    with pytest.raises(ValueError):
        mapping.page_path(SOURCE, url)
    assert mapping.page_path(SOURCE, URL + "?sid=1&auth=secret#x") == URL


@pytest.mark.parametrize("partial", [{"query":"abc"},{"query":"a,b","kind":"keyword"},{"url":URL},
                                     {"expires":0},{"site":"GB"},{"query":"x@company.com","kind":"keyword"}])
def test_single_query_fixed_contract(partial):
    t = task()
    t["params"].update(partial)
    with pytest.raises(browser.Halt):
        member._validate(t)


def test_field_boundaries():
    row = {"asin":ASIN, "monthlySales":"1,052","brand":"West", "token":"ignored",
           "weeklySales":55, "login":"me", "rating":"4.1", "price":"$42.30"}
    rows = mapping.records({"data":{"items":[row]}, "private":{"data":[row]}})
    assert mapping.match(SOURCE, "asin", ASIN, "US", rows) == {"est_sales":1052, "brand":"West","rating":4.1,"price":42.3}
    assert not mapping.match(SOURCE, "asin", ASIN, "CA", [dict(row,site="US")])
    assert not mapping.match(SOURCE, "asin", ASIN, "US", [row,row])
    assert not mapping.match("helium10", "asin", ASIN, "US", [{"asin":ASIN,"monthly_sales":450, "price":500}])
    assert mapping.match("helium10", "asin", ASIN, "US", [
        {"asin":ASIN,"monthly_sales":450,"child_monthly_sales":100}]) == {"est_sales":100}
    assert mapping.match("helium10", "keyword", "Light", "US", [{"phrase":"light","search_volume":"302"}]) == {
        "monthly_search_volume":302}
    assert not set(mapping.safe_keys(rows)) & {"token", "login"}
    assert not mapping.validate_mapping(SOURCE,"asin",["ParentSales"],{"est_sales":"ParentSales"})


def test_local_query_does_not_return_raw_response_or_secrets(monkeypatch):
    enable()
    monkeypatch.setattr(browser, "profile", fake)
    monkeypatch.setattr(browser, "lookup", lambda *a: ({"est_sales":130}, "page-json"))
    out = member.run(task(), runner.Hooks())
    assert out["ok"] and out["result"]["values"] == {"est_sales":130}
    assert URL not in str(out)
    assert not member.run(task(), runner.Hooks())["ok"]
    assert not member._read(SOURCE)["enabled"]


def test_model_sees_only_allowed_column_names_and_approval_required(monkeypatch):
    enable(suggest=True)
    monkeypatch.setattr(browser,"profile",fake)
    def drift(*args):
        raise browser.Changed(["ProductMonthlySales"])
    def brain(request):
        assert ASIN not in str(request) and URL not in str(request)
        return ['{"est_sales":"ProductMonthlySales"}']
    monkeypatch.setattr(browser,"lookup",drift)
    res = member.run(task(), runner.Hooks(), brain)
    assert not res["ok"] and "待确认" in res["error"]
    state = member._read(SOURCE)
    assert not state["enabled"] and "mapping" not in state["recipes"]["asin:US"]
    args = SimpleNamespace(app=SOURCE, approve=True, disable=False)
    monkeypatch.setattr("builtins.input",lambda *_:"APPROVE")
    assert member.configure(args) == 0
    recipe = member._read(SOURCE)["recipes"]["asin:US"]
    assert recipe["revision"]==2 and recipe["mapping"]=={"est_sales":"ProductMonthlySales"}
    assert not mapping.propose(SOURCE,"asin",["userKey"],lambda *_:pytest.fail("不能发送账号字段"))


def test_bounded_on_local_clock():
    enable()
    member._reserve(SOURCE, "a", 2, 100)
    for tid, ts in [("b",101), ("a",121)]:
        with pytest.raises(browser.Halt):
            member._reserve(SOURCE, tid, 2, ts)
    member._reserve(SOURCE,"c",2,122)
    with pytest.raises(browser.Halt):
        member._reserve(SOURCE,"d",2,151)
    member._reserve(SOURCE,"d",2,90000)


@pytest.fixture(scope="module")
def chrome():
    pw = pytest.importorskip("playwright.sync_api")
    path = shutil.which("google-chrome") or shutil.which("chromium")
    if not path:
        pytest.skip("缺少本地 Chrome")
    with pw.sync_playwright() as engine:
        with engine.chromium.launch(executable_path=path, headless=True) as chrome:
            yield chrome


@pytest.mark.parametrize("scenario",["data","captcha","login","site","multiple","ambiguous","wrong","grid","warning"])
def test_real_browser_local_page_only(chrome,scenario):
    context = chrome.new_context(service_workers="block")
    calls=[]
    page = context.new_page()
    def route(r):
        url = r.request.url
        if url == URL:
            extra = {"captcha":"<span>验证码</span>", "login":"<input type=password>",
                     "ambiguous":"<input placeholder='ASIN'>", "site":"", "multiple":"<p>amazon.co.uk</p>"}.get(scenario,"")
            country = "CA" if scenario=="site" else "US"
            html = f'<p>{country}</p><input placeholder="ASIN"/><button>搜索</button>{extra}<main></main>'
            if scenario=="grid":
                html += """<script>document.querySelector('button').onclick=()=>{
                document.querySelector('main').innerHTML='<table><tr><th>ASIN</th><th>月销量</th></tr><tr><td>B0ABC00123</td><td>108</td></tr></table>'}</script>"""
            else:
                html += """<script>document.querySelector('button').onclick=()=>fetch('/api/product/search')</script>"""
            return r.fulfill(status=200,content_type="text/html; charset=utf-8",body=html)
        if url.endswith("/api/product/search"):
            calls.append(url)
            return r.fulfill(status=429 if scenario=="warning" else 200,content_type="application/json",
                             body=json.dumps({"data":{"list":[{"asin":"BAD" if scenario=="wrong" else ASIN,
                                                "monthlySales":108,"secret":"never returned"}]}}))
        return r.abort()
    context.route("**/*", route)
    try:
        def run():
            return browser.lookup(page,SOURCE,"asin",ASIN,"US",{"page":URL},lambda:None,timeout=2.5)
        if scenario in ("data","grid"):
            assert run() == ({"est_sales":108}, "visible-grid" if scenario=="grid" else "page-json")
        else:
            with pytest.raises(browser.Halt):
                run()
        assert len(calls) == (1 if scenario in ("data","wrong","warning") else 0)
    finally:
        context.close()

def test_node_declares_only_active_scopes(monkeypatch):
    monkeypatch.setattr(member.importlib.util, "find_spec", lambda name: True)
    cfg=enable()
    assert member.scopes() == ["sellersprite:asin:US"]
    assert member.enabled_types() == ["member.sellersprite"]
    member._save(SOURCE, dict(cfg, enabled=False))
    assert member.scopes() == []


def test_new_grant_survives_older_request_failing(monkeypatch):
    cfg=enable()
    monkeypatch.setattr(browser, "profile", fake)

    def changed(*args):
        member._save(SOURCE, dict(cfg, limit=3))
        raise browser.Halt("old request")

    monkeypatch.setattr(browser, "lookup", changed)
    assert not member.run(task(), runner.Hooks())["ok"]
    assert member._read(SOURCE)["enabled"]


def test_member_cli_defaults_to_abort_without_explicit_grant(tmp_path):
    import os
    import subprocess
    import sys
    if os.name == "nt":
        pytest.skip("PTY 只在 Unix 环境验证")
    import pty
    pyte = pytest.importorskip("pyte")
    master, slave = pty.openpty()
    try:
        os.write(master, b"\n")
        p = subprocess.run([sys.executable, "-m", "ivyea_agent.cli", "node", "member", "--app", SOURCE],
                           stdin=slave, stdout=slave, stderr=slave, timeout=30,
                           env={**os.environ, "IVYEA_HOME": str(tmp_path)})
        data = os.read(master, 8192)
    finally:
        os.close(master)
        os.close(slave)
    screen = pyte.Screen(160, 20)
    pyte.Stream(screen).feed(data.decode())
    text = "\n".join(screen.display)
    assert p.returncode == 1 and "ALLOW" in text and "风险" in text
    assert not (tmp_path / "member").exists()


LX = "https://erp.lingxing.com/#/amazon/listing"
SHOP = "Sample-US"
LX_ROW = {"店铺": SHOP, "ASIN": ASIN, "MSKU": "A-01", "近30天销量": "13", "FBA可售": "0",
          "售价": "$13.10", "账号": "private", "电话": "hidden", "订单号": "unused"}


def test_lingxing_visible_business_row_must_be_unique_and_match_shop():
    item = mapping.shop_item(ASIN, "US", SHOP, [LX_ROW, dict(LX_ROW, 店铺="Other")])
    assert item == {"msku": "A-01", "units_30d": 13, "price": 13.10, "fba_available": 0}
    for rows in [[dict(LX_ROW, 店铺="Other")], [dict(LX_ROW, 站点="CA")], [dict(LX_ROW, ASIN="wrong")],
                 [dict(LX_ROW, MSKU="")], [LX_ROW, dict(LX_ROW, MSKU="B")],
                 [{"ASIN": ASIN, "店铺": SHOP, "MSKU": "X", "销量": "80"}]]:
        assert mapping.shop_item(ASIN, "US", SHOP, rows) is None
    assert not mapping.propose("lingxing", "asin", ["ASIN"], lambda *_: pytest.fail("店铺字段禁止给模型"))
    assert mapping.page_path("lingxing", LX + "?sid=123&token=x") == LX
    with pytest.raises(ValueError):
        mapping.page_path("lingxing", "https://erp.lingxing.com/#/account/session")


def test_lingxing_local_grant_stays_on_pc(monkeypatch):
    monkeypatch.setattr(member.importlib.util, "find_spec", lambda name: True)
    recipe = {"page": LX, "revision": 1, "shop": SHOP}
    member._save("lingxing", {"enabled": True, "channel": "chrome", "limit": 10,
                              "recipes": {"asin:US:" + SHOP: recipe, "keyword:US": recipe}})
    assert member.scopes() == ["lingxing:asin:US"]
    assert member.enabled_types() == ["member.lingxing"]
    t = dict(task(), type="member.lingxing")
    for extra in ({}, {"shop": "other"}, {"shop": SHOP, "kind": "keyword"},
                  {"shop": SHOP, "url": LX}, {"shop": "a@b.com"}):
        obj = dict(t, params={**t["params"], **extra})
        assert not member.run(obj, runner.Hooks())["ok"]
    monkeypatch.setattr(browser, "profile", fake)
    monkeypatch.setattr(browser, "lookup", lambda *a: ({"msku": "A-01", "fba_available": 0}, "visible-grid"))
    t["params"]["shop"] = SHOP
    out = member.run(t, runner.Hooks())
    assert out["ok"] and out["result"]["shop"] == SHOP and LX not in str(out)


def test_lingxing_registration_and_real_visible_grid(chrome, monkeypatch):
    ctx = chrome.new_context(service_workers="block")
    calls = []
    page = ctx.new_page()
    def route(r):
        calls.append(r.request.url)
        html = """<p>美国站</p><input placeholder="请输入ASIN"/><button>查询</button><main></main>
        <script>document.querySelector('button').onclick=()=>{document.querySelector('main').innerHTML=
        '<table><tr><th>店铺</th><th>ASIN</th><th>MSKU</th><th>FBA可售</th><th>订单</th></tr>'+
        '<tr><td>Other</td><td>B0ABC00123</td><td>other-sku</td><td>999</td><td>hidden</td></tr>'+
        '<tr><td>Sample-US</td><td>B0ABC00123</td><td>A-01</td><td>0</td><td>hidden</td></tr></table>'}
        </script>"""
        return r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
    ctx.route("**/*", route)
    @contextmanager
    def launch(*args):
        yield page
    monkeypatch.setattr(browser, "profile", launch)
    def replies():
        yield "ALLOW"
        page.goto(LX)
        yield ""
        yield SHOP
        yield "SAVE"
    answers = replies()
    monkeypatch.setattr("builtins.input", lambda *a: next(answers))
    try:
        args = SimpleNamespace(app="lingxing", approve=False, disable=False, site="US", lookup="asin",
                               limit=10, browser="chrome", suggest_mapping=False)
        assert member.configure(args) == 0
        recipe = member._read("lingxing")["recipes"]["asin:US:" + SHOP]
        assert recipe["page"] == LX
        result = browser.lookup(page, "lingxing", "asin", ASIN, "US", recipe, lambda: None, timeout=2)
        assert result == ({"msku": "A-01", "fba_available": 0}, "visible-grid")
        assert all(url.startswith("https://erp.lingxing.com/") for url in calls)
    finally:
        ctx.close()


def test_helium_keyword_waits_for_site_then_reads_one_row(chrome):
    url = "https://members.helium10.com/keywords"
    ctx = chrome.new_context(service_workers="block")
    page = ctx.new_page()
    calls = []

    def route(r):
        calls.append(r.request.url)
        html = """<main></main><script>
        setTimeout(()=>{
          document.body.insertAdjacentHTML("beforeend",'<p>United States</p>'+
            '<input type="search" aria-label="Enter a keyword"><button>Get Keywords</button>')
          document.querySelector('button').onclick=()=>{
            if (document.querySelector('input').value !== 'travel bag') return;
            document.querySelector('main').innerHTML='<table><tr><th>Keyword Phrase</th><th>Search Volume</th></tr>'+
            '<tr><td>travel bags</td><td>95,201</td></tr><tr><td>travel bag</td><td>7,654</td></tr></table>'
          }
        }, 1100);</script>"""
        r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

    ctx.route("**/*", route)
    try:
        result = browser.lookup(page, "helium10", "keyword", "travel bag", "US",
                                {"page": url}, lambda: None, timeout=2)
        assert result == ({"monthly_search_volume": 7654}, "visible-grid")
        assert calls == [url]
    finally:
        ctx.close()


def test_shop_matching_does_not_ignore_rows_after_the_first_screen(chrome):
    assert mapping.valid_shop("Monkey Store-US")
    ctx = chrome.new_context()
    try:
        page = ctx.new_page()
        page.set_content("<table><tr><th>ASIN</th></tr>" + f"<tr><td>{ASIN}</td></tr>" * 25 + "</table>")
        with pytest.raises(browser.Halt, match="过多候选项"):
            browser.table_rows(page, ASIN)
    finally:
        ctx.close()
