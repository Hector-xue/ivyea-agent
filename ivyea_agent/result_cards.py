"""板块结果的可视化描述由 ops 给（它知道字段含义），这里只做把关：大小、形状、去敏。"""
from __future__ import annotations

import json
from typing import Any

from . import security

MAX_BYTES = 40_000
MAX_PER_TURN = 12


def accept(card: Any) -> dict[str, Any] | None:
    if not isinstance(card, dict) or card.get("kind") not in ("table", "kv"):
        return None
    try:
        raw = json.dumps(card, ensure_ascii=False)
    except (TypeError, ValueError):
        return None
    if len(raw) > MAX_BYTES:
        return None
    return json.loads(security.redact_text(raw)) if security.redact_text(raw) != raw else card
