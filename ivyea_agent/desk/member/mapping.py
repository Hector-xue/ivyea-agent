"""只提取请求对应的指标。领星只看指定店铺的可见表格，原始响应和凭据不进入工作台。"""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

SOURCES = {
    "lingxing": {
        "hosts": ("erp.lingxing.com",),
        "asin": {"asin": ("ASIN",), "msku": ("MSKU", "Merchant SKU"),
                 "fba_available": ("FBA可售", "FBA可售库存", "FBA Available"),
                 "units_30d": ("近30天销量", "近30日销量", "30天销量", "Units sold (30 days)"),
                 "price": ("售价", "Price")},
    },
    "sellersprite": {
        "hosts": ("www.sellersprite.com", "sellersprite.com", "cn.sellersprite.com"),
        "asin": {"asin": ("asin", "ASIN"), "title": ("title", "productTitle", "商品标题", "标题"),
                 "brand": ("brand", "品牌"), "est_sales": ("monthlySales", "月销量", "近30天销量", "Monthly Sales"),
                 "price": ("price", "价格", "Price"), "review_count": ("reviews", "评论数"),
                 "rating": ("rating", "评分"), "bsr": ("bsr", "BSR")},
        "keyword": {"keyword": ("keyword", "关键词", "Keyword"), "monthly_search_volume": (
            "monthlySearchVolume", "searchVolume", "月搜索量", "Monthly Search Volume")},
    },
    "helium10": {
        "hosts": ("members.helium10.com", "www.helium10.com", "helium10.com"),
        "asin": {"asin": ("asin", "ASIN", "amazon_standard_identification_number"),
                 "title": ("title", "Product Title", "Title"), "brand": ("brand", "Brand"),
                 "est_sales": ("child_monthly_sales", "ASIN Sales", "Child Monthly Sales", "Monthly Unit Sales"),
                 "price": ("Price",), "review_count": ("review_count", "Review Count"),
                 "rating": ("reviews_rating", "Ratings"), "bsr": ("bsr", "BSR")},
        "keyword": {"keyword": ("phrase", "keyword", "Keyword Phrase", "Keyword"),
                    "monthly_search_volume": ("search_volume", "Search Volume", "Search Volume (30 days)")},
    },
}
DOMAINS = {"US": "amazon.com", "CA": "amazon.ca", "UK": "amazon.co.uk", "DE": "amazon.de",
           "FR": "amazon.fr", "IT": "amazon.it", "ES": "amazon.es", "JP": "amazon.co.jp",
           "AU": "amazon.com.au", "MX": "amazon.com.mx", "IN": "amazon.in", "BR": "amazon.com.br"}
SITES = {"US": ("美国", "美国站", "United States"), "DE": ("德国", "德国站", "Germany"),
         "UK": ("英国", "英国站", "United Kingdom"), "JP": ("日本", "日本站", "Japan"),
         "CA": ("加拿大", "加拿大站", "Canada"), "FR": ("法国", "法国站", "France"),
         "IT": ("意大利", "意大利站", "Italy"), "ES": ("西班牙", "西班牙站", "Spain"),
         "AU": ("澳大利亚", "澳洲站", "Australia"), "MX": ("墨西哥", "墨西哥站", "Mexico"),
         "IN": ("印度", "印度站", "India"), "BR": ("巴西", "巴西站", "Brazil")}
RESTRICTED = re.compile(r"token|session|cookie|auth|password|account|user|login|billing|payment|profile|email|credit|"
                        r"bearer|secret|sign[\W_]*in|key(?!word)|customer|purchase|address|mobile|phone|订单|登录|账号|"
                        r"密码|密钥|邮箱|付款|余额|额度|客户", re.I)
METRIC = re.compile(r"asin|keyword|phrase|product|title|brand|review|price|search|volume|unit|sales|rating|rank|bsr|"
                    r"词|商品|销量|价格|标题|品牌|搜索量|评论|排名|评分", re.I)
FIELD = re.compile(r"[\w ()\-./%]{1,60}", re.UNICODE)


def valid_shop(name):
    return (isinstance(name, str) and name == name.strip() and name.isprintable()
            and bool(re.fullmatch(r"[\w .()（）&+\-]{1,64}", name)))


def recipe_key(kind, site, shop=""):
    return f"{kind}:{site}" + (f":{shop}" if shop else "")


def page_path(provider: str, url: str) -> str:
    p = urlsplit(url)
    if (p.scheme != "https" or p.netloc not in SOURCES[provider]["hosts"] or RESTRICTED.search(p.path)
            or not re.fullmatch(r"/[a-zA-Z0-9_./-]{0,150}", p.path) or ".." in p.path
            or re.search(r"[A-Za-z0-9]{28}|\d{7}", p.path)):
        raise ValueError("只允许会员站点内的固定工具页面，请先手动完成登录和站点选择")
    # 单页应用常用 #/path。仅保留固定导航路径，不保存查询参数或锚点里的身份信息。
    route = p.fragment.split("?", 1)[0]
    if route.startswith("/"):
        if (not re.fullmatch(r"/[a-zA-Z0-9_./-]{1,150}", route) or ".." in route or "//" in route
                or RESTRICTED.search(route) or re.search(r"[A-Za-z0-9]{28}|\d{7}", route)):
            raise ValueError("请打开不含账号或临时标识的工具页")
        return f"https://{p.netloc}{p.path}#{route}"
    return f"https://{p.netloc}{p.path}"


