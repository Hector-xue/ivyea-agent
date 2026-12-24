"""独立的本机浏览器。所有查询经站点正常搜索框提交，仅观察本次搜索结果。"""
from __future__ import annotations

import re
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

from . import mapping

WARN = re.compile(r"verify (?:that )?you are human|captcha|unusual activity|suspicious activity|account (?:warning|locked|suspended)"
                  r"|too many requests|sign in to continue|security verification|验证码|登录过期|账号异常|账号警告|账户警告|安全验证|访问频繁|人机验证|请先登录", re.I)
NAMES = {
    "asin": re.compile(r"(?<![a-z0-9])ASINs?(?![a-z0-9])|商品编号|产品编号", re.I),
    "keyword": re.compile(r"keywords?|关键词|关键字", re.I),
}
SUBMIT = re.compile(r"^(查询|搜索|开始查询|开始搜索|立即查询|获取关键词|查找关键词|search|find keywords|get keywords|analyze keywords|search products|apply filters)$", re.I)
SITES = mapping.SITES


class Halt(ValueError):
    """只带固定的提示语，不能将浏览器的异常正文传给工作台。"""


class NotReady(Halt):
    """站点或控件尚未显示。只允许在输入前短暂等待。"""


class Changed(Halt):
    def __init__(self, columns):
        super().__init__("会员页面或结果字段无法核实，请在本机检查页面并确认映射")
        self.columns = columns


@contextmanager
def profile(directory, channel):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise Halt("浏览器支持未安装，请在电脑上安装 member 扩展") from None
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sync_playwright() as driver:
        ctx = driver.chromium.launch_persistent_context(str(directory), channel=channel, headless=False,
                                                        accept_downloads=False)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(5000)
            yield page
        finally:
            ctx.close()


def _visible(loc):
    count = loc.count()
    if count > 24:
        raise Halt("页面有过多候选项，无法唯一核对。请缩小页面范围后重新登记")
    return [loc.nth(i) for i in range(count) if loc.nth(i).is_visible()]


def guard(page, provider, site, *, verify_site=True):
    try:
        mapping.page_path(provider, page.url)
    except ValueError:
        raise Halt("会员页面已跳转或登录失效，已停止") from None
    if (_visible(page.locator('input[type=password], iframe[src*="captcha" i], [id*="captcha" i]'))
            or _visible(page.get_by_text(WARN))):
        raise Halt("检测到登录页、验证码或账号警告，已停止，请在电脑上人工核对")
    if len(page.context.pages) != 1:
        raise Halt("专用浏览器应只打开一个查询标签页")
    if verify_site:
        labels = {name.casefold(): key for key, host in mapping.DOMAINS.items()
                  for name in [key, host, *SITES.get(key, ())]}
        pattern = re.compile(r"^(?:" + "|".join(map(re.escape, labels)) + r")$", re.I)
        current = page.locator('select:visible option:checked').all_text_contents()
        # 若显示多个候选站点不能凭第一个标签猜测。排除未选中的 option。
        shown = page.get_by_text(pattern).evaluate_all(
            """els => els.filter(e => e.tagName !== 'OPTION' && e.getClientRects().length &&
               getComputedStyle(e).visibility === 'visible').map(e => e.innerText)""")
        confirmed = {labels[label] for text in current + shown if text
                     and (label := text.strip().casefold()) in labels}
        if not confirmed:
            raise NotReady("工具页没有显示当前亚马逊站点，请检查站点选择")
        if confirmed != {site}:
            raise Halt("无法从专用浏览器核实当前亚马逊站点，已停止")


def search_controls(page, kind):
    for loc in (page.get_by_role("searchbox", name=NAMES[kind]),
                page.get_by_role("textbox", name=NAMES[kind]), page.get_by_placeholder(NAMES[kind])):
        boxes = _visible(loc)
        if boxes:
            break
    buttons = _visible(page.get_by_role("button", name=SUBMIT))
    if not boxes or not buttons:
        raise NotReady("未找到会员查询框或查询按钮，请在电脑上检查工具页")
    if len(boxes) != 1 or len(buttons) != 1:
        raise Halt("没有唯一匹配的会员查询框或查询按钮，请在电脑上检查工具页")
    box = boxes[0]
    if (box.get_attribute("type") or "text").lower() not in {"text", "search"} or not box.is_editable():
        raise Halt("目标控件不是可编辑的查询框")
    return box, buttons[0]


