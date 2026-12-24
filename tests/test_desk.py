"""没有 Windows 也能跑的节点契约。模拟用户窗口，执行器、权限、重放、CLI 和 HTTP 走产品代码。"""
from __future__ import annotations

import copy
import io
import json
from contextlib import redirect_stdout

import httpx
import pytest

from ivyea_agent.desk import commands, gate, node, planner, runner, tree
from ivyea_agent.desk.drivers.windows import StopSignal
from ivyea_agent.desk.mcp import Server
from ivyea_agent.desk.protocol import DriverError, Element, Window
from ivyea_agent.desk.scripts import Library


class Browser:
    name = "fixture"

    def __init__(self):
        self.win = Window("17", "领星", "chrome.exe", "https://erp.lingxing.com/ads?token=SECRET")
        self.root = Element("root", "doc", "广告", children=[
            Element("field", "edit", "ASIN"), Element("search", "button", "查询"),
            Element("publish", "button", "提交"), Element("payment", "button", "付款方式"),
            Element("pw", "edit", "秘密名字", "秘密内容", password=True, children=[
                Element("x", "text", "密码的子内容")])])
        self.lock = self.mismatch = False
        self.actions = []

    def available(self):
        return True, ""

    def windows(self):
        return [copy.deepcopy(self.win)]

    def locked(self):
        return self.lock

    def tree(self, window, region="", max_nodes=400):
        return copy.deepcopy(self.root)

    def read(self, window, ref):
        return copy.deepcopy(tree.find(self.root, ref))

    def act(self, window, ref, action, value, takeover=False):
        self.actions.append((ref, action, value, takeover))
        if action == "type" and not self.mismatch:
            tree.find(self.root, ref).value = value
        if ref == "search":
            self.root.children.append(Element("result", "text", "广告花费 123"))
        return "已操作"

    def keys(self, window, keys, takeover=False):
        self.actions.append(keys)
        return "已按键"


def task(mode="background", goal="查 B012345678 广告"):
    return {"type": "desk.goal", "params": {"app": "lingxing", "mode": mode, "goal": goal}}


def brain(*steps):
    def generate(messages):
        yield from next(it)
    it = iter(steps)
    return generate


@pytest.mark.parametrize("bad", ["click", "type 0", "scroll 1 left", 'type 1 "x', "select 1", "click 1a",
                                  "click 1\nclick 2", "click 1 x", "type 1 \"abc\tdef\""])
def test_malformed_commands_have_no_effect(bad):
    with pytest.raises(commands.CommandError):
        commands.parse(bad)


def test_parse_and_stream():
    assert list(planner.lines(["# 说明\ncli", "ck 3\n", "done ok"])) == ["# 说明", "click 3", "done ok"]
    assert commands.parse('type #3 "红 色"').value == "红 色"
    assert commands.parse("我觉得先打开窗口") is None


def test_tree_hides_password_and_url_query():
    d = Browser()
    result = runner.run({"type": "desk.inspect", "params": {"app": "lingxing"}}, d, gate.Config())
    assert result["ok"]
    assert "密码框" in str(result)
    assert all(s not in str(result) for s in ["SECRET", "秘密", "密码的子内容"])
    assert not d.actions


@pytest.mark.parametrize("url", ["https://lingxing.com.evil.test", "file://erp.lingxing.com", "http://lingxing.com",
                                  "https://alice@erp.lingxing.com/", "https://lingxing.com:4439/", "", "https://[bad"])
def test_enforce_allowed_web_origin(url):
    d = Browser()
    d.win.url = url
    assert not runner.run(task(), d, gate.Config(), brain=brain("click 3"))["ok"]
    assert not d.actions


def test_empty_whitelist_is_intentional_and_bad_local_config_refuses(tmp_path):
    file = tmp_path / "desk.json"
    file.write_text('{"types":[]}', "utf8")
    assert not gate.load(file).types
    file.write_text('{', "utf8")
    with pytest.raises(ValueError):
        gate.load(file)


@pytest.mark.parametrize("line", ["click 5", "click 6", "type 6 abc", "key alt+f4", "key ctrl+l", "key enter",
                                   "click 151", "type 2 javascript:test", "type 3 test"])
def test_never_overridden_by_approval(line):
    d = Browser()
    hooks = runner.Hooks(confirm=lambda s: True, local=lambda s: True)
    assert not runner.run(task(), d, gate.Config(), hooks, brain=brain(line))["ok"]
    assert not d.actions


