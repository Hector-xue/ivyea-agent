"""本机快捷栏。只有用户主动启动才注册快捷键，关闭即释放。"""
from __future__ import annotations

import ctypes as ct
import json
import queue
import sys
import threading
from ctypes import wintypes as wt

from . import runner
from .node import local_confirm


def launch(driver, cfg, stop, library):
    if sys.platform != "win32":
        raise ValueError("快捷栏仅可在 Windows 桌面使用")
    ready, reason = driver.available()
    if not ready:
        raise ValueError(reason)
    import tkinter as tk
    from tkinter import ttk
    import uiautomation as auto

    root = tk.Tk()
    root.title("Ivyea · Ctrl+Shift+Space")
    root.geometry("530x295")
    root.minsize(360, 220)
    wrap = ttk.Frame(root, padding=14)
    wrap.pack(fill="both", expand=True)
    wrap.columnconfigure(0, weight=1)
    wrap.rowconfigure(3, weight=1)
    apps = list(cfg.apps)
    labels = [cfg.apps[a].get("label", a) for a in apps]
    app = ttk.Combobox(wrap, state="readonly", values=labels)
    app.grid(row=0, column=0, sticky="ew")
    if apps:
        app.current(0)
    mode = ttk.Combobox(wrap, state="readonly", values=["演练", "后台"] + (["接管"] if cfg.takeover else []), width=10)
    mode.grid(row=0, column=1, padx=(8, 0))
    mode.current(0)
    entry = ttk.Entry(wrap)
    entry.grid(row=1, column=0, sticky="ew", pady=10)
    label = ttk.Label(wrap, text="留空只读窗口。连按两次 Esc 全停。")
    label.grid(row=2, column=0, columnspan=2, sticky="w")
    output = tk.Text(wrap, wrap="word", height=6)
    output.grid(row=3, column=0, columnspan=2, sticky="nsew", pady=6)
    messages = queue.Queue()

    def work(task):
        try:
            with auto.UIAutomationInitializerInThread():
                hooks = runner.Hooks(local=local_confirm, confirm=lambda step: True, interrupted=stop.interrupted,
                                     report=lambda step: messages.put(("step", step.get("summary", ""))))
                result = runner.run(task, driver, cfg, hooks, scripts=library)
                messages.put(("result", json.dumps(result, ensure_ascii=False, indent=2)))
        except Exception as exc:
            messages.put(("result", f"运行失败（{type(exc).__name__}）"))

    def submit(*_):
        if app.current() < 0 or button.instate(["disabled"]):
            return
        goal = entry.get().strip()
        task = {"type": "desk.goal" if goal else "desk.inspect", "params": {"goal": goal, "app": apps[app.current()],
                "mode": ("dry", "background", "takeover")[mode.current()]}}
        button.state(["disabled"])
        output.delete("1.0", "end")
        label.config(text="正在读取目标窗口…")
        if mode.current() == 2:
            root.iconify()
        threading.Thread(target=work, args=(task,), daemon=True).start()

    button = ttk.Button(wrap, text="执行", command=submit)
    button.grid(row=1, column=1, padx=(8, 0))
    entry.bind("<Return>", submit)
    root.bind("<Escape>", lambda _: root.withdraw())
    root.protocol("WM_DELETE_WINDOW", lambda: (stop.stop.set(), root.destroy()))
    u = ct.windll.user32
    if not u.RegisterHotKey(None, 1, 0x4006, 0x20):
        root.destroy()
        raise ValueError("Ctrl+Shift+Space 已被占用")

    def tick():
        if stop.stop.is_set():
            root.destroy()
            return
        msg = wt.MSG()
        if u.PeekMessageW(ct.byref(msg), None, 0x0312, 0x0312, 1):
            root.deiconify()
            root.lift()
            entry.focus_force()
        while not messages.empty():
            kind, text = messages.get_nowait()
            if kind == "result":
                button.state(["!disabled"])
                label.config(text="请核对结果")
                root.deiconify()
                driver.disarm()
            else:
                label.config(text=text[:45])
            output.insert("end", text + "\n")
            output.see("end")
        root.after(80, tick)

    try:
        root.after(50, tick)
        root.mainloop()
    finally:
        u.UnregisterHotKey(None, 1)
    return 0
