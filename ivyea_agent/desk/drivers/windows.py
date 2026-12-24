"""Windows 会话状态与接管保护。只检测活动时间、指针移动和双 Esc，不记录用户输入。"""
from __future__ import annotations

import ctypes as ct
import ntpath
import sys
import threading
import time
from ctypes import wintypes as wt

from ..protocol import DriverError


def process_name(pid):
    k = ct.windll.kernel32
    k.OpenProcess.restype = wt.HANDLE
    handle = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        name = ct.create_unicode_buffer(2048)
        size = wt.DWORD(len(name))
        if k.QueryFullProcessImageNameW(wt.HANDLE(handle), 0, name, ct.byref(size)):
            return ntpath.basename(name.value).lower()
        return ""
    finally:
        k.CloseHandle(wt.HANDLE(handle))


def locked():
    if sys.platform != "win32":
        return True
    u = ct.windll.user32
    u.OpenInputDesktop.restype = wt.HANDLE
    desktop = u.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
    if not desktop:
        return True
    try:
        name, size = ct.create_unicode_buffer(256), wt.DWORD()
        if not u.GetUserObjectInformationW(wt.HANDLE(desktop), 2, name, ct.sizeof(name), ct.byref(size)):
            return True
        return name.value.lower() != "default"
    finally:
        u.CloseDesktop(wt.HANDLE(desktop))


class _LastInput(ct.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


def _last_input():
    data = _LastInput(ct.sizeof(_LastInput), 0)
    if not ct.windll.user32.GetLastInputInfo(ct.byref(data)):
        raise DriverError("无法检测用户输入，已暂停接管")
    return data.dwTime


class StopSignal:
    def __init__(self):
        self.stop = threading.Event()
        self.exit = threading.Event()
        self.armed = None

    def __enter__(self):
        if sys.platform == "win32":
            threading.Thread(target=self._watch, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.exit.set()

    def _watch(self):
        down, last = False, 0
        while not self.exit.wait(0.02):
            hit = bool(ct.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)
            if hit and not down:
                now = time.monotonic()
                if now - last < 0.8:
                    self.stop.set()
                last = now
            down = hit

    def interrupted(self):
        if self.armed is not None and self.armed != _last_input():
            self.stop.set()
        return self.stop.is_set()

    def guard(self, auto, window):
        if self.interrupted() or locked() or auto.GetForegroundWindow() != int(window.handle):
            raise DriverError("用户已操作、窗口失去焦点或电脑锁屏，接管已停止")

    def arm(self):
        self.armed = _last_input()

    def send(self, auto, window, fn, *args):
        self.guard(auto, window)
        fn(*args)
        self.arm()

    def click(self, auto, window, control):
        x, y, ok = control.GetClickablePoint()
        if not ok or control.IsOffscreen:
            raise DriverError("控件没有可安全点击的位置")
        self.guard(auto, window)
        self.send(auto, window, auto.SetCursorPos, x, y)
        if (auto.GetCursorPos() != (x, y) or
                not auto.ControlsAreSame(control, auto.ControlFromPoint(x, y))):
            raise DriverError("指针下不是原控件，已停止")
        self.guard(auto, window)
        # 不交由模型拼按键或坐标。只在本机核对过的目标上发出一次左键。
        ct.windll.user32.mouse_event(0x0002 | 0x0004, 0, 0, 0, 0)
        self.arm()

    def type_text(self, auto, window, control, value):
        self.guard(auto, window)
        control.SetFocus()
        if not auto.ControlsAreSame(control, auto.GetFocusedControl()) or control.IsPassword:
            raise DriverError("输入焦点不在允许的控件上")
        self.send(auto, window, auto.SendKeys, "{Ctrl}a", 0, 0)
        # KEYEVENTF_UNICODE：按字面量发送，花括号等永远不会被解释成组合键。
        raw = value.encode("utf-16-le")
        for i in range(0, len(raw), 2):
            if not auto.ControlsAreSame(control, auto.GetFocusedControl()) or control.IsPassword:
                raise DriverError("输入过程中焦点变化，已停止")
            self.send(auto, window, _unicode, int.from_bytes(raw[i:i+2], "little"))


class _Key(ct.Structure):
    _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("extra", ct.c_size_t)]


class _Payload(ct.Union):
    _fields_ = [("key", _Key), ("storage", ct.c_byte * (32 if ct.sizeof(ct.c_void_p) == 8 else 24))]


class _Input(ct.Structure):
    _fields_ = [("kind", wt.DWORD), ("payload", _Payload)]


def _unicode(code):
    events = (_Input * 2)(*[_Input(1, _Payload(key=_Key(0, code, flag, 0, 0))) for flag in (4, 6)])
    if ct.windll.user32.SendInput(2, events, ct.sizeof(_Input)) != 2:
        raise DriverError("Windows 拒绝了文字输入")


def owned_dialog(handle, owner):
    """Win32 GW_OWNER，不能用另一个进程恰好弹出的同名对话框。"""
    user32 = ct.windll.user32
    user32.GetWindow.restype = wt.HWND
    return bool(handle and user32.GetWindow(wt.HWND(handle), 4) == int(owner))