def test_approval_local_and_remote_and_timeout():
    for remote, local in [(False, False), (False, True), (True, False), (True, True)]:
        d = Browser()
        events = []
        hooks = runner.Hooks(report=events.append, confirm=lambda s: remote, local=lambda s: local)
        result = runner.run(task(), d, gate.Config(), hooks, brain=brain("click 4", "done 好"))
        assert result["ok"] == bool(d.actions) == (remote and local)
        if d.actions:
            assert events[0]["kind"] == "intent" and events[1]["risk"] == "R3"
            assert len(events[1]["times"]) == 6


@pytest.mark.parametrize("change", ["url", "site", "label", "value", "enabled", "lock", "closed"])
def test_target_rechecked_after_wait(change):
    d = Browser()
    def switch(step):
        if change == "url":
            d.win.url = "https://erp.lingxing.com/other"
        elif change == "site":
            d.win.url = "https://untrusted.test"
        elif change == "label":
            d.root.children[2].name = "删除商品"
        elif change == "value":
            d.root.children[2].value = "other"
        elif change == "lock":
            d.lock = True
        elif change == "closed":
            d.windows = lambda: []
        else:
            d.root.children[2].enabled = False
        return True
    hooks = runner.Hooks(confirm=switch, local=lambda step: True)
    result = runner.run(task(), d, gate.Config(), hooks, brain=brain("click 4"))
    assert not result.get("ok") and not d.actions


def test_stream_discard_stale_commands_and_verify_fill():
    d = Browser()
    def generate(messages):
        if "广告花费" in messages[-1]["content"]:
            yield "done 已查询\n"
        elif "B012345678" in messages[-1]["content"].partition("当前控件")[2]:
            yield "click 3\n"
        else:
            yield 'type 2 "B012345678"\nclick 4\n'
        pytest.fail("写完一条后不应继续等待或执行旧指令")
    result = runner.run(task(), d, gate.Config(), brain=generate)
    assert result["ok"] and result["result"]["model_calls"] == 3
    assert [a[0] for a in d.actions] == ["field", "search"]
    d = Browser()
    d.mismatch = True
    assert "读回值" in runner.run(task(), d, gate.Config(), brain=generate)["error"]
    assert len(d.actions) == 1


def test_dry_run_interrupt_and_invalid_task():
    d = Browser()
    assert runner.run(task("dry"), d, gate.Config(), brain=brain("click 4"))["ok"]
    assert not runner.run(task("takeover"), d, gate.Config(), brain=brain("click 3"))["ok"]
    assert not runner.run(task(), d, gate.Config(), runner.Hooks(interrupted=lambda: True))["ok"]
    assert not runner.run({"type": "shell"}, d, gate.Config())["ok"]
    assert not d.actions
    d.lock = True
    assert runner.run(task(), d, gate.Config())["suspend"]
    assert runner.run({"type": "desk.ping"}, d, gate.Config())["ok"]


def test_ambiguous_window_fixed_read_and_max_steps():
    d = Browser()
    assert runner.run(task(goal="读取窗口"), d, gate.Config())["result"]["model_calls"] == 0
    assert not runner.run(task(), d, gate.Config(max_steps=1), brain=brain("click 3", "click 4"))["ok"]
    d.windows = lambda: [d.win, d.win]
    assert "多个" in runner.run(task(), d, gate.Config(), brain=brain("click 3"))["error"]


def test_replay_needs_human_then_zero_calls_on_new_asin(tmp_path):
    lib = Library(tmp_path)
    d = Browser()
    first = runner.run(task(), d, gate.Config(), brain=brain("type 2 B012345678", "click 3", "done 好"), scripts=lib)
    key = first["result"]["draft_script"]
    assert lib.manage()[0]["active"] == 0
    assert lib.health() == {"active": 0, "pending": 1, "invalid": 0, "failed": 0}
    assert "B012345678" not in (tmp_path / (key + ".json")).read_text()
    lib.manage(key, approve=True)
    d = Browser()
    second = runner.run(task(goal="查 B076543210 广告"), d, gate.Config(), brain=lambda m: pytest.fail(), scripts=lib)
    assert second["result"]["model_calls"] == 0 and d.actions[0][2] == "B076543210"
    assert lib.manage()[0]["success"] == 1
    d = Browser()
    d.root.children[1].name = "查找"
    repair = runner.run(task(), d, gate.Config(), brain=brain("click 3", "done 修复"), scripts=lib)
    assert repair["result"]["revision"] == 2
    assert lib.health() == {"active": 1, "pending": 1, "invalid": 0, "failed": 1}
    (tmp_path / "invalid.json").write_text("{}")
    assert lib.health()["invalid"] == 1
    assert len(d.actions) == 2
    assert lib.manage(key)["active"] == 1
    assert lib.manage(key, approve=True)["active"] == 2
    assert lib.manage(key, revision=1)["active"] == 1


