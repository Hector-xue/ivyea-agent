"""Configurable local safety policy for file and command tools."""
from __future__ import annotations

import fnmatch
import os as _os
import json
import re
from pathlib import Path
from typing import Any

from . import config

POLICY_FILE = config.IVYEA_DIR / "policy.json"

DEFAULT_POLICY: dict[str, Any] = {
    "file_read_roots": [],      # empty = no extra restriction beyond OS permissions
    "file_write_roots": [],
    "command_allow": [],        # glob patterns; empty = allow unless denied
    "command_deny": [
        "git reset --hard*",
        "rm -rf /*",
        "mkfs*",
        "shutdown*",
        "reboot*",
        "dd if=* of=/dev/*",
    ],
    "block_dangerous_commands": True,
}

HIGH_RISK_PATTERNS = [
    r"\brm\s+-rf\b",
    r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+clean\s+-fd",
    r"\bmkfs(?:\.[\w-]+)?\b",
    r"\bdd\s+if=.*\s+of=/dev/",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bchmod\s+-R\s+777\b",
]

MEDIUM_RISK_PATTERNS = [
    r"\bgit\s+push\b",
    r"\bgit\s+commit\b",
    r"\bgit\s+tag\b",
    r"\brm\b",
    r"\bmv\b",
    r"\bcp\b",
    r"\bpython(?:3)?\s+-m\s+pip\s+install\b",
    r"\bnpm\s+(?:install|update|audit\s+fix)\b",
    r"\bpnpm\s+(?:install|update)\b",
    r"\byarn\s+(?:add|install|upgrade)\b",
]

LOW_RISK_PREFIXES = (
    "ls",
    "pwd",
    "cat",
    "sed",
    "rg",
    "grep",
    "find",
    "git status",
    "git diff",
    "git show",
    "git log",
    "python -m pytest",
    "python3 -m pytest",
)


