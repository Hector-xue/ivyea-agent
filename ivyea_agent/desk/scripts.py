"""本机剧本库。只保存声明式控件动作。录制、修复都先落为草稿，确认后才会成为重放版本。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

from . import tree
from .commands import Command
from .runner import Stopped

_SCHEMA = 1
_VAR = re.compile(r"\bB0[A-Z0-9]{8}\b|(?<![A-Za-z0-9])\d+(?:\.\d+)?(?![A-Za-z0-9])|[“\"]([^\"”\n]{1,140})[”\"]", re.I)
_ACTIONS = {"click", "type", "select", "toggle", "expand", "collapse", "scroll", "read", "wait", "key"}


def pattern(goal):
    """参数只替换到数据，不参与动词解析。引号内的词组、数字和 ASIN 可变。"""
    values = {}
    def sub(match):
        whole = match.group()
        if match.group(1) is not None:
            kind = "词"
        elif whole.upper().startswith("B0"):
            kind = "ASIN"
        else:
            kind = "数值"
        key = "{{" + kind + str(len(values) + 1) + "}}"
        values[key] = match.group(1) or whole
        return key
    if "{{" in goal:
        return goal, {}
    return _VAR.sub(sub, goal), values


def _key(app, goal):
    return hashlib.sha256((app + "\n" + goal).encode()).hexdigest()[:16]


def _template(value, variables):
    for k, v in variables.items():
        if value == v:
            return k
    return value


def _render(value, variables):
    return variables.get(value, value)


def _lookup(session, name, role):
    matches = []
    for i, ref in session.refs.items():
        e = tree.find(session.root, ref)
        if e and (e.name, e.role) == (name, role) and not e.password and e.enabled:
            matches.append(i)
    return matches[0] if len(matches) == 1 else None


def _validate(doc):
    if doc.get("schema") != _SCHEMA or not isinstance(doc.get("steps"), list) or not doc["steps"]:
        raise ValueError("剧本版本或步骤不受支持")
    for s in doc["steps"]:
        if not isinstance(s, dict) or s.get("verb") not in _ACTIONS:
            raise ValueError("剧本含有不允许的动作")
        for key in ("name", "role", "value", "expect"):
            v = s.get(key, "")
            if not isinstance(v, str) or len(v) > 4096 or any(ord(c) < 32 for c in v):
                raise ValueError("剧本控件参数不合法")
        if s["verb"] in ("type", "select", "wait", "key") and not s.get("value"):
            raise ValueError("剧本缺少参数")


class Library:
    def __init__(self, folder=None):
        from .. import config
        self.folder = Path(folder or config.IVYEA_DIR / "desk-scripts")

    def _path(self, key):
        if not re.fullmatch(r"[a-f0-9]{16}", key):
            raise ValueError("无效剧本编号")
        return self.folder / (key + ".json")

    def _read(self, key):
        file = self._path(key)
        if not file.exists():
            return {}
        doc = json.loads(file.read_text("utf-8"))
        if doc.get("id") != key or doc.get("schema") != _SCHEMA:
            raise ValueError("剧本格式不匹配，请在本机检查")
        return doc

    def _save(self, doc):
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self._path(doc["id"])
        with tempfile.NamedTemporaryFile(mode="w", dir=self.folder, encoding="utf-8", delete=False) as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        os.replace(f.name, path)

    @staticmethod
    def summary(doc):
        return {"id": doc["id"], "app": doc["app"], "goal": doc["goal"], "active": doc["active"],
                "versions": len(doc["versions"]), "runs": doc["runs"], "success": doc["success"],
                "avg_ms": round(doc["ms"] / doc["runs"]) if doc["runs"] else None}

    def manage(self, key=None, revision=None, approve=False):
        if not key:
            return [self.summary(self._read(f.stem)) for f in sorted(self.folder.glob("*.json"))]
        doc = self._read(key)
        if not doc:
            raise ValueError("未找到剧本")
        if revision is not None or approve:
            new = revision if revision is not None else len(doc["versions"])
            if not 1 <= new <= len(doc["versions"]):
                raise ValueError("没有这个版本")
            _validate(doc["versions"][new - 1])
            doc["active"] = new
            self._save(doc)
        return doc

    def record(self, session, goal):
        label, variables = pattern(goal)
        key = _key(session.app, label)
        doc = self._read(key) or {"schema": _SCHEMA, "id": key, "app": session.app, "goal": label,
                                  "active": 0, "versions": [], "runs": 0, "success": 0, "ms": 0}
        steps = []
        for entry in session.trace:
            # 绝不记录树、页面差分或模型回答。页面状态用下一控件或手工填写的 expect 核验。
            step = {k: entry[k] for k in ("verb", "name", "role", "value")}
            for attr in ("value", "name"):
                step[attr] = _template(step[attr], variables)
            if step["verb"] in ("type", "select") and not step["value"].startswith("{{") and variables:
                # 未能参数化的字段（如地址、标题）不能原样用于别的商品。
                return {"record_note": "存在未参数化输入，未保存为通用剧本"}
            step["expect"] = ""
            steps.append(step)
        if not steps:
            return {}
        version = {"schema": _SCHEMA, "steps": steps, "recorded_at": int(time.time())}
        _validate(version)
        if not doc["versions"] or doc["versions"][-1]["steps"] != steps:
            doc["versions"].append(version)
            self._save(doc)
        return {"draft_script": key, "revision": len(doc["versions"])}

    def replay(self, session, goal):
        label, variables = pattern(goal)
        doc = self._read(_key(session.app, label))
        if not doc or not doc["active"] or (doc["app"], doc["goal"]) != (session.app, label):
            return None
        version = doc["versions"][doc["active"] - 1]
        _validate(version)
        ok = False
        try:
            for step in version["steps"]:
                target = None
                if step["verb"] not in ("key", "read", "wait"):
                    name = _render(step["name"], variables)
                    target = _lookup(session, name, step["role"])
                    if target is None:
                        session.hooks.report({"kind": "repair", "note": "控件消失或不唯一，保留已做步骤并从当前页面重新规划"})
                        return None
                cmd = Command(step["verb"], target=target, value=_render(step["value"], variables))
                result = session.execute(cmd)
                if result:
                    return {"source": "剧本", "summary": result}
                expect = _render(step.get("expect", ""), variables)
                if expect and expect not in session.text.partition("\n")[2]:
                    if session.acted:
                        raise Stopped("上一步执行后未出现预期文字，请人工核对，避免重复操作")
                    return None
            ok = True
            return {"source": "剧本", "summary": "剧本步骤已执行，请核对当前页面", "controls": session.text,
                    "script_id": doc["id"], "revision": doc["active"]}
        finally:
            if session.mode != "dry":
                doc["runs"] += 1
                doc["success"] += int(ok)
                doc["ms"] += session.stats()["elapsed_ms"]
                self._save(doc)