def test_replay_does_not_inherit_consent(tmp_path):
    lib = Library(tmp_path)
    first = runner.run(task(), Browser(), gate.Config(), runner.Hooks(confirm=lambda s: True, local=lambda s: True),
                       brain=brain("click 4", "done 好"), scripts=lib)
    lib.manage(first["result"]["draft_script"], approve=True)
    d = Browser()
    assert not runner.run(task(), d, gate.Config(), scripts=lib)["ok"] and not d.actions


def test_mcp_snapshot_single_use_and_shared_gate(tmp_path):
    d = Browser()
    mcp = Server(d, gate.Config(), StopSignal(), Library(tmp_path), "background")
    snap = mcp.call("desk_read", {"app": "lingxing"})["snapshot"]
    with pytest.raises(DriverError):
        mcp.call("desk_act", {"line": "click 5", "snapshot": snap})
    with pytest.raises(ValueError):
        mcp.call("desk_act", {"line": "click 3", "snapshot": snap})
    assert not d.actions


@pytest.mark.parametrize("url", ["http://example.test", "https://user:password@example.test", "ftp://localhost",
                                  "https://ops.test?x=y", "https://ops.test\\@other", ""])
def test_no_insecure_credentials(url):
    with pytest.raises(ValueError):
        node.server_url(url)


def test_node_http_long_poll_and_cancel_before_action():
    calls = []
    def transport(req):
        calls.append((req.url.path, json.loads(req.read())))
        if req.url.path.endswith("/poll"):
            return httpx.Response(200, json={"task": {**task(), "id": "t_" + "1" * 16}})
        return httpx.Response(200, json={"cancel": calls[-1][1].get("body", {}).get("kind") == "intent"})
    d = Browser()
    with httpx.Client(base_url="https://ops.test/api/desk-node/", transport=httpx.MockTransport(transport)) as client:
        worker = node.Node(client, d, gate.Config(), brain=brain("click 3"))
        assert not worker.once()["ok"] and not d.actions
    assert calls[-1][0].endswith("/finish") and not calls[-1][1]["ok"]


def test_cli_status():
    from ivyea_agent import cli
    out = io.StringIO()
    with redirect_stdout(out):
        assert cli.main(["node", "status"]) == 0
    assert "允许应用" in out.getvalue()


def test_ocr_permission_is_local_opt_in_once(monkeypatch):
    from ivyea_agent.desk import vision
    d = Browser()
    calls = []
    monkeypatch.setattr(vision, "read_window", lambda *args: calls.append(True) or "一个测试词")
    hooks = runner.Hooks(local=lambda s: True)
    for cfg in [gate.Config(), gate.Config(vision=True)]:
        assert not runner.run(task(), d, cfg, hooks, brain=brain("ask 读不到"))["ok"]
    assert not calls
    d.root.children = d.root.children[:3]
    result = runner.run(task(), d, gate.Config(vision=True), hooks, brain=brain("ask 读不到", "done 已读取"))
    assert result["result"]["screenshots"] == len(calls) == 1
    assert "一个测试词" not in str(result)


def test_cua_disabled_images_and_unique_bound_token():
    from ivyea_agent.desk.drivers.alternatives import CuaDriver
    from unittest.mock import Mock
    mcp = Mock()
    c = CuaDriver(gate.Config(), StopSignal(), mcp)
    e = {"role": "Button", "label": "查询", "element_token": "tok", "in_web_content": True}
    doc = {"pid": 9, "window_id": 17, "elements": [e, {**e, "in_web_content": False}]}
    mcp.call_tool.return_value = {"structuredContent": doc}
    assert c._token(Browser().win, 9, Element("s", "button", "查询")) == "tok"
    assert mcp.call_tool.call_args[0][1]["include_screenshot"] is False
    doc["elements"].append(e)
    with pytest.raises(DriverError):
        c._token(Browser().win, 9, Element("s", "button", "查询"))