def table_rows(page, query):
    matched = []
    headers = []
    for table in _visible(page.get_by_role("table")) + _visible(page.get_by_role("grid")):
        names = [x.strip() for x in table.get_by_role("columnheader").all_inner_texts()]
        if not names or len(names) > 100:
            continue
        headers.append(dict.fromkeys(names))
        rows = table.get_by_role("row").filter(has_text=re.compile(re.escape(query), re.I))
        for row in _visible(rows):
            cells = row.locator('td:visible,[role=cell]:visible,[role=gridcell]:visible').all_inner_texts()
            if len(cells) == len(names):
                matched.append({k: v.strip() for k, v in zip(names, cells) if names.count(k) == 1})
    return matched, headers


def _result(response, provider, origin):
    if response.request.resource_type not in ("xhr", "fetch") or urlsplit(response.url).netloc != origin:
        return None
    try:
        mapping.result_path(provider, response.url)
    except ValueError:
        return None
    if response.status in (401, 403, 429):
        raise Halt("账号警告、登录失效或访问受限，会员查询已停止")
    if response.status != 200 or "application/json" not in (response.header_value("content-type") or "").lower():
        return None
    size = response.header_value("content-length")
    if size and (not size.isdigit() or int(size) > 2_000_000):
        return None
    try:
        payload = response.json()
    except Exception:
        return None
    if isinstance(payload, dict):
        if (str(payload.get("code")) in {"401", "403", "429"}
                or WARN.search(str(payload.get("message", ""))[:200]) or payload.get("captcha")):
            raise Halt("账号警告、登录失效或访问受限，会员查询已停止")
        if payload.get("success") is False:
            return None
    return mapping.records(payload)


def _wait_for_tool(page, provider, kind, site, recipe, check):
    deadline = time.monotonic() + 7
    while True:
        check()
        try:
            guard(page, provider, site)
            if mapping.page_path(provider, page.url) != recipe["page"]:
                raise Halt("已偏离登记的工具页，请在本机核实")
            return search_controls(page, kind)
        except NotReady:
            if time.monotonic() >= deadline:
                raise
            page.wait_for_timeout(250)


def lookup(page, provider, kind, query, site, recipe, check, *, timeout=22):
    """普通页面请求由网站自己发出。不复制或重放请求，不读取用户名、密码、Cookie 或授权头。"""
    check()
    page.goto(recipe["page"], wait_until="domcontentloaded", timeout=20000)
    box, button = _wait_for_tool(page, provider, kind, site, recipe, check)
    pending, columns = [], set()
    origin = urlsplit(page.url).netloc
    seen_before = table_rows(page, query)[0]
    check()
    box.fill(query)
    guard(page, provider, site)
    if mapping.page_path(provider, page.url) != recipe["page"] or box.input_value().strip() != query:
        raise Halt("目标搜索词已改变")
    # 店铺页不监听响应。只读取当前视图里可核对店铺、ASIN 和 MSKU 的一行。
    if provider != "lingxing":
        page.on("response", lambda response: pending.append(response))
    check()
    button.click()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        page.wait_for_timeout(450)
        check()
        guard(page, provider, site)
        if provider == "lingxing" and mapping.page_path(provider, page.url) != recipe["page"]:
            raise Halt("已离开登记的领星列表页，请在本机核对")
        found = []
        while pending:
            rows = _result(pending.pop(0), provider, origin)
            if not rows:
                continue
            columns.update(mapping.safe_keys(rows))
            item = mapping.match(provider, kind, query, site, rows, recipe.get("mapping"))
            if item:
                found.append(item)
        if found and all(item == found[0] for item in found):
            guard(page, provider, site)
            return found[0], "page-json"
        if found:
            raise Changed(sorted(columns)[:48])
        rows, headers = table_rows(page, query)
        if provider == "lingxing":
            item = mapping.shop_item(query, site, recipe["shop"], rows)
        else:
            columns.update(mapping.safe_keys(headers))
            item = mapping.match(provider, kind, query, site, rows, recipe.get("mapping"))
        if item and rows != seen_before:
            guard(page, provider, site)
            return item, "visible-grid"
    if provider == "lingxing":
        raise Halt("无法核对领星商品。请检查店铺、站点、ASIN 和 MSKU，确认查询后仅有一行匹配且有可读指标")
    raise Changed(sorted(columns)[:48])
