"""外部驱动只在本机显式选择时启动。浏览器权限、控件定位和动作复核沿用 UIA。"""
from __future__ import annotations

import shutil

from .uia import UIADriver
from ..protocol import DriverError


class Alternative(UIADriver):
    executable = ""

    def __init__(self, cfg, stop, client=None):
        super().__init__(cfg, stop)
        self.client = client

    def connect(self):
        if not self.client:
            from ...mcp_client import MCPClient
            exe = shutil.which(self.executable)
            if not exe:
                raise DriverError(f"找不到 {self.executable}，未运行")
            self.client = MCPClient({"transport": "stdio", "command": exe, "args": ["mcp"]})
            self.client.initialize()
        return {t["name"]: t["inputSchema"].get("properties", {}) for t in self.client.list_tools()}

    def close(self):
        if self.client:
            self.client.close()
            self.client = None


class Freefall(Alternative):
    """Freefall 0.3 的 observe 固定返回 JPEG，act 的编号来自它自己的上一帧，无法与本机快照混用。"""
    name = executable = "freefall"

    def available(self):
        tools = self.connect()
        if not {"freefall_observe", "freefall_act"}.issubset(tools):
            return False, "当前安装未提供 Freefall 观察和操作工具"
        return False, "此版本无法按窗口验证控件编号并关闭画面采集，跳过无截图测试"


class CuaDriver(Alternative):
    name = "cua"
    executable = "cua-driver"

    def available(self):
        tools = self.connect()
        if not {"pid", "window_id", "include_screenshot"}.issubset(tools.get("get_window_state", {})):
            return False, "Cua 版本不支持指定窗口并关闭截图"
        if not {"click", "set_value"}.issubset(tools):
            return False, "Cua 缺少后台控件能力"
        return super().available()

    def _call(self, action, payload):
        result = self.client.call_tool(action, payload)
        if result.get("isError"):
            raise DriverError(f"Cua 未完成 {action}，请检查窗口和版本")
        if any(c.get("type") == "image" for c in result.get("content") or []):
            raise DriverError("驱动忽略了禁止截图的参数，已中止")
        return result.get("structuredContent") or {}

    def _token(self, window, pid, element):
        state = self._call("get_window_state", {"pid": pid, "window_id": int(window.handle),
                                               "include_screenshot": False, "max_elements": 600})
        if state.get("pid") != pid or state.get("window_id") != int(window.handle) or state.get("degraded"):
            raise DriverError("Cua 未能验证原窗口")
        matches = [e for e in state.get("elements", []) if e.get("in_web_content") and e.get("label") == element.name
                   and e.get("role", "").lower() == element.role and not e.get("is_password")
                   and e.get("enabled", True) and e.get("element_token")]
        if not element.name or len(matches) != 1:
            raise DriverError("Cua 无法唯一定位这个网页控件")
        return matches[0]["element_token"]

    def act(self, window, ref, action, value="", takeover=False):
        if takeover or action not in ("click", "type", "expand"):
            raise DriverError("Cua 对照仅支持后台点击、填写和展开")
        el = self.read(window, ref)
        pid = self.auto.ControlFromHandle(int(window.handle)).ProcessId
        token = self._token(window, pid, el)
        if self.refresh(window) != window or self.stop.interrupted() or self.locked() or self.read(window, ref) != el:
            raise DriverError("定位后页面变化，已停止")
        args = {"element_token": token, "delivery_mode": "background"}
        if action == "type":
            args["value"] = value
        elif action == "expand":
            args["action"] = "expand"
        self._call("set_value" if action == "type" else "click", args)
        return "Cua 已返回"
