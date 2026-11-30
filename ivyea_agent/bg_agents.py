"""后台子 agent：派出去就回来继续干别的，跑完自动把结论送回主线。

* ``background=true`` 立即返回编号；跑完在下一个步边界作为一条消息插进主线。
* 主线想收尾时如果还有没回来的，会等它们（受停止按钮和超时约束）—— 派出去的活
  不能因为主线先答完就丢了。
* ``continue_id`` 在同一个子 agent 的上下文里接着问，不用从头再查一遍。
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable

MAX_RUNNING = 6
WAIT_MAX = 15 * 60
_KEEP = 60

_lock = threading.Lock()


@dataclass
class Job:
    id: str
    session: str
    role: str
    task: str
    messages: list = field(default_factory=list)
    ctx: Any = None
    model: str = ""
    done: threading.Event = field(default_factory=threading.Event)
    result: str = ""
    error: str = ""
    background: bool = False
    origin: str = ""          # 可写子 agent：真仓库的工作目录
    clone: str = ""           # 可写子 agent：它的独立克隆
    delivered: bool = False
    stop: bool = False
    started: float = field(default_factory=time.time)


_jobs: "OrderedDict[str, Job]" = OrderedDict()
_seq = [0]


def create(session: str, role: str, task: str, background: bool) -> Job:
    with _lock:
        _seq[0] += 1
        job = Job(f"agent-{_seq[0]}", session, role, task, background=background)
        _jobs[job.id] = job
        done = [k for k, j in _jobs.items() if j.done.is_set() and (j.delivered or not j.background)]
        for k in done[: max(0, len(_jobs) - _KEEP)]:
            _jobs.pop(k, None)
        return job


def get(job_id: str, session: str) -> Job | None:
    with _lock:
        j = _jobs.get((job_id or "").strip())
        return j if j and j.session == session else None


def running(session: str) -> list[Job]:
    with _lock:
        return [j for j in _jobs.values() if j.session == session and j.background and not j.done.is_set()]


def spawn(job: Job, fn: Callable[[], str]) -> None:
    def _run() -> None:
        try:
            job.result = fn()
        except KeyboardInterrupt:
            job.error = "已停止"
        except Exception as e:  # noqa: BLE001 —— 子 agent 炸了要告诉主线，不能静默消失
            job.error = f"{type(e).__name__}: {e}"
        finally:
            job.done.set()
    threading.Thread(target=_run, name=f"ivyea-{job.id}", daemon=True).start()


def text(job: Job) -> str:
    head = f"【子 agent {job.id} · {job.role}】任务：{job.task[:120]}\n"
    if not job.done.is_set():
        return head + f"还在跑（{int(time.time() - job.started)} 秒）。"
    return head + (f"执行出错：{job.error}" if job.error else (job.result or "（无结论）"))


def collect(session: str) -> list[str]:
    """取走这条会话里跑完、还没送回主线的结论。"""
    out = []
    with _lock:
        for j in _jobs.values():
            if j.session == session and j.background and j.done.is_set() and not j.delivered:
                j.delivered = True
                out.append(j)
    return [text(j) for j in out]


def wait_any(session: str, cancelled: Callable[[], bool], limit: float = WAIT_MAX) -> bool:
    """主线要收尾了：等到至少一个跑完。没有在跑的立刻返回 False。"""
    deadline = time.time() + limit
    while running(session):
        if cancelled():
            stop_all(session)
            raise KeyboardInterrupt
        if any(j.done.wait(0.3) for j in running(session)[:1]) or _has_undelivered(session):
            return True
        if time.time() >= deadline:
            stop_all(session)
            return False
    return _has_undelivered(session)


def _has_undelivered(session: str) -> bool:
    with _lock:
        return any(j.session == session and j.background and j.done.is_set() and not j.delivered
                   for j in _jobs.values())


def stop_all(session: str) -> None:
    for j in running(session):
        j.stop = True
