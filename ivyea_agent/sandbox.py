"""命令沙箱（Linux，bubblewrap）。

里面看得到的只有：系统自带的程序和库、工作目录。看不到家目录、其他项目、agent 和
IvyeaOps 的数据、/run 下的套接字；环境变量清空；默认没有网络。工作目录里的凭据文件
会被盖成空文件。

用在三处：只读档下跑命令（工作目录只读）、程序化调用、可写子 agent（工作目录是克隆）。
`command_sandbox` 设置还可以让平时的命令也进沙箱：off（默认）/ workspace（可写工作
目录、有网络）/ strict（可写工作目录、无网络）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from . import config, policy

_RO_DIRS = ("/usr", "/lib", "/lib64", "/lib32", "/bin", "/sbin", "/opt")
_ETC = ("/etc/alternatives", "/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/localtime",
        "/etc/passwd", "/etc/group", "/etc/nsswitch.conf", "/etc/ssl", "/etc/pki", "/etc/ca-certificates",
        "/etc/crypto-policies", "/etc/java", "/etc/mime.types")
_ETC_NET = ("/etc/resolv.conf", "/etc/hosts", "/etc/services", "/etc/protocols")
_WALK_MAX = 300_000

#: 启动 bwrap 用的环境。必须是空的：bwrap 是沙箱里的 1 号进程，它的环境里面读得到。
CLEAN_ENV = {"PATH": "/usr/local/bin:/usr/bin:/bin"}


def base_args(*, network: bool = False) -> list[str]:
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
           "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/tmp/home",
           "--setenv", "HOME", "/tmp/home", "--setenv", "TMPDIR", "/tmp", "--setenv", "LANG", "C.UTF-8",
           "--setenv", "PYTHONIOENCODING", "utf-8", "--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
    if network:
        cmd.append("--share-net")
    path = ["/usr/local/bin", "/usr/bin", "/bin", "/usr/local/sbin", "/usr/sbin"]
    for d in (*_RO_DIRS, *_ETC, *(_ETC_NET if network else ())):
        if os.path.islink(d) and d in _RO_DIRS:
            cmd += ["--symlink", os.readlink(d), d]
        elif os.path.exists(d):
            cmd += ["--ro-bind", os.path.realpath(d), d]
    # 解释器不在 /usr 下（venv、uv、pyenv）时把它那棵树也挂进去
    for prefix in dict.fromkeys((sys.prefix, sys.base_prefix, os.path.dirname(os.path.dirname(
            os.path.realpath(sys.executable))))):
        if prefix and not prefix.startswith("/usr") and os.path.isdir(prefix):
            cmd += ["--ro-bind", prefix, prefix]
            path.insert(0, os.path.join(prefix, "bin"))
    return cmd + ["--setenv", "PATH", ":".join(dict.fromkeys(path))]


@lru_cache(maxsize=1)
def available() -> bool:
    """bwrap 装了不等于能用（容器里常常禁了 user namespace），真跑一下才算。"""
    if not sys.platform.startswith("linux") or not shutil.which("bwrap"):
        return False
    try:
        p = subprocess.run([*base_args(), sys.executable, "-I", "-c", "print(1)"], capture_output=True,
                           timeout=15, env={"PATH": "/usr/bin:/bin"}, check=False)
        return p.returncode == 0 and p.stdout.strip() == b"1"
    except (OSError, subprocess.SubprocessError):
        return False


def workspace_ok(ws: str) -> bool:
    """家目录、根目录、系统目录、凭据目录本身不挂 —— 挂了等于没有沙箱。"""
    if not ws or not os.path.isdir(ws):
        return False
    p = Path(ws).resolve()
    home, ivyea = Path.home().resolve(), config.IVYEA_DIR.resolve()
    if p == p.parent or p in (home, ivyea, home / ".ssh") or p in home.parents or p in ivyea.parents:
        # /tmp 下的 IVYEA_HOME（测试、便携安装）不该把整个 /tmp 的子目录都判成不可用，
        # 但 ivyea 的祖先目录一律不挂
        return False
    if ivyea in p.parents:
        return p.parts[: len(ivyea.parts) + 1] == (ivyea / "worktrees").parts
    # 两种写法都看：macOS 上 /etc 会被 resolve 成 /private/etc
    names = {os.path.abspath(ws), str(p), str(p).replace("/private/", "/", 1) if str(p).startswith("/private/") else str(p)}
    return not any(n == d or n.startswith(d + "/")
                   for n in names for d in ("/etc", "/proc", "/sys", "/dev", "/run", "/boot"))


def masks(ws: Path, dst: str = "") -> "list[str] | None":
    """工作目录（各级子目录）里的凭据文件：盖成空文件。dst：挂到沙箱里的哪个位置。

    文件多到扫不完、或有子目录列不出来时返回 None = **别挂这个目录**。扫一半就挂上去，等于没盖。
    """
    out, seen = [], 0
    errors: list[OSError] = []           # 列不出来的子目录里照样可能有能直接打开的凭据
    for root, _, files in os.walk(ws, onerror=errors.append):
        seen += len(files)
        if seen > _WALK_MAX:
            return None
        for f in files:
            p = os.path.join(root, f)
            # 先按文件名粗筛：完整判断要 resolve，几十万个文件逐个做太慢
            if policy.maybe_secret_name(f) and policy.is_secret_path(p) and not os.path.islink(p):
                out += ["--ro-bind", "/dev/null", os.path.join(dst, os.path.relpath(p, ws)) if dst else p]
    return None if errors else out


def wrap(workspace: str, *, writable: bool = False, network: bool = False, at: str = "") -> list[str]:
    """返回放在命令前面的前缀。workspace 不合适时不挂，工作目录落在 /tmp。"""
    cmd = base_args(network=network)
    hidden = masks(Path(workspace).resolve(), at) if workspace_ok(workspace) else None
    if hidden is not None:
        src = str(Path(workspace).resolve())
        dst = at or src
        cmd += ["--bind" if writable else "--ro-bind", src, dst]
        cmd += hidden
        if writable and os.path.isdir(os.path.join(src, ".git", "hooks")):
            # 钩子会在**沙箱外**被 git 执行，所以不许在里面改
            cmd += ["--ro-bind", os.path.join(src, ".git", "hooks"), os.path.join(dst, ".git", "hooks")]
        cmd += ["--chdir", dst]
    else:
        cmd += ["--chdir", "/tmp"]
    return cmd


def mode_for(ctx) -> str:
    """这一轮的命令该怎么跑：'' 不进沙箱 / readonly / strict / workspace。"""
    forced = str(getattr(ctx, "sandbox", "") or "")
    if forced:
        return forced
    if getattr(ctx, "plan_mode", False):
        return "readonly"
    val = str(config.get_setting("command_sandbox", "off") or "off").strip().lower()
    return val if val in ("workspace", "strict") else ""


def prefix_for(mode: str, workspace: str) -> list[str]:
    return wrap(workspace, writable=mode in ("strict", "workspace"), network=mode == "workspace")


NOTE = {"readonly": "[沙箱：工作目录只读、无网络]", "strict": "[沙箱：只能写工作目录、无网络]",
        "workspace": "[沙箱：只能写工作目录]"}
