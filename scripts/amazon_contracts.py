"""Extract only the fields we exercise from the official API models (no example data or descriptions).

python scripts/amazon_contracts.py /path/to/listingsItems_2021-08-01.json \
    /path/to/definitionsProductTypes_2020-09-01.json /path/to/SponsoredProducts_prod_3p.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SOURCES = [
    "https://raw.githubusercontent.com/amzn/selling-partner-api-models/main/models/listings-items-api-model/listingsItems_2021-08-01.json",
    "https://raw.githubusercontent.com/amzn/selling-partner-api-models/main/models/product-type-definitions-api-model/definitionsProductTypes_2020-09-01.json",
    "https://d1y2lf8k3vrkfu.cloudfront.net/openapi/en-us/dest/SponsoredProducts_prod_3p.json",
]


def resolve(spec, field):
    if "$ref" in field:
        field = spec[field["$ref"].split("/")[-1]]
    return field


def shape(spec, field, depth=0):
    field = resolve(spec, field)
    if "enum" in field:
        return {"enum": field["enum"]}
    if "items" in field:
        return [shape(spec, field["items"], depth + 1)]
    if "properties" in field and depth < 6:
        return {key + ("!" if key in field.get("required", []) else ""): shape(spec, val, depth + 1)
                for key, val in field["properties"].items()}
    return field.get("type", "object")


def extract(items, ptd, ads):
    result = {"sources": SOURCES}
    for api in (items, ptd):
        spec = api["definitions"]
        for path, methods in api["paths"].items():
            for method, op in methods.items():
                if method not in {"get", "patch", "put"}:
                    continue
                entry = result[op["operationId"]] = {"method": method.upper(), "path": path, "query": {}}
                for p in op["parameters"]:
                    if p["in"] == "body":
                        entry["body"] = shape(spec, p["schema"])
                    if p["in"] == "query":
                        entry["query"][p["name"] + ("!" if p.get("required") else "")] = shape(spec, p)
                if method != "get":
                    sub = spec["ListingsItemSubmissionResponse"]
                    entry["reply"] = sub["required"]
                    entry["statuses"] = sub["properties"]["status"]["enum"]
    spec = ads["components"]["schemas"]
    for name in ("campaigns", "adGroups", "productAds", "keywords", "negativeKeywords",
                 "campaignNegativeKeywords", "targets"):
        for suffix in ("", "/list"):
            path = "/sp/" + name + suffix
            for method, op in ads["paths"][path].items():
                if method not in {"post", "put"}:
                    continue
                media, obj = next(iter(op["requestBody"]["content"].items()))
                code = "200" if suffix else "207"
                reply = resolve(spec, op["responses"][code]["content"][media]["schema"])
                entry = result[method.upper() + " " + path] = {
                    "media": media, "body": shape(spec, obj["schema"]), "code": int(code)}
                if not suffix:
                    key, bulk = next(iter(reply["properties"].items()))
                    success = resolve(spec, resolve(spec, bulk)["properties"]["success"]["items"])
                    entry.update(array=key, id=next(k for k in success["properties"] if k.endswith("Id")))
    return result


if __name__ == "__main__":
    data = extract(*(json.loads(Path(p).read_text(encoding="utf-8")) for p in sys.argv[1:]))
    output = Path(__file__).resolve().parents[1] / "tests" / "amazon_contracts.json"
    output.write_text("{\n" + ",\n".join(
        "  " + json.dumps(k) + ": " + json.dumps(v, sort_keys=True) for k, v in data.items()) + "\n}\n", encoding="utf8")