def test_uia_password_value_never_queried_and_background_no_mouse(monkeypatch):
    from unittest.mock import Mock
    from ivyea_agent.desk.drivers.uia import UIADriver
    auto = Mock()
    driver = UIADriver(gate.Config(), auto=auto)
    win = Browser().win
    c = Mock(ControlTypeName="EditControl", IsPassword=True, IsEnabled=True)
    c.GetRuntimeId.return_value = [2, 1]
    c.GetTopLevelControl.return_value.NativeWindowHandle = int(win.handle)
    assert driver._element(c).password
    c.GetPattern.assert_not_called()
    c.IsPassword = False
    monkeypatch.setattr(driver, "locked", lambda: False)
    driver.refs["2.1"] = c
    ctrl = c.GetPattern.return_value
    ctrl.IsReadOnly = False
    ctrl.SetValue.return_value = True
    assert driver.act(win, "2.1", "type", "{Ctrl}A")
    ctrl.SetValue.assert_called_once_with("{Ctrl}A", waitTime=0.08)
    c.SetFocus.assert_not_called()
    auto.SendKeys.assert_not_called()
    auto.Click.assert_not_called()
    c.GetPattern.return_value = None
    with pytest.raises(DriverError):
        driver.act(win, "2.1", "click")
    c.Click.assert_not_called()


def test_windows_missing_config_and_parameter_types():
    d = Browser()
    for kind in ("desk.goal", "desk.inspect", "desk.command"):
        assert not runner.run({"type": kind, "params": {}}, d, gate.Config())["ok"]
    for value in ("3", {}, None, True):
        job = task()
        job["params"]["max_steps"] = value
        assert not runner.run(job, d, gate.Config())["ok"]
    d.win = Window("1", "紫鸟", "other.exe", "https://lingxing.com")
    assert gate.window_ok(gate.Config(), "ziniao", d.win)
    assert gate.window_ok(gate.Config(), "lingxing", d.win)


def test_fixed_read_does_not_load_model(tmp_path, monkeypatch):
    monkeypatch.setattr(planner, "default_brain", lambda: pytest.fail("固定命令不应启动主脑"))
    res = runner.run(task(goal="读取表单"), Browser(), gate.Config(), scripts=Library(tmp_path))
    assert res["ok"] and res["result"]["source"] == "固定命令"


@pytest.mark.parametrize("action,text", [(["status"], "电脑节点"), (["scripts", "--report"], "desk-scripts.html")])
def test_desk_node_cli_pty(action, text, tmp_path):
    import os
    import sys
    if os.name == "nt":
        pytest.skip("PTY 只在 Unix 环境验证")
    import pty
    import subprocess
    pyte = pytest.importorskip("pyte")
    m, s = pty.openpty()
    try:
        p = subprocess.run([sys.executable, "-m", "ivyea_agent.cli", "node", *action],
                           env={**os.environ, "IVYEA_HOME": str(tmp_path)}, stdin=s, stdout=s, stderr=s, timeout=30)
        data = os.read(m, 8192)
    finally:
        os.close(m)
        os.close(s)
    screen = pyte.Screen(160, 20)
    pyte.Stream(screen).feed(data.decode())
    assert p.returncode == 0 and text in "\n".join(screen.display)


def _form(template="seller.listing"):
    import time
    d = Browser()
    app = {"seller.listing": "seller_central", "lingxing.listing": "lingxing", "ads.create": "ads_console",
           "ads.change": "ads_console"}[template]
    d.win.url = "https://" + gate.DEFAULT_APPS[app]["hosts"][0] + "/form"
    d.root.children = [Element("shop", "button", "West"), Element("site", "text", "United States"),
                       Element("original", "text", "A-1")]
    if template == "ads.create":
        fields = {"sku": "A-1", "campaign": "C1", "group": "G1", "budget": "10", "bid": "0.35",
                  "state": "PAUSED", "match": "AUTO"}
        labels = ["SKU", "Campaign name", "Ad group name", "Daily budget", "Bid", "Campaign state", "Targeting type"]
        for (k, v), name in zip(fields.items(), labels):
            d.root.children.append(Element(k, "edit", name, v if k in {"state", "match"} else ""))
        submit = "Create campaign"
    elif template == "ads.change":
        fields = {"bid": "0.35"}
        d.root.children.append(Element("bid", "edit", "Bid", ".4"))
        submit = "Save"
    else:
        fields = {"item_name": "Desk light", "price": "21.99"}
        d.root.children.extend([Element("title", "edit", "Title"), Element("price", "edit", "Price")])
        submit = "立即刊登" if app == "lingxing" else "Save and finish"
    d.root.children.append(Element("submit", "button", submit))
    packet = {"template": template, "fields": fields, "shop": "West", "site": "US", "intent": "edit",
              "sku": "A-1", "target_id": "A-1", "expires": time.time() + 120}
    packet.pop("sku" if template == "ads.change" else "target_id")
    if template.startswith("ads."):
        packet["sid"] = "987"
    if template == "ads.change":
        packet["before"] = {"bid": "0.40"}
    return d, packet, app


