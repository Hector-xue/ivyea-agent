"""按轮回退：对话回到某一轮之前，这之后工具改过的文件也恢复原样。

每轮第一次改某个文件之前，把它当时的样子存一份。回退时从后往前恢复；文件在那之后又被
别人（用户自己、别的程序）改过的，**不覆盖**，列成冲突让用户定。

不管的：shell 命令改的文件（没法知道它会改谁）、工作台里的数据（那边有自己的撤销/工单回滚）。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from . import config, sessions

_MAX_FILE = 20 * 1024 * 1024
_KEEP_TURNS = 60
_lock = threading.RLock()


def _root(sid: str) -> Path:
    return config.IVYEA_DIR / "checkpoints" / sid


def _sha(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return ""


def _load(d: Path) -> dict[str, Any]:
    try:
        data = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: Path, data: dict[str, Any]) -> None:
    tmp = d / "manifest.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(d / "manifest.json")


def capture(ctx: Any, path: str | Path) -> None:
    """改文件之前调一次。失败绝不能挡住写入本身。"""
    sid, turn = getattr(ctx, "session_id", "") or "", getattr(ctx, "checkpoint_turn", None)
    if not sid or turn is None or not sessions.is_safe_id(sid):
        return
    try:
        with _lock:
            p = Path(path).expanduser().resolve()
            d = _root(sid) / f"{int(turn):06d}"
            d.mkdir(parents=True, exist_ok=True)
            data = _load(d)
            files = data.setdefault("files", {})
            if str(p) in files:
                return
            rec: dict[str, Any] = {"existed": p.is_file(), "blob": "", "after": None}
            if p.is_file():
                if p.stat().st_size > _MAX_FILE:
                    rec["skipped"] = "文件超过 20MB，没有备份"
                else:
                    blob = f"{len(files):04d}.bin"
                    shutil.copyfile(p, d / blob)
                    rec["blob"] = blob
            data.setdefault("ts", time.time())
            files[str(p)] = rec
            _save(d, data)
            _prune(sid)
    except OSError:
        pass


def committed(ctx: Any, path: str | Path) -> None:
    """写完之后记下结果的指纹，回退时据此判断"之后有没有被别人动过"。"""
    sid, turn = getattr(ctx, "session_id", "") or "", getattr(ctx, "checkpoint_turn", None)
    if not sid or turn is None or not sessions.is_safe_id(sid):
        return
    try:
        with _lock:
            p = Path(path).expanduser().resolve()
            d = _root(sid) / f"{int(turn):06d}"
            data = _load(d)
            rec = (data.get("files") or {}).get(str(p))
            if rec is not None:
                rec["after"] = _sha(p)
                _save(d, data)
    except OSError:
        pass


def _turn_dirs(sid: str) -> list[tuple[int, Path]]:
    r = _root(sid)
    if not r.is_dir():
        return []
    return sorted((int(x.name), x) for x in r.iterdir() if x.is_dir() and x.name.isdigit())


def _prune(sid: str) -> None:
    for _, d in _turn_dirs(sid)[:-_KEEP_TURNS]:
        shutil.rmtree(d, ignore_errors=True)


def forget(sid: str) -> None:
    if sessions.is_safe_id(sid):
        shutil.rmtree(_root(sid), ignore_errors=True)


def plan(sid: str, turn: int) -> dict[str, Any]:
    """回到第 turn 轮**之前**会发生什么（不动手）。"""
    with _lock:
        first: dict[str, tuple[Path, dict]] = {}
        last: dict[str, dict] = {}
        for n, d in _turn_dirs(sid):
            if n < turn:
                continue
            for path, rec in (_load(d).get("files") or {}).items():
                first.setdefault(path, (d, rec))       # 最早那份 = 目标状态
                last[path] = rec                       # 最晚那份 = agent 最后写成的样子
        restore, conflicts, skipped = [], [], []
        for path, (_, rec) in first.items():
            p = Path(path)
            if rec.get("skipped"):
                skipped.append({"path": path, "reason": rec["skipped"]})
            # after 为空串 = agent 当时把它删了；这时文件又在了，就是之后有人重新建的
            elif last[path].get("after") is not None and _sha(p) != last[path]["after"]:
                conflicts.append({"path": path, "reason": "这之后又被改过"})
            else:
                restore.append({"path": path, "action": "恢复" if rec.get("existed") else "删除"})
        return {"restore": restore, "conflicts": conflicts, "skipped": skipped, "_first": first}


def rewind(sid: str, turn: int, *, files: bool = True, force: bool = False) -> dict[str, Any]:
    """回到第 turn 轮（从 0 数的真实用户轮）之前。返回恢复了什么、那一轮的原话。"""
    from . import transcript
    with _lock:
        saved = sessions.load(sid)
        if not saved:
            return {"ok": False, "error": "session_not_found", "detail": "没有这条会话"}
        msgs = list(saved.get("messages") or [])
        idx = [i for i, m in enumerate(msgs)
               if m.get("role") == "user" and not transcript.is_injected_user_message(m.get("content"))]
        if not 0 <= turn < len(idx):
            return {"ok": False, "error": "bad_turn", "detail": "没有这一轮"}
        p = plan(sid, turn)
        if files and p["conflicts"] and not force:
            return {"ok": False, "error": "conflict", "detail": "有文件在那之后又被改过，没有回退",
                    "conflicts": p["conflicts"]}
        done, failed = [], []
        if files:
            todo = list(p["restore"]) + (list(p["conflicts"]) if force else [])
            for item in todo:
                d, rec = p["_first"][item["path"]]
                target = Path(item["path"])
                try:
                    if not rec.get("existed"):
                        target.unlink(missing_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(d / rec["blob"], target)
                    done.append(item["path"])
                except OSError as e:
                    failed.append({"path": item["path"], "reason": str(e)})
        prompt = transcript._text_of(transcript._cut_turn_context(msgs[idx[turn]].get("content")))
        dropped = msgs[idx[turn]:]
        calls = {tc.get("id") for m in dropped for tc in (m.get("tool_calls") or [])}
        sessions.truncate(sid, idx[turn], turn, calls)
        if files:
            for n, d in _turn_dirs(sid):
                if n >= turn:
                    shutil.rmtree(d, ignore_errors=True)
        return {"ok": True, "session_id": sid, "turn": turn, "prompt": prompt, "removed_messages": len(dropped),
                "restored": done, "failed": failed, "skipped": p["skipped"]}
