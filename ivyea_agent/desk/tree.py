"""把控件树压成一份带编号的文字清单给文字模型（纯函数，可单测）。

只留**能操作的**和**有字的**控件；纯布局容器（没名字的 group / pane）不单独占一行，只把孩子往上提。
每行：``[编号] 角色 "名字" = 当前值 (状态)``。密码框只写「密码框」，值永远不出现。
"""
from __future__ import annotations

from typing import Dict, List, Tuple
from urllib.parse import urlsplit

from .protocol import Element, Window

_ACTIONABLE = {"button", "edit", "combo", "list", "item", "check", "radio", "link", "tab", "menu", "menuitem",
               "tree", "treeitem", "cell", "slider", "spin"}
_TEXTY = {"text", "header", "heading", "table", "doc", "image", "status"}
MAX_TEXT = 80


def _clip(s: str, n: int = MAX_TEXT) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _line(i: int, e: Element) -> str:
    bits = [f"[{i}] {e.role}"]
    if e.name and not e.password:
        bits.append(f'"{_clip(e.name)}"')
    if e.password:
        bits.append("(密码框)")
    elif e.value and e.value != e.name:
        bits.append(f"= {_clip(e.value, 120)!r}")
    state = [s for s, on in (("不可用", not e.enabled), ("焦点", e.focused), ("已勾选", e.checked is True),
                             ("未勾选", e.checked is False), ("展开", e.expanded is True), ("收起", e.expanded is False)) if on]
    if state:
        bits.append("(" + "、".join(state) + ")")
    return " ".join(bits)


def render(window: Window, root: Element, max_lines: int = 300) -> Tuple[str, Dict[int, str]]:
    """→ (文字清单, 编号 → 驱动 ref)。超过 ``max_lines`` 截断并写明还剩多少（模型可以用 region 再读一块）。"""
    lines: List[str] = []
    refs: Dict[int, str] = {}
    skipped = 0

    def walk(e: Element, depth: int) -> None:
        nonlocal skipped
        keep = e.role in _ACTIONABLE or (e.role in _TEXTY and (e.name or e.value)) or (e.name and e.role not in ("group", "pane"))
        if keep:
            if len(lines) >= max_lines:
                skipped += 1
            else:
                i = len(refs) + 1
                refs[i] = e.ref
                lines.append("  " * min(depth, 6) + _line(i, e))
        if e.password:
            return
        for c in e.children:
            walk(c, depth + (1 if keep else 0))

    walk(root, 0)
    head = f"窗口：{_clip(window.title, 120)}" + (f"  网址：{urlsplit(window.url).hostname}" if window.url else "")
    tail = [f"……还有 {skipped} 个控件没列出（用 read 区域名 只读某一块）"] if skipped else []
    return "\n".join([head, *lines, *tail]), refs


def find(root: Element, ref: str) -> Element | None:
    if root.ref == ref:
        return root
    for c in root.children:
        hit = find(c, ref)
        if hit:
            return hit
    return None


def changed(before: str, after: str, limit: int = 40) -> str:
    """两份清单的差别（新出现 / 消失的行），喂回模型看这一步的效果；比整份重发便宜得多。"""
    a = [x.strip() for x in before.splitlines()[1:]]
    b = [x.strip() for x in after.splitlines()[1:]]
    strip = lambda s: s.split("] ", 1)[-1]            # noqa: E731 — 编号会变，按内容比
    sa, sb = {strip(x) for x in a}, {strip(x) for x in b}
    gone = [x for x in a if strip(x) not in sb][:limit]
    new = [x for x in b if strip(x) not in sa][:limit]
    if not gone and not new:
        return "（界面没有变化）"
    return "\n".join([*(f"+ {x}" for x in new), *(f"- {x}" for x in gone)])


def walk(root):
    if root.password:
        return
    yield root
    for child in root.children:
        yield from walk(child)


def form_state(root):
    """只在内存中比较，不把未授权的输入值回传。"""
    return tuple((e.ref, e.role, e.name, e.value, e.checked, e.enabled)
                 for e in walk(root) if e.role in {
                     "edit", "spin", "combo", "check", "radio", "heading", "button", "doc", "text", "cell", "item"})