def result_path(provider: str, url: str) -> str:
    """仅看来自已登记网站的查询结果。去掉查询参数，忽略登录和账户等请求。"""
    p = urlsplit(page_path(provider, url))
    if not re.search("product|asin|keyword|research|search|cerebro|black-?box|magnet", p.path, re.I):
        raise ValueError("非查询结果")
    return p.path


def allowed_name(k):
    return (isinstance(k, str) and FIELD.fullmatch(k) and METRIC.search(k) and not RESTRICTED.search(k)
            and not re.search(r"[\dA-Fa-f]{12}", k))


def safe_keys(rows):
    names = {k for row in rows for k in row if allowed_name(k)}
    return sorted(names)[:48]


def _number(raw, field):
    value = str(raw).strip()
    if field == "price":
        value = value.lstrip("$£€¥￥ ").strip()
    if not re.fullmatch(r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?", value):
        return None
    try:
        n = Decimal(value.replace(",", ""))
    except InvalidOperation:
        return None
    if not 0 <= n < 10**12 or (field == "rating" and n > 5):
        return None
    if field in ("price", "rating"):
        return float(n)
    return int(n) if int(n) == n else None


def _value(row, names, field):
    for name in names:
        raw = row.get(name)
        if not isinstance(raw, (str, float, int)) or isinstance(raw, bool):
            continue
        if field in {"title", "brand", "keyword", "asin", "msku"}:
            s = str(raw).strip()
            if s and len(s) <= 500 and s.isprintable() and not re.search(r"@|https?://|Bearer\s", s, re.I):
                return s
        else:
            value = _number(raw, field)
            if value is not None:
                return value
    return None


def records(payload):
    """只看常用数据容器，不扫描其余对象。"""
    if not isinstance(payload, (dict, list)):
        return []
    batch, out = [payload], []
    for _ in range(5):
        more = []
        for obj in batch[:150]:
            if isinstance(obj, list):
                more.extend(obj[:120])
            elif isinstance(obj, dict):
                out.append(obj)
                for key in ("data", "items", "rows", "products", "keywords", "results", "list", "records", "result"):
                    if isinstance(obj.get(key), (dict, list)):
                        more.append(obj[key])
        batch = more
    return out


def shop_item(query, site, shop, rows):
    """领星表格里一个店铺的一个 ASIN 可能对应多个 MSKU。无法唯一确定时不选第一行。"""
    if not valid_shop(shop):
        return None
    fields = SOURCES["lingxing"]["asin"]
    candidates = []
    for row in rows:
        if not isinstance(row, dict) or str(row.get("ASIN", "")).strip().upper() != query:
            continue
        shops = [row[k] for k in ("店铺", "店铺名称", "Store", "Store name") if k in row]
        if not shops or any(value != shop for value in shops):
            continue
        labels = {value.casefold() for value in (site, DOMAINS[site], *SITES.get(site, ()))}
        if any(str(row[k]).casefold() not in labels for k in
               ("站点", "site", "marketplace", "Marketplace") if k in row):
            continue
        candidates.append(row)
    if len(candidates) != 1:
        return None
    result = {}
    for field, names in fields.items():
        if field == "asin":
            continue
        value = _value(candidates[0], names, field)
        if value is not None:
            result[field] = value
    if not re.fullmatch(r"[\w .()（）&+\-/#]{1,100}", result.get("msku", "")) or len(result) < 2:
        return None
    return result


def match(provider: str, kind: str, query: str, site: str, rows: list, extra=None):
    if provider == "lingxing":
        return None
    fields = SOURCES[provider][kind]
    matches = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if _value(row, fields[kind], kind) is None or str(_value(row, fields[kind], kind)).casefold() != query.casefold():
            continue
        if any(k in row and str(row[k]).upper() != site for k in ("marketplace", "site", "countryCode")):
            continue
        item = {}
        for field, names in fields.items():
            if field == kind:
                continue
            override = (extra or {}).get(field)
            value = _value(row, (override,) if override and allowed_name(override) else names, field)
            if value is not None:
                item[field] = value
        if item:
            matches.append(item)
    if len(matches) != 1:
        return None
    return matches[0]


def validate_mapping(provider, kind, columns, mapping):
    if provider == "lingxing" or not isinstance(mapping, dict) or not mapping or len(mapping) > 8:
        return {}
    for field, col in mapping.items():
        if (field not in SOURCES[provider][kind] or field == kind or not allowed_name(col)
                or col not in columns or re.search(r"cent|revenue|year|weekly|daily|parent|amount|销售额|父体|周销|年销", col, re.I)):
            return {}
    return mapping


def propose(provider, kind, columns, brain):
    """模型只能在脱敏的列名里选择，不能改变查询对象、站点、路径或执行动作。"""
    if provider == "lingxing" or not columns or not brain or not all(allowed_name(k) for k in columns):
        return {}
    fields = sorted(set(SOURCES[provider][kind]) - {kind})
    prompt = ("从以下公开列名中匹配商品或关键词指标。只回答 JSON 对象，键必须来自字段，值为一个列名。"
              "销量仅限子 ASIN 月销量，搜索量仅限月搜索量，价钱须为原货币单位。不确定则省略。")
    try:
        answer = ""
        for chunk in brain([{"role": "user", "content": prompt + json.dumps({"字段": fields, "列名": columns}, ensure_ascii=False)}]):
            answer += chunk
            if len(answer) > 2000:
                return {}
        return validate_mapping(provider, kind, columns, json.loads(answer))
    except Exception:
        return {}