def _run_form(d, packet, app, **kw):
    return runner.run({"type": "desk.form", "params": {"app": app, "packet": json.dumps(packet)}},
                      d, gate.Config(), runner.Hooks(**kw))


@pytest.mark.parametrize("template", ["seller.listing", "lingxing.listing", "ads.create", "ads.change"])
def test_template_binds_shop_fields_and_human_confirmation(template):
    d, p, app = _form(template)
    prompts = []
    out = _run_form(d, p, app, confirm=lambda step: prompts.append(step) or True, local=lambda _: True)
    assert out["ok"], out
    assert out["result"]["submitted"] and d.actions[-1][0] == "submit"
    assert out["result"]["model_calls"] == out["result"]["screenshots"] == 0
    assert prompts[-1]["readback"]["店铺"] == "West" and prompts[-1]["readback"]["站点"] == "US"
    assert prompts[-1]["risk"] == "R3"


@pytest.mark.parametrize("change", ["app", "captcha", "stale", "shop", "site", "cmd", "target"])
def test_template_rejects_unsafe_tasks_before_any_write(change):
    d, p, app = _form()
    if change == "app":
        app = "lingxing"
    if change == "captcha":
        d.root.children.append(Element("x", "text", "请进行安全验证"))
    if change == "stale":
        p["expires"] = 0
    if change == "shop":
        p["shop"] = "Other"
    if change == "site":
        p["site"] = "UK"
    if change == "cmd":
        p["fields"]["script"] = "click Submit"
    if change == "target":
        p["sku"] = "B-2"
        p["target_id"] = "A-1"
    out = _run_form(d, p, app, confirm=lambda _: True, local=lambda _: True)
    assert not out["ok"] and not d.actions


def test_form_drift_during_final_confirmation_cannot_submit():
    d, p, app = _form()
    def approve(step):
        if step.get("readback"):
            tree.find(d.root, "price").value = "9999"
        return True
    result = _run_form(d, p, app, confirm=approve, local=lambda _: True)
    assert not result["ok"] and "表单" in result["error"]
    assert not any(a[0] == "submit" for a in d.actions)


def test_incomplete_form_returns_seen_controls_no_submission():
    d, p, app = _form()
    d.root.children.append(Element("p2", "edit", "Price"))
    out = _run_form(d, p, app, confirm=lambda _: True, local=lambda _: True)
    assert out["ok"] and not out["result"]["submitted"] and "Price" in out["result"]["seen"]
    assert all(a[0] not in {"p2", "price", "submit"} for a in d.actions)


def test_approved_project_image_uses_ephemeral_jpeg_then_checks_filename():
    from PIL import Image
    d, p, app = _form()
    d.root.children.append(Element("upload", "button", "Choose files"))
    p["images"] = ["x" * 43]
    buf = io.BytesIO()
    Image.new("RGB", (10, 10), "blue").save(buf, "PNG")
    paths = []
    def upload(win, ref, files, check):
        assert ref == "upload" and len(files) == 1 and files[0].read_bytes().startswith(b"\xff\xd8")
        paths.extend(files)
        d.root.children.append(Element("file", "text", files[0].name))
    d.upload = upload
    result = _run_form(d, p, app, confirm=lambda _: True, local=lambda _: True, download=lambda i: buf.getvalue())
    assert result["ok"] and result["result"]["submitted"]
    assert paths and not paths[0].exists()


