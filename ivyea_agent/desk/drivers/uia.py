"""后台操作只走 UI Automation 控件模式，浏览器只读目标文档，不遍历地址栏、收藏夹和别的标签页。"""
from __future__ import annotations

import sys
from collections import deque

from ..protocol import DriverError, Element, Locked, Window
from . import windows

_ROLES = {"document": "doc", "hyperlink": "link", "checkbox": "check", "combobox": "combo",
          "radiobutton": "radio", "listitem": "item", "tabitem": "tab", "datagrid": "table",
          "dataitem": "cell", "spinner": "spin", "statusbar": "status", "headeritem": "header"}


def _role(c):
    name = c.ControlTypeName.removesuffix("Control").lower()
    return _ROLES.get(name, name)


def _children(c, limit=400):
    child = c.GetFirstChildControl()
    for _ in range(limit):
        if child is None:
            return
        yield child
        child = child.GetNextSiblingControl()


def _walk(c, limit, docs=False):
    queue = deque([c])
    for _ in range(limit):
        if not queue:
            return
        item = queue.popleft()
        if item.IsPassword:
            continue
        is_doc = _role(item) == "doc" and item is not c
        if not is_doc or docs:
            yield item
        if not is_doc:
            queue.extend(_children(item, max(0, limit - len(queue))))


