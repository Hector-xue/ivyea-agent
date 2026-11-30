"""结构化输出：要求最终答案是符合 JSON Schema 的对象。自动化环节要拿结果接着跑，不能靠正则抠。"""
from __future__ import annotations

import json
import re
from typing import Any

from .providers import LLMError


def validate(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """够用的 JSON Schema 子集：type / enum / const / required / properties /
    additionalProperties=false / items / minItems / maxItems / minimum / maximum / anyOf。"""
    if not isinstance(schema, dict):
        return []
    errs: list[str] = []
    if isinstance(schema.get("anyOf"), list):
        if not any(not validate(value, s, path) for s in schema["anyOf"]):
            errs.append(f"{path} 不符合任何一个可选结构")
    if "const" in schema and value != schema["const"]:
        errs.append(f"{path} 应为 {schema['const']!r}")
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        errs.append(f"{path} 应为 {schema['enum']} 之一")
    types = schema.get("type")
    if types:
        kinds = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
        ok = False
        for t in types if isinstance(types, list) else [types]:
            if t == "number":
                ok = ok or (isinstance(value, (int, float)) and not isinstance(value, bool))
            elif t == "integer":
                ok = ok or (isinstance(value, int) and not isinstance(value, bool))
            elif t in kinds:
                ok = ok or isinstance(value, kinds[t])
            else:
                ok = True
        if not ok:
            return [*errs, f"{path} 类型应为 {types}"]
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        errs += [f"{path}.{k} 缺失" for k in schema.get("required") or [] if k not in value]
        for k, v in value.items():
            if k in props:
                errs += validate(v, props[k], f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errs.append(f"{path}.{k} 是多余字段")
    if isinstance(value, list):
        if isinstance(schema.get("minItems"), int) and len(value) < schema["minItems"]:
            errs.append(f"{path} 至少 {schema['minItems']} 项")
        if isinstance(schema.get("maxItems"), int) and len(value) > schema["maxItems"]:
            errs.append(f"{path} 最多 {schema['maxItems']} 项")
        for i, v in enumerate(value):
            errs += validate(v, schema.get("items") or {}, f"{path}[{i}]")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(schema.get("minimum"), (int, float)) and value < schema["minimum"]:
            errs.append(f"{path} 不能小于 {schema['minimum']}")
        if isinstance(schema.get("maximum"), (int, float)) and value > schema["maximum"]:
            errs.append(f"{path} 不能大于 {schema['maximum']}")
    return errs


def parse(text: str) -> Any:
    """从回答里取 JSON：整段、代码块、或第一个完整的对象/数组。"""
    t = (text or "").strip()
    cands = [t, *re.findall(r"```(?:json)?\s*(.*?)```", t, re.S)]
    for c in cands:
        try:
            return json.loads(c)
        except ValueError:
            continue
    dec = json.JSONDecoder()
    for m in re.finditer(r"[\[{]", t):
        try:
            return dec.raw_decode(t[m.start():])[0]
        except ValueError:
            continue
    raise ValueError("回答里没有合法的 JSON")


def instruction(schema: dict[str, Any]) -> str:
    return ("\n\n[输出格式] 最终回答**只输出一个 JSON**，不要解释、不要代码块，必须符合这个 JSON Schema：\n"
            + json.dumps(schema, ensure_ascii=False))


def coerce(text: str, schema: dict[str, Any], provider: Any, retries: int = 2) -> dict[str, Any]:
    """返回 {ok, value | errors}。不合格就让模型只改格式重出，最多 retries 次。"""
    errors: list[str] = []
    for attempt in range(retries + 1):
        try:
            value = parse(text)
            errors = validate(value, schema)
            if not errors:
                return {"ok": True, "value": value, "attempts": attempt + 1}
        except ValueError as e:
            errors = [str(e)]
        if attempt == retries or provider is None:
            break
        try:
            text = provider.complete(
                "你把给定内容整理成符合 JSON Schema 的 JSON。只输出 JSON。内容里没有的信息用 null，不许编造。",
                f"JSON Schema：\n{json.dumps(schema, ensure_ascii=False)}\n\n上一版的问题：{'；'.join(errors[:8])}"
                f"\n\n内容：\n{text[:60000]}", json_mode=True, temperature=0.0, timeout=120.0)
        except LLMError as e:
            errors.append(str(e))
            break
    return {"ok": False, "errors": errors[:20]}