def test_ad_start_must_be_paused():
    d, p, app = _form("ads.create")
    p["fields"]["state"] = "ENABLED"
    assert not _run_form(d, p, app)["ok"] and not d.actions

@pytest.mark.parametrize("old,new", [("0.39", ".35"), ("0.40", ".55"), ("0", ".35"), ("0.40", "nan")])
def test_ad_form_checks_live_value_and_cap_before_typing(old, new):
    d, packet, app = _form("ads.change")
    packet["before"]["bid"] = old
    packet["fields"]["bid"] = new
    out = _run_form(d, packet, app, confirm=lambda _: True, local=lambda _: True)
    assert not out["ok"] and not d.actions


def test_library_edit_invalid_revision_and_private_report(tmp_path):
    from ivyea_agent.desk import script_report
    lib = Library(tmp_path / "scripts")
    goal = "查 B012345678 广告 <script>alert(1)</script>"
    res = runner.run(task(goal=goal), Browser(), gate.Config(), brain=brain("click 3", "done 完成"), scripts=lib)
    key = res["result"]["draft_script"]
    first = lib.manage(key, approve=True)
    changed = [{**first["versions"][0]["steps"][0], "expect": "sensitive text not in report"}]
    saved = lib.manage(key, steps=changed)
    assert saved["active"] == 1 and saved["versions"] == 2
    for fields in ({"verb": "shell"}, {"verb": "key", "value": "alt+f4"}, {"verb": "click", "extra": 1}):
        with pytest.raises(ValueError):
            lib.manage(key, steps=[{**changed[0], **fields}])
    with pytest.raises(ValueError):
        lib.manage(key, steps=changed, approve=True)
    assert runner.run(task(goal=goal), Browser(), gate.Config(), brain=lambda m: pytest.fail(), scripts=lib)["ok"]
    (lib.folder / "1234567890abcdef.json").write_text("[42]")
    report = script_report.write(lib)
    assert report["scripts"] == 2
    assert lib.health() == {"active": 1, "pending": 1, "invalid": 1, "failed": 0}
    html = (tmp_path / "desk-scripts.html").read_text("utf-8")
    assert "100%" in html and "格式异常" in html and "&lt;script&gt;" in html
    assert all(token not in html for token in ("<script>", "sensitive text", "B012345678", "https://"))
    damaged = dict(first, active=-1)
    lib._save(damaged)
    assert lib.health()["invalid"] == 2
    d = Browser()
    assert not runner.run(task(goal=goal), d, gate.Config(), scripts=lib)["ok"] and not d.actions


def test_changing_revision_during_run_does_not_get_undone(tmp_path):
    lib = Library(tmp_path)
    res = runner.run(task(), Browser(), gate.Config(), brain=brain("click 3", "done 好"), scripts=lib)
    key = res["result"]["draft_script"]
    first = lib.manage(key, approve=True)
    lib.manage(key, steps=[{**first["versions"][0]["steps"][0], "expect": "ASIN"}])
    d = Browser()
    act = d.act

    def apply(*args, **kw):
        lib.manage(key, revision=2)
        return act(*args, **kw)
    d.act = apply
    assert runner.run(task(), d, gate.Config(), scripts=lib)["ok"]
    assert lib.manage(key)["active"] == 2 and lib.manage(key)["success"] == 1


def test_script_report_no_external_resources_and_fits_phone(tmp_path):
    import shutil
    from pathlib import Path
    from ivyea_agent.desk import script_report
    pw = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("需要本机 Chrome")
    lib = Library(tmp_path / "scripts")
    for goal in ("查看广告 <img src=x>", "核实" + "A"*128):
        item = runner.run(task(goal=goal), Browser(), gate.Config(), brain=brain("click 3", "done 好"), scripts=lib)
        assert item["ok"]
    uri = Path(script_report.write(lib)["report"]).as_uri()
    with pw.sync_playwright() as engine:
        with engine.chromium.launch(executable_path=chrome, headless=True) as browser:
            page = browser.new_page()
            requests = []
            page.on("request", lambda r: requests.append(r.url))
            page.goto(uri)
            page.locator("summary").first.click()
            assert page.locator("article").count() == 2
            assert page.locator("img,script").count() == 0 and requests == [uri]
            for width in (320, 1366):
                page.set_viewport_size({"width": width, "height": 820})
                assert page.evaluate("document.documentElement.scrollWidth") == width
                page.screenshot(path=tmp_path / f"report-{width}.png")
