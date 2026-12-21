"""驱动协议：桌面操作员对驱动只认这一份。驱动不反向依赖上层（runner / planner / gate 都不许 import）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Protocol, Tuple


class DriverError(RuntimeError):
    """驱动做不到（控件没了、不支持这个操作……）：消息原样进步骤记录。"""


class Locked(DriverError):
    """电脑锁屏 / 目标窗口最小化：任务要挂起，不能假装成功。"""


@dataclass
class Element:
    """控件树里的一个节点。``ref`` 是驱动内部的句柄（runtime id 之类），上层只当不透明的键用。"""
    ref: str
    role: str                       # button / edit / combo / list / item / check / link / text / table / cell / tab / menu / doc / group …
    name: str = ""
    value: str = ""                 # 输入框 / 下拉框的当前值（密码框永远是空，驱动不读）
    enabled: bool = True
    focused: bool = False
    password: bool = False
    checked: Optional[bool] = None
    expanded: Optional[bool] = None
    rect: Tuple[int, int, int, int] = (0, 0, 0, 0)
    actions: Tuple[str, ...] = ()   # 后台能做的：invoke / set / toggle / select / expand / scroll
    children: List["Element"] = field(default_factory=list)


@dataclass
class Window:
    handle: str
    title: str
    process: str = ""
    url: str = ""                   # 浏览器窗口当前网页地址（读得到才有），守门按它判断在不在允许的网站里
    minimized: bool = False


class Driver(Protocol):
    name: str

    def available(self) -> Tuple[bool, str]:
        """这台电脑上能不能用（缺依赖 / 不是 Windows），以及原因。"""

    def locked(self) -> bool:
        """电脑是否锁屏（锁屏时读写控件、截图都不可靠）。"""

    def windows(self) -> List[Window]:
        """顶层窗口清单。"""

    def tree(self, window: Window, region: str = "", max_nodes: int = 400) -> Element:
        """读一个窗口的控件树。``region`` 是控件名 / 角色的提示，只读那一块（大页面读整棵要好几秒）。"""

    def act(self, window: Window, ref: str, action: str, value: str = "", takeover: bool = False) -> str:
        """对一个控件做一件事。action ∈ click / type / select / toggle / expand / collapse / focus / scroll。
        ``takeover=False`` 只用后台方式（UIA 模式），做不到就抛 DriverError，**不偷偷动鼠标**。返回一句结果说明。"""

    def keys(self, window: Window, keys: str, takeover: bool = False) -> str:
        """发快捷键（ctrl+s、enter……）。后台模式下只能发给目标窗口，发不了就抛 DriverError。"""

    def read(self, window: Window, ref: str) -> Element:
        """重新读一个控件（填完读回核对用）。"""
