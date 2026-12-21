"""本机剧本库。只保存声明式控件动作。录制、修复都先落为草稿，确认后才会成为重放版本。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from . import gate, tree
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
    if (not isinstance(doc, dict) or doc.get("schema") != _SCHEMA or not isinstance(doc.get("steps"), list)
            or not 1 <= len(doc["steps"]) <= 200):
        raise ValueError("剧本版本或步骤不受支持")
    for s in doc["steps"]:
        if (not isinstance(s, dict) or not isinstance(s.get("verb"), str) or s["verb"] not in _ACTIONS
                or not {"name", "role", "value"} <= s.keys() or set(s) - {"verb", "name", "role", "value", "expect"}):
            raise ValueError("剧本含有不允许的动作")
        for key in ("name", "role", "value", "expect"):
            v = s.get(key, "")
            if not isinstance(v, str) or len(v) > 4096 or any(ord(c) < 32 for c in v):
                raise ValueError("剧本控件参数不合法")
        if s["verb"] in ("type", "select", "wait", "key") and not s.get("value"):
            raise ValueError("剧本缺少参数")
        if s["verb"] == "key" and s["value"].lower() not in gate.ALLOWED_KEYS:
            raise ValueError("快捷键不在允许范围内")
        if s["verb"] == "scroll" and s["value"] not in ("up", "down"):
            raise ValueError("滚动只能向上或向下")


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
        if (not isinstance(doc, dict) or doc.get("id") != key or doc.get("schema") != _SCHEMA
                or not isinstance(doc.get("app"), str) or not isinstance(doc.get("goal"), str)
                or _key(doc["app"], doc["goal"]) != key or not isinstance(doc.get("versions"), list)
                or not doc["versions"] or type(doc.get("active")) is not int
                or not 0 <= doc["active"] <= len(doc["versions"])
                or any(type(doc.get(k)) is not int or doc[k] < 0 for k in ("runs", "success"))
                or doc["success"] > doc["runs"] or type(doc.get("ms")) not in (int, float)
                or not 0 <= doc["ms"] < float("inf")):
            raise ValueError("剧本格式或版本号不匹配，请在本机检查")
        return doc

    @contextmanager
    def _writing(self):
        # 同一台电脑可能同时运行快捷栏、MCP、节点与命令行。只锁本机文件更新，绝不跨桌面操作等待。
        from ..memory_lock import _flock
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _flock(str(self.folder / ".write.lock"), 3) as locked:
            if not locked:
                raise ValueError("本机剧本库忙，请稍后核对")
            yield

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
                "avg_ms": round(doc["ms"] / doc["runs"]) if doc["runs"] else None,
                "last_ok": doc.get("last_ok"),
                "success_pct": round(100 * doc["success"] / doc["runs"], 1) if doc["runs"] else None}

    def inventory(self):
        for file in sorted(self.folder.glob("*.json")):
            try:
                doc = self._read(file.stem)
                _validate(doc["versions"][-1])
                if doc["active"]:
                    _validate(doc["versions"][doc["active"] - 1])
                yield self.summary(doc)
            except (OSError, TypeError, KeyError, ValueError, IndexError, AttributeError, RecursionError, OverflowError):
                yield {"id": file.stem, "invalid": True}

    def health(self):
        """仅共享数量。剧本标题、参数、控件和正文留在本机。不打开网站探测。"""
        stats = {"active": 0, "pending": 0, "invalid": 0, "failed": 0}
        for row in self.inventory():
            if row.get("invalid"):
                stats["invalid"] += 1
                continue
            stats["active"] += int(bool(row["active"]))
            stats["pending"] += int(row["active"] != row["versions"])
            stats["failed"] += int(row["last_ok"] is False)
        return stats

    def manage(self, key=None, revision=None, approve=False, steps=None):
        if not key:
            if revision is not None or approve or steps is not None:
                raise ValueError("请用 --script 选择要操作的剧本")
            return list(self.inventory())
        if sum([revision is not None, bool(approve), steps is not None]) > 1:
            raise ValueError("保存草稿、批准与回退请分开操作")
        with self._writing():
            doc = self._read(key)
            if not doc:
                raise ValueError("未找到剧本")
            if steps is not None:
                self._append(doc, steps)
                return self.summary(doc)
            if revision is not None or approve:
                new = revision if revision is not None else len(doc["versions"])
                if type(new) is not int or not 1 <= new <= len(doc["versions"]):
                    raise ValueError("没有这个版本")
                _validate(doc["versions"][new - 1])
                doc["active"] = new
                self._save(doc)
            return doc

    def _append(self, doc, steps):
        version = {"schema": _SCHEMA, "steps": steps, "recorded_at": int(time.time())}
        _validate(version)
        if not doc["versions"] or doc["versions"][-1].get("steps") != steps:
            doc["versions"].append(version)
            self._save(doc)

    def record(self, session, goal):
        label, variables = pattern(goal)
        key = _key(session.app, label)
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
        with self._writing():
            doc = self._read(key) or {"schema": _SCHEMA, "id": key, "app": session.app, "goal": label,
                                      "active": 0, "versions": [], "runs": 0, "success": 0, "ms": 0}
            self._append(doc, steps)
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
                    ok = True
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
                # 避免把重放期间刚核准的版本覆盖回旧版本。
                with self._writing():
                    current = self._read(doc["id"])
                    if current:
                        current["last_ok"] = ok
                        current["runs"] += 1
                        current["success"] += int(ok)
                        current["ms"] += session.stats()["elapsed_ms"]
                        self._save(current)
