"""本机对照测试。每项先请人复位同一页面，运行后由人确认。禁止提交。"""
from __future__ import annotations

import json
import re
import time

from .drivers.alternatives import CuaDriver, Freefall
from .node import local_confirm
from .runner import Hooks, run


def benchmark(driver, cfg, stop, asin):
    from dataclasses import replace
    from .. import config
    if not re.fullmatch("[A-Z0-9]{10}", asin or ""):
        raise ValueError("请用 --asin 指定一个真实 ASIN")
    cfg = replace(cfg, vision=False, takeover=False)
    tasks = [("lingxing", f"在领星查询 {asin} 的广告数据，只读，列出花费和订单。"),
             ("ads_console", "进入广告活动创建页面，停在最终提交前，列出所需字段，不要创建。"),
             ("seller_central", "在当前商品的编辑页面读出所有可见字段，不修改，不提交。")]
    records = []
    for candidate in (driver, CuaDriver(cfg, stop), Freefall(cfg, stop)):
        if stop.interrupted():
            break
        try:
            ready, reason = candidate.available()
            if not ready:
                records.append({"driver": candidate.name, "skipped": reason})
                continue
            for app, goal in tasks:
                if not local_confirm({"summary": "请复位目标页面并确认开始对照测试。将调用主脑。\n" + goal,
                                      "window": app}):
                    records.append({"driver": candidate.name, "app": app, "skipped": "未开始"})
                    continue
                steps = []
                hooks = Hooks(report=lambda step: steps.append(step.get("times")) if step.get("times") else None,
                              interrupted=stop.interrupted)  # 对照测试不放行提交
                r = run({"type": "desk.goal", "params": {"app": app, "goal": goal}}, candidate, cfg, hooks)
                result = r.get("result", {})
                verified = r.get("ok") and local_confirm({"summary": f"{result.get('summary', '')}\n请核对页面，目标确实完成了吗？"})
                records.append({"driver": candidate.name, "app": app, "success": bool(verified), "times": steps,
                                "model_calls": result.get("model_calls"), "screenshots": result.get("screenshots"),
                                "elapsed_ms": result.get("elapsed_ms"), "note": r.get("error") or r.get("reason")})
        except Exception as exc:
            records.append({"driver": candidate.name, "skipped": f"驱动不可用（{type(exc).__name__}）"})
        finally:
            if hasattr(candidate, "close"):
                candidate.close()
    config.IVYEA_DIR.mkdir(parents=True, exist_ok=True)
    path = config.IVYEA_DIR / f"desk-bench-{int(time.time())}.json"
    path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf8")
    return {"report": str(path), "records": records}