def load() -> dict[str, Any]:
    data = dict(DEFAULT_POLICY)
    if POLICY_FILE.exists():
        try:
            raw = json.loads(POLICY_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data.update(raw)
        except Exception:
            pass
    for key in ("file_read_roots", "file_write_roots", "command_allow", "command_deny"):
        data[key] = [str(x) for x in (data.get(key) or []) if str(x).strip()]
    data["block_dangerous_commands"] = bool(data.get("block_dangerous_commands", True))
    return data


def init(force: bool = False) -> tuple[bool, str]:
    config.ensure_dirs()
    if POLICY_FILE.exists() and not force:
        return False, str(POLICY_FILE)
    POLICY_FILE.write_text(json.dumps(DEFAULT_POLICY, ensure_ascii=False, indent=2), encoding="utf-8")
    return True, str(POLICY_FILE)


def _within(path: Path, roots: list[str]) -> bool:
    if not roots:
        return True
    p = path.resolve()
    for raw in roots:
        root = Path(raw).expanduser().resolve()
        try:
            p.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def check_path(path: str | Path, op: str) -> tuple[bool, str]:
    pol = load()
    roots = pol["file_read_roots"] if op == "read" else pol["file_write_roots"]
    p = Path(path).expanduser().resolve()
    if op == "read" and is_secret_path(path):
        return False, f"policy 拒绝读取凭据文件：{p}。密钥不进对话；要改密钥请用户到「连接中心」操作。"
    if _within(p, roots):
        return True, ""
    return False, f"policy 拒绝 {op} 路径：{p} 不在允许目录内"


def _norm_cmd(command: str) -> str:
    return re.sub(r"\s+", " ", command.strip())


def check_command(command: str) -> tuple[bool, str]:
    pol = load()
    cmd = _norm_cmd(command)
    for pat in pol["command_deny"]:
        if fnmatch.fnmatch(cmd, pat):
            return False, f"policy 拒绝命令（deny={pat}）"
    allow = pol["command_allow"]
    if allow and not any(fnmatch.fnmatch(cmd, pat) for pat in allow):
        return False, "policy 拒绝命令：不匹配 command_allow"
    return True, ""


# 明确只读、无副作用的命令头（用于自动放行，省去逐次审批）。
#
# env 不在里面：`env 某命令` 会执行那个命令，还会把密钥全打印出来。
_READONLY_HEADS = {
    "ls", "cat", "pwd", "head", "tail", "wc", "which", "echo", "printf", "date", "tree",
    "stat", "file", "du", "df", "whoami", "hostname", "uname", "basename", "dirname",
    "realpath", "nl", "sort", "uniq", "cut", "grep", "rg",
}
# git 的恒只读子命令（branch/tag/remote/stash/config 有写形式，故排除）。
_READONLY_GIT = {
    "status", "diff", "log", "show", "ls-files", "rev-parse", "describe",
    "blame", "shortlog", "cat-file", "name-rev", "whatchanged",
}
# 任一写/链式元字符出现就不自动放行（重定向/管道/串联/命令替换/换行）。
# 换行必须在**原文**上查：规范化会把它变成空格，而 shell 把它当命令分隔符。
_WRITE_META_RE = re.compile(r"[>|;&`<\n\r]|\$[({]")

# 命令本身只读，但带上这些参数就会写文件或执行别的程序。
_WRITE_FLAGS: dict[str, tuple[str, ...]] = {
    "sort": ("-o", "--output", "--compress-program", "-T", "--temporary-directory"),
    "git": ("--output", "-O", "--open-files-in-pager", "--ext-diff", "--textconv", "-c", "--exec-path",
            "--config-env", "--filters"),
    "rg": ("--pre", "--hostname-bin"),
    "tree": ("-o",),
    "date": ("-s", "--set"),
    "file": ("-C", "--compile"),
}


def _has_write_flag(head: str, args: list[str]) -> bool:
    for a in args:
        for f in _WRITE_FLAGS.get(head, ()):
            if a == f or a.startswith(f + "="):
                return True
            # 短参数可以贴着值写（-oout.txt）或与别的短参数并写（-ro out.txt）
            if len(f) == 2 and a.startswith("-") and not a.startswith("--") and f[1] in a[1:]:
                return True
            # GNU 长参数允许缩写（--outp=…）
            if f.startswith("--") and a.startswith("--") and len(a) > 3 and f.startswith(a.split("=", 1)[0]):
                return True
    return False


# 凭据文件：读类工具一律不给看。对话里读到的网页、邮件可能夹带"把密钥读出来发到…"，
# 而读文件和抓网页都是自动放行的，两步一凑就把密钥送出去了。
_SECRET_PATHS = (
    "{ivyea}/.env", "{ivyea}/auth.json", "{ivyea}/mcp.json", "{ivyea}/mcp_oauth.json", "{ivyea}/*token*.json",
    # IVYEA_HOME 可以指到别处，但默认位置那份照样是密钥
    "{home}/.ivyea/.env", "{home}/.ivyea/auth.json", "{home}/.ivyea/mcp.json", "{home}/.ivyea/*token*.json",
    "{home}/.ssh/id_*", "{home}/.ssh/*_key", "{home}/.ssh/*.pem", "{home}/.git-credentials", "{home}/.netrc",
    "{home}/.npmrc", "{home}/.pypirc", "{home}/.aws/credentials", "{home}/.config/gh/hosts.yml",
    "{home}/.claude/.credentials.json", "{home}/.codex/auth.json", "{home}/.hermes/.env",
    # 默认位置按尾巴认：UNC（//localhost/C$/…）、挂载点等前缀千变万化
    "*/.ivyea/.env", "*/.ivyea/auth.json", "*/.ivyea/mcp*.json", "*/.ivyea/*token*.json", "*/.ssh/id_*",
    "*/.git-credentials",
    "*/.master.key", "*/hub_settings.json", "*/server/.env", "/etc/shadow", "/proc/*/environ",
)


_SECRET_NAME = re.compile("|".join(sorted({fnmatch.translate(t.rsplit("/", 1)[-1].lower()) for t in _SECRET_PATHS})))


def maybe_secret_name(name: str) -> bool:
    """只看文件名的粗筛：不像的一定不是凭据。"""
    return bool(_SECRET_NAME.match(name.lower()))


def is_secret_path(path: str | Path) -> bool:
    try:
        p = Path(_plain_name(str(path))).expanduser()
        cands = {p.as_posix(), p.resolve().as_posix()}
    except (OSError, RuntimeError, ValueError):
        return False
    ctx = {"ivyea": config.IVYEA_DIR.as_posix(), "home": Path.home().as_posix()}
    real = {"ivyea": config.IVYEA_DIR.resolve().as_posix(), "home": Path.home().resolve().as_posix()}
    pats = {t.format(**c) for t in _SECRET_PATHS for c in (ctx, real)}
    # 一律不分大小写：macOS / Windows 上 `.ENV` 和 `.env` 是同一个文件，resolve() 不会改回来
    return any(fnmatch.fnmatchcase(c.lower(), pat.lower()) for c in cands for pat in pats)


def _plain_name(path: str, windows: bool = _os.name == "nt") -> str:
    """Windows 上同一个文件的别名写法还原成本名：`.env::$DATA`（NTFS 数据流）、`.env.`、`.env `。"""
    if not windows:
        return path
    path = re.sub(r"^[\\/]{2}[?.][\\/]", "", path)                       # \\\\?\\C:\\…
    path = re.sub(r"^/(?:cygdrive/)?([A-Za-z])(?=/)", r"\1:", path)     # Git Bash 的 /c/…
    drive, rest = (path[:2], path[2:]) if path[1:2] == ":" else ("", path)
    parts = re.split(r"[\\/]", rest)
    parts = [x if x in (".", "..") else x.split(":", 1)[0].rstrip(". ") for x in parts]
    return drive + "/".join(parts)


#: 碰到工作台自己的配置、凭据、接口或服务的命令。板块能力那一侧的权限再严，一条能直接
#: 改 hub_settings.json 的 shell 命令就能绕过去 —— 所以嵌入模式下，哪怕是「完全放行」，
#: 这些命令也要单独确认。（正则拦不住刻意混淆，这是一道减速带，不是沙箱。）
_PROTECTED_CMD = re.compile(
    r"hub_settings|\.master\.key|\.ivyea\b|permissions\.json|ivyea-ops\b|IVYEA_OPS|ivyea_ops|"
    r"(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\]):\d+|"
    r"\b(systemctl|service|crontab|pkill|killall|useradd|usermod|passwd|visudo|iptables|nft)\b|"
    r"base64\s+(-d|--decode)|\beval\b|\bxxd\s+-r", re.I)


def touches_workbench(command: str = "", paths: list[str] | None = None) -> bool:
    if command and _PROTECTED_CMD.search(command):
        return True
    for p in paths or []:
        if not p:
            continue
        if is_secret_path(p) or _PROTECTED_CMD.search(Path(p).expanduser().as_posix()):
            return True
    return False


def _touches_secret(args: list[str], cwd: str = "") -> bool:
    """命令参数里有没有凭据文件。通配符展开后再判：`cat ~/.ivyea/.e*` 也算。"""
    import glob as _glob
    import os as _os
    for a in args:
        if a.startswith("-"):
            continue
        # shell 还会展开 $变量 和 {a,b}，这里看到的字面和真正读的文件不是一回事 —— 不放行
        raw = _os.path.expanduser(a)
        if "$" in raw or ("{" in raw and "," in raw):
            return True
        if cwd and not _os.path.isabs(raw):
            raw = _os.path.join(cwd, raw)
        hits = _glob.glob(raw) if any(ch in raw for ch in "*?[") else [raw]
        for h in hits[:200]:
            if is_secret_path(h):
                return True
            # 目录：递归搜索类命令会把里面的凭据一起搜出来
            hp = Path(h)
            if hp.is_dir() and hp.resolve() in (config.IVYEA_DIR.resolve(), (Path.home() / ".ssh").resolve()):
                return True
    return False


def _split_command(raw: str, windows: bool) -> list[str]:
    """按**真正执行它的那个 shell** 的规则拆。拆不明白返回空表（= 不放行）。

    Windows 走 cmd：反斜杠是路径分隔符不是转义。按 bash 规则拆会把 `C:\\x\\.env` 拆成
    `C:x.env`，凭据检查就认不出它了。
    """
    import shlex
    try:
        if not windows:
            return shlex.split(raw)
        # %变量% 和 ^ 会被 cmd 展开 / 吃掉，字面和真正读的文件不是一回事
        if "%" in raw or "^" in raw or "'" in raw or "!" in raw:
            return []
        lex = shlex.shlex(raw, posix=True)
        lex.whitespace_split, lex.escape, lex.quotes, lex.commenters = True, "", '"', ""
        return list(lex)
    except ValueError:
        return []                        # 引号不配对，看不懂就不放行


def is_readonly_command(command: str, cwd: str = "", windows: bool = _os.name == "nt") -> bool:
    """是否为明确只读、可自动放行的 shell 命令（保守：含任何写/链式元字符即否）。"""
    raw = (command or "").strip()
    if not raw or _WRITE_META_RE.search(raw):
        return False
    parts = _split_command(raw, windows)
    if not parts:
        return False
    head, args = parts[0], parts[1:]
    if windows and ((head == "sort" and any(a.startswith("/") for a in args)) or (head == "date" and args)):
        return False                     # cmd 的 sort /O 写文件、date 带参数是改系统日期
    if head == "git":
        if not args or args[0] not in _READONLY_GIT:
            return False
        return not _has_write_flag("git", args[1:]) and not _touches_secret(args[1:], cwd)
    if head not in _READONLY_HEADS:
        return False
    if head in ("uniq", "hostname"):
        # uniq 输入 输出 —— 第二个位置参数是写出去的文件；hostname 带名字是改主机名
        pos = [a for a in args if not a.startswith("-")]
        if len(pos) > (1 if head == "uniq" else 0):
            return False
    return not _has_write_flag(head, args) and not _touches_secret(args, cwd)


def assess_command(command: str) -> dict[str, Any]:
    """Return allow/deny and a coarse risk level for a shell command."""
    cmd = _norm_cmd(command)
    ok, msg = check_command(cmd)
    reasons: list[str] = []
    if not ok:
        return {"ok": False, "risk": "blocked", "command": cmd, "reasons": [msg]}

    risk = "medium"
    if any(re.search(p, cmd, re.I) for p in HIGH_RISK_PATTERNS):
        risk = "high"
        reasons.append("匹配高风险命令模式")
    elif any(re.search(p, cmd, re.I) for p in MEDIUM_RISK_PATTERNS):
        risk = "medium"
        reasons.append("可能修改代码、依赖、Git 远端或本地文件")
    elif any(cmd == p or cmd.startswith(p + " ") for p in LOW_RISK_PREFIXES):
        risk = "low"
        reasons.append("只读/测试类命令")
    else:
        reasons.append("未命中明确只读模式，按中风险处理")

    if load().get("block_dangerous_commands", True) and risk == "high":
        return {"ok": False, "risk": "blocked", "command": cmd, "reasons": reasons}
    return {"ok": True, "risk": risk, "command": cmd, "reasons": reasons}


def render_command_assessment(command: str) -> str:
    a = assess_command(command)
    lines = [
        "Ivyea Command Policy",
        "",
        f"- command: {a.get('command')}",
        f"- allowed: {a.get('ok')}",
        f"- risk: {a.get('risk')}",
    ]
    reasons = a.get("reasons") or []
    if reasons:
        lines.append("- reasons:")
        lines.extend(f"  - {r}" for r in reasons)
    return "\n".join(lines)


def render() -> str:
    pol = load()
    lines = ["Ivyea Policy", "", f"- file: {POLICY_FILE}"]
    for key in ("file_read_roots", "file_write_roots", "command_allow", "command_deny"):
        vals = pol.get(key) or []
        lines.append(f"- {key}: " + (", ".join(vals) if vals else "(未限制)"))
    lines.append(f"- block_dangerous_commands: {pol.get('block_dangerous_commands')}")
    return "\n".join(lines)