class UIADriver:
    name = "uia"

    def __init__(self, cfg, stop=None, auto=None):
        self.cfg, self.auto = cfg, auto
        self.stop = stop or windows.StopSignal()
        self.refs = {}
        self.documents = {}

    def available(self):
        if self.auto:
            return True, ""
        if sys.platform != "win32":
            return False, "Windows UI Automation 需要在已登录的 Windows 桌面运行"
        try:
            import uiautomation
            self.auto = uiautomation
            return True, ""
        except (ImportError, OSError):
            return False, '缺少 Windows 控件库，运行 pipx inject ivyea-agent "uiautomation>=2.0.20,<3"'

    def arm(self):
        self.stop.arm()

    def disarm(self):
        self.stop.armed = None

    def locked(self):
        return windows.locked()

    def _pattern(self, control, kind):
        return control.GetPattern(getattr(self.auto.PatternId, kind + "Pattern"))

    def _value(self, control):
        if control.IsPassword:
            return ""
        value = self._pattern(control, "Value")
        return (value.Value or "") if value else ""

    def _window(self, top):
        from ..gate import BROWSERS
        handle = int(top.NativeWindowHandle)
        if not handle or not self.auto.IsWindowVisible(handle):
            return None
        process = windows.process_name(top.ProcessId)
        if not any(process in [p.lower() for p in spec.get("processes", BROWSERS)] for spec in self.cfg.apps.values()):
            return None
        minimized = self.auto.IsIconic(handle)
        # 只接受浏览器的顶层 Document。任何网页能伪造的标题和「地址栏」文本均不作为依据。
        docs = [d for d in _walk(top, 350, docs=True)
                if _role(d) == "doc" and (minimized or not d.IsOffscreen)]
        if len(docs) != 1:
            return None
        doc = docs[0]
        url = self._value(doc)
        if not url:
            legacy = self._pattern(doc, "LegacyIAccessible")
            url = legacy.Value if legacy else ""
        if not url:
            return None
        self.documents[str(handle)] = doc
        return Window(str(handle), top.Name or "", process, url, minimized)

    def windows(self):
        self.documents.clear()
        out = []
        for top in _children(self.auto.GetRootControl(), 150):
            try:
                win = self._window(top)
            except Exception:
                continue  # 桌面上别的窗口可能刚好被关掉，绝不猜当前站点
            if win:
                out.append(win)
        return out

    def refresh(self, window):
        handle = int(window.handle)
        if self.auto.IsIconic(handle):
            raise Locked("窗口已最小化")
        top = self.auto.ControlFromHandle(handle)
        if not top:
            raise DriverError("目标窗口已经关闭")
        doc = self.documents.get(window.handle)
        # 同一文档快速复核。切换标签、导航、窗口复用等情况回到完整枚举。
        if doc:
            try:
                if not doc.IsOffscreen and doc.GetTopLevelControl().NativeWindowHandle == handle:
                    url = self._value(doc)
                    if url and top.Name == window.title:
                        return Window(window.handle, top.Name, windows.process_name(top.ProcessId), url)
            except Exception:
                self.documents.pop(window.handle, None)
        win = self._window(top)
        if not win:
            raise DriverError("目标文档已失效，无法核对网址")
        return win

    def _ref(self, c):
        rid = c.GetRuntimeId()
        if not rid:
            raise DriverError("控件没有稳定的标识")
        return ".".join(map(str, rid))

    def _element(self, c):
        role, ref = _role(c), self._ref(c)
        if c.IsPassword:
            return Element(ref, role, password=True, enabled=False)
        name = c.Name or ""
        el = Element(ref, role, name, enabled=c.IsEnabled, focused=c.HasKeyboardFocus)
        if role in ("edit", "combo", "spin"):
            el.value = self._value(c)
        if role in ("check", "radio"):
            pattern = self._pattern(c, "Toggle")
            if pattern:
                el.checked = pattern.ToggleState == 1
        if role in ("combo", "treeitem"):
            pattern = self._pattern(c, "ExpandCollapse")
            if pattern:
                el.expanded = pattern.ExpandCollapseState == 1
        return el

    def tree(self, window, region="", max_nodes=400):
        doc = self.documents.get(window.handle)
        if not doc:
            raise DriverError("请先选择窗口")
        self.refs.clear()
        root = doc
        if region:
            root = next((e for e in _walk(doc, 1500) if region.casefold() in (e.Name or "").casefold()
                         or region.casefold() == _role(e)), None)
            if root is None:
                raise DriverError("找不到指定区域，请缩短名称或留空")
        def collect(c, depth=0):
            if self.stop.interrupted():
                raise DriverError("本机已叫停")
            el = self._element(c)
            if el.ref in self.refs:
                raise DriverError("出现重复控件标识，已停止")
            self.refs[el.ref] = c
            if not el.password and depth < 40:
                for item in _children(c, max_nodes):
                    if len(self.refs) >= max_nodes:
                        break
                    if _role(item) == "doc":  # 不读嵌入的其他网页
                        continue
                    el.children.append(collect(item, depth + 1))
            return el
        return collect(root)

    def _control(self, window, ref):
        c = self.refs.get(ref)
        if c is None or self._ref(c) != ref or c.GetTopLevelControl().NativeWindowHandle != int(window.handle):
            raise DriverError("控件已不属于原窗口")
        return c

    def read(self, window, ref):
        return self._element(self._control(window, ref))

    def act(self, window, ref, action, value="", takeover=False):
        c = self._control(window, ref)
        if c.IsPassword or not c.IsEnabled or self.stop.interrupted() or self.locked():
            raise DriverError("控件已不可操作")
        if takeover and action in ("click", "type"):
            if action == "click":
                self.stop.click(self.auto, window, c)
            else:
                self.stop.type_text(self.auto, window, c, value)
            return "已在前台执行"
        if action == "select":
            options = [item for item in _walk(c, 300) if item.Name == value and
                       _role(item) in ("item", "radio", "treeitem") and item.IsEnabled]
            if len(options) != 1:
                raise DriverError("下拉选项不唯一或未展开，请先展开列表")
            c = options[0]
        actions = {"click": ("Invoke", "Invoke", ()), "type": ("Value", "SetValue", (value,)),
                   "select": ("SelectionItem", "Select", ()), "toggle": ("Toggle", "Toggle", ()),
                   "expand": ("ExpandCollapse", "Expand", ()), "collapse": ("ExpandCollapse", "Collapse", ()),
                   "scroll": ("Scroll", "Scroll", (2, 0 if value == "up" else 3))}
        if action not in actions:
            raise DriverError("不支持这个动作")
        pattern, method, args = actions[action]
        ctrl = self._pattern(c, pattern)
        if action == "click" and not ctrl:
            ctrl, method = self._pattern(c, "SelectionItem"), "Select"
        if not ctrl or (action == "type" and ctrl.IsReadOnly):
            raise DriverError("这个控件不支持相应的后台操作，未移动鼠标")
        if not getattr(ctrl, method)(*args, waitTime=0.08):
            raise DriverError("Windows 未确认操作成功，请核对当前页面")
        return "后台操作已返回"

    def keys(self, window, keys, takeover=False):
        names = {"ctrl+s": "{Ctrl}s", "escape": "{Esc}", "pageup": "{PageUp}", "pagedown": "{PageDown}"}
        if not takeover or keys not in names:
            raise DriverError("后台不发送全局按键。请改用页面控件或本机接管")
        focused = self.auto.GetFocusedControl()
        if not focused or focused.IsPassword:
            raise DriverError("无法确认键盘焦点")
        self.stop.send(self.auto, window, self.auto.SendKeys, names[keys], 0, 0)
        return "已在前台按键"

    def upload(self, window, ref, files, check):
        """仅允许当前浏览器新开的系统选图框，永远不采用任务里传来的文件路径。"""
        import tempfile
        import time
        from pathlib import Path
        if (not 1 <= len(files) <= 9 or any(
                f.name != f"image-{i+1:02d}.jpg" or not f.parent.name.startswith("ivyea-")
                or f.parent.resolve().parent != Path(tempfile.gettempdir()).resolve() or f.is_symlink()
                or not f.is_file() for i, f in enumerate(files))):
            raise DriverError("只接受本机刚生成的成图")
        top = self.auto.ControlFromHandle(int(window.handle))
        seen = {c.NativeWindowHandle for c in _children(self.auto.GetRootControl(), 200)}
        self.act(window, ref, "click")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.stop.interrupted() or self.locked():
                raise DriverError("本机已停止上传")
            handle = self.auto.GetForegroundWindow()
            if handle not in seen and windows.owned_dialog(handle, window.handle):
                dialog = self.auto.ControlFromHandle(handle)
                if (dialog.ClassName != "#32770" or dialog.ProcessId != top.ProcessId
                        or dialog.Name not in {"打开", "Open", "选择文件", "Choose File", "File Upload"}):
                    raise DriverError("无法核对选图对话框")
                controls = list(_walk(dialog, 500))
                names = [c for c in controls if _role(c) == "edit" and c.AutomationId == "1148"]
                buttons = [c for c in controls if _role(c) == "button" and c.AutomationId == "1"
                           and c.Name in {"打开", "打开(O)", "打开(&O)", "Open", "&Open"}]
                if len(names) != 1 or len(buttons) != 1 or names[0].IsPassword:
                    raise DriverError("无法唯一定位选图控件，已停止")
                value = self._pattern(names[0], "Value")
                text = " ".join(f'"{f.resolve()}"' for f in files)
                if not value or value.IsReadOnly or not value.SetValue(text, waitTime=.1):
                    raise DriverError("选图框不可填写")
                check()
                current = self.refresh(window)
                if (self.locked() or self.stop.interrupted() or not windows.owned_dialog(handle, window.handle)
                        or handle != self.auto.GetForegroundWindow() or value.Value != text
                        or (window.url, window.title, window.process) != (current.url, current.title, current.process)):
                    raise DriverError("选图期间发生变化，未允许上传")
                if not self._pattern(buttons[0], "Invoke").Invoke(waitTime=.2):
                    raise DriverError("无法核实选图结果")
                return
            time.sleep(.1)
        raise DriverError("未检测到属于该浏览器的选图框，请手动核对")
