"""仅在本机允许、控件不足且用户再次确认时，对单个窗口做一次本机 OCR。像素不上传。"""
from __future__ import annotations

import re
import sys

from .protocol import DriverError

_SECRET = re.compile(r"密码|验证码|password|passcode|付款方式|credit card|bank account|two.step|captcha", re.I)


def read_window(window, root):
    if sys.platform != "win32":
        raise DriverError("单窗口识别仅支持 Windows")
    from PIL import ImageGrab
    import numpy as np
    from ..ocr import _rapidocr
    from ..security import redact_text
    engine = _rapidocr()
    if not engine:
        raise DriverError("没有可用的本地 OCR，请检查 RapidOCR")
    try:
        with ImageGrab.grab(window=int(window.handle)) as im:
            if im.width * im.height > 20_000_000:
                raise DriverError("窗口尺寸过大，请缩小窗口")
            boxes, _ = engine(np.asarray(im.convert("RGB"))[:, :, ::-1].copy())
    except (TypeError, OSError) as exc:
        raise DriverError("无法仅截取这个窗口，请检查 Pillow 版本") from exc
    lines = [str(t)[:180] for _, t, confidence in (boxes or []) if float(confidence) >= .85]
    if not lines or _SECRET.search("\n".join(lines)):
        raise DriverError("识别到敏感页面或没有高置信度文字，未返回识别结果")
    return redact_text("\n".join(lines[:100]))


def sensitive(e):
    return e.password or _SECRET.search(e.name) or any(sensitive(c) for c in e.children)
