"""可写子 agent：在独立克隆里改代码、跑命令，交回一份补丁，由主线审批后才合进真仓库。

* 用 ``git clone --shared`` 另开一份，**真仓库的工作区和 .git 一个字节都不动**。未提交的
  改动也带过去，它看到的就是你眼前的代码。
* 里面的写和命令不弹审批（影响不到外面）；命令一律进沙箱、没有网络。没有沙箱就不给跑命令。
* 合并走 ``apply_agent_changes``：校验能干净应用 → 给完整 diff → 你批准 → 落盘并记检查点。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from . import config

MAX_PATCH = 2 * 1024 * 1024
_KEEP_DAYS = 3

TOOLS = frozenset({"read_file", "list_dir", "grep", "glob", "code_search", "code_symbols", "code_impact",
                   "write_file", "edit_file", "run_command", "run_python", "todo_write", "web_search", "web_fetch",
                   "knowledge_search"})

SYSTEM = ("你是编码子 agent，在一份**独立克隆**的代码里干活，改坏了不影响任何人，所以直接动手、不用请示。"
          "先 grep / read_file 看清楚再改；改完一定用 run_command 跑相关测试或最小可执行场景"
          "（沙箱里没有网络，装不了依赖）。只做交给你的事，不顺手重构。不要 git commit，也不要再派子 agent。\n"
          "最后用几行说清：改了哪些文件、为什么、跑了什么验证、结果如何、还有什么没把握。")


def _git(args: list[str], cwd: str | Path, timeout: float = 120.0, data: bytes | None = None):
    # 不吃用户的全局 git 配置和钩子：克隆里不该触发任何外部程序
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(config.IVYEA_DIR / "worktrees"),
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8"}
    if os.name == "nt":
        env.update({k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "TEMP", "TMP", "PATHEXT")})
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
                           "-c", "safe.directory=*", *args], cwd=str(cwd), env=env, input=data,
                          capture_output=True, timeout=timeout, check=False)


def _prune(base: Path) -> None:
    for d in base.glob("agent-*"):
        try:
            if time.time() - d.stat().st_mtime > _KEEP_DAYS * 86400:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def repo_root(workspace: str) -> str:
    if not workspace or not os.path.isdir(workspace) or not shutil.which("git"):
        return ""
    r = _git(["rev-parse", "--show-toplevel"], workspace, 20)
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else ""


def clone(workspace: str, job_id: str) -> tuple[str, str]:
    """(克隆目录, 错误)。"""
    root = repo_root(workspace)
    if not root:
        return "", "工作目录不是 git 仓库，没法开独立克隆。请先给工作区绑一个 git 仓库。"
    if _git(["rev-parse", "HEAD"], root, 20).returncode != 0:
        return "", "仓库还没有任何提交，没法开独立克隆。"
    base = config.IVYEA_DIR / "worktrees"
    base.mkdir(parents=True, exist_ok=True)
    _prune(base)
    dst = base / f"{job_id}-{int(time.time() * 1000):x}"
    r = _git(["clone", "--quiet", "--shared", "--no-tags", root, str(dst)], base, 300)
    if r.returncode != 0:
        return "", "克隆失败：" + r.stderr.decode("utf-8", "replace")[:300]
    # 未提交的改动也带过去
    diff = _git(["diff", "--binary", "HEAD"], root, 120)
    if diff.stdout:
        if len(diff.stdout) > 50 * 1024 * 1024:
            shutil.rmtree(dst, ignore_errors=True)
            return "", "未提交的改动超过 50MB，先提交一部分再派。"
        a = _git(["apply", "--binary", "--whitespace=nowarn"], dst, 120, diff.stdout)
        if a.returncode != 0:
            shutil.rmtree(dst, ignore_errors=True)
            return "", "带不过去未提交的改动：" + a.stderr.decode("utf-8", "replace")[:300]
    from . import policy
    others = _git(["ls-files", "--others", "--exclude-standard", "-z"], root, 60).stdout.split(b"\0")
    total = 0
    for raw in others[:2000]:
        if not raw:
            continue
        rel = raw.decode("utf-8", "surrogateescape")
        src = Path(root) / rel
        if src.is_symlink() or not src.is_file() or policy.is_secret_path(src):
            continue
        total += src.stat().st_size
        if total > 100 * 1024 * 1024:
            break
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst / rel)
    # 把"现在这个样子"定成基线，之后的差异就只剩子 agent 自己改的
    _git(["add", "-A"], dst, 120)
    c = _git(["-c", "user.name=ivyea", "-c", "user.email=ivyea@localhost", "commit", "-q", "--allow-empty",
              "--no-verify", "-m", "base"], dst, 120)
    if c.returncode != 0:
        shutil.rmtree(dst, ignore_errors=True)
        return "", "建基线失败：" + c.stderr.decode("utf-8", "replace")[:300]
    _git(["tag", "-f", "ivyea-base"], dst, 20)
    return str(dst), ""


def patch_of(dst: str) -> bytes:
    _git(["add", "-A"], dst, 120)
    return _git(["diff", "--binary", "--cached", "ivyea-base"], dst, 120).stdout


def files_of(patch: bytes) -> list[str]:
    out = []
    for ln in patch.decode("utf-8", "replace").splitlines():
        m = re.match(r"^diff --git a/(.+) b/(.+)$", ln)
        if m:
            out += [m.group(1), m.group(2)]
    return list(dict.fromkeys(out))


def summary(dst: str) -> str:
    patch = patch_of(dst)
    if not patch:
        return "（没有改动任何文件）"
    stat = _git(["diff", "--stat", "--cached", "ivyea-base"], dst, 60).stdout.decode("utf-8", "replace").strip()
    return f"改动：\n{stat}"


def apply(args: dict[str, Any], ctx: Any) -> str:
    """把一个可写子 agent 的改动合进真仓库（审批）。"""
    from . import bg_agents, checkpoints, policy, security, tools_general
    job = bg_agents.get(str(args.get("agent_id") or ""), getattr(ctx, "session_id", "") or "")
    if job is None or not job.clone:
        return "没有这个可写子 agent。"
    if not job.done.is_set():
        return f"{job.id} 还没跑完。"
    root = repo_root(job.origin)
    if not root:
        return "原来的仓库不在了。"
    patch = patch_of(job.clone)
    if not patch:
        return f"{job.id} 没有改动任何文件。"
    if len(patch) > MAX_PATCH:
        return "改动超过 2MB，不自动合并。"
    paths = [str((Path(root) / f).resolve()) for f in files_of(patch)]
    for f, full in zip(files_of(patch), paths):
        inside = Path(full) == Path(root).resolve() or Path(root).resolve() in Path(full).parents
        if not inside or f.split("/")[0] == ".git":
            return f"拒绝合并：补丁要写到仓库外面（{f}）。"
        ok, msg = policy.check_path(full, "write")
        if not ok:
            return msg
    chk = _git(["apply", "--check", "--binary", "--whitespace=nowarn"], root, 120, patch)
    if chk.returncode != 0:
        return ("没法干净地合并：仓库在这期间又变了。\n" + chk.stderr.decode("utf-8", "replace")[:600]
                + "\n可以重新派一个子 agent 在最新代码上再做。")
    text = security.redact_text(patch.decode("utf-8", "replace"))
    preview = f"合并 {job.id} 的改动到 {root}：\n" + summary(job.clone) + "\n\n" + text[:12000]
    ok, msg = tools_general._gate(ctx, "code_apply_patch", preview, detail={"paths": paths})
    if not ok:
        return msg
    for p in paths:
        checkpoints.capture(ctx, p)
    res = _git(["apply", "--binary", "--whitespace=nowarn"], root, 120, patch)
    if res.returncode != 0:
        return "合并失败：" + res.stderr.decode("utf-8", "replace")[:600]
    for p in paths:
        checkpoints.committed(ctx, p)
        ctx.file_changes.append({"path": p, "action": "edit", "diff": "", "scope": "file"})
    return f"已合并 {len(paths)} 个文件到 {root}：\n" + "\n".join(files_of(patch)[:60])


APPLY_SCHEMA: dict[str, Any] = {"type": "function", "function": {
    "name": "apply_agent_changes",
    "description": "把编码子 agent（role=coder）在独立克隆里做的改动合进真仓库。会给用户看完整 diff 并审批。"
                   "合并前先看它的结论：没跑验证、或有没把握的地方，先 continue_id 让它补上。",
    "parameters": {"type": "object", "properties": {
        "agent_id": {"type": "string", "description": "子 agent 编号，如 agent-3"}}, "required": ["agent_id"]}}}
