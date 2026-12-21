"""模型一行写一条命令（纯函数解析，可单测）。语法故意小：模型好写、闸好查、日志好读。

    click 12                点编号 12 的控件
    type 5 "B0TEST123"      在 5 号输入框填字（填完会读回核对）
    select 7 "US"           下拉框选一项
    toggle 9                勾选 / 取消
    expand 4 / collapse 4   展开 / 收起
    scroll 3 down           滚动（up / down）
    key pagedown            受限快捷键
    read 表单               重新读控件（可带区域名，只读那一块）
    wait 已保存             等界面出现这几个字（最多 10 秒）
    done 摘要                目标达成，交差
    fail 原因                做不下去，说明原因
    ask 问题                 卡住了要问人（任务会停在这里交给人）
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from typing import Optional

VERBS = ("click", "type", "select", "toggle", "expand", "collapse", "scroll", "key", "read", "wait", "done", "fail", "ask")
_NEEDS_ID = {"click", "type", "select", "toggle", "expand", "collapse", "scroll"}
_NEEDS_VALUE = {"type", "select"}


class CommandError(ValueError):
    pass


@dataclass(frozen=True)
class Command:
    verb: str
    target: Optional[int] = None
    value: str = ""
    raw: str = ""


def parse(line: str) -> Optional[Command]:
    """一行 → Command；空行 / 注释（# 开头）/ 模型的旁白（不以动词开头）返回 None；动词对但参数不对抛 CommandError。"""
    raw = str(line or "").strip().strip("`")
    if not raw or raw.startswith("#"):
        return None
    if len(raw) > 4096 or any(ord(ch) < 32 for ch in raw):
        raise CommandError("一行只允许一条短命令")
    head = raw.split(None, 1)
    verb = head[0].lower().rstrip(":：")
    if verb not in VERBS:
        return None
    rest = head[1].strip() if len(head) > 1 else ""
    if verb in ("done", "fail", "ask", "wait", "read", "key"):
        if verb in ("wait", "key") and not rest:
            raise CommandError(f"{verb} 后面要跟内容")
        return Command(verb, value=rest.strip('"“”'), raw=raw)
    m = re.match(r"#?(\d{1,4})(?=\s|$)\s*(.*)$", rest)
    if not m:
        raise CommandError(f"{verb} 要跟控件编号，如 {verb} 12")
    target, tail = int(m.group(1)), m.group(2).strip()
    value = ""
    if tail:
        try:
            parts = shlex.split(tail.replace("“", '"').replace("”", '"'))
        except ValueError:
            raise CommandError("命令引号没有闭合") from None
        value = " ".join(parts)
    if verb not in _NEEDS_VALUE and verb != "scroll" and value:
        raise CommandError("多余的命令参数")
    if verb in _NEEDS_VALUE and not value:
        raise CommandError(f"{verb} 要给值，如 {verb} {target} \"内容\"")
    if verb == "scroll" and value not in ("", "up", "down"):
        raise CommandError("scroll 只能 up 或 down")
    return Command(verb, target, value or ("down" if verb == "scroll" else ""), raw=raw)
