"""ivyea node。注册命令时不导入桌面库。"""
from __future__ import annotations


def register(sub):
    p = sub.add_parser("node", help="电脑节点 · 诊断、配对、领任务、本地演练和 MCP")
    p.add_argument("action", nargs="?", default="status",
                   choices=["status", "pair", "forget", "run", "local", "mcp", "bar", "scripts", "bench", "member"])
    p.add_argument("--server", help="工作台地址，如 https://ops.example.com")
    p.add_argument("--once", action="store_true", help="只尝试领一次，不等待")
    p.add_argument("--app", help="应用，如 lingxing、seller_central、ads_console，网页取数用 sellersprite、helium10 或 lingxing")
    p.add_argument("--goal", help="本机任务目标。留空只读取指定窗口")
    p.add_argument("--mode", choices=("dry", "background", "takeover"), default="dry",
                   help="本机任务默认只演练。接管模式须在本机允许")
    p.add_argument("--script", help="剧本编号")
    p.add_argument("--report", action="store_true", help="本机生成剧本运行统计 HTML，不上传")
    p.add_argument("--steps-file", help="指定本机 JSON 步骤数组，为已有剧本另存一版草稿")
    p.add_argument("--revision", type=int, help="恢复到指定版本")
    p.add_argument("--approve", action="store_true", help="确认最近录制的剧本或会员列名映射")
    p.add_argument("--asin", help="跑分时在领星查询的 ASIN")
    p.add_argument("--site", default="US", help="会员工具站点，默认 US")
    p.add_argument("--lookup", choices=("asin", "keyword"), default="asin", help="登记会员查询页面")
    p.add_argument("--limit", type=int, default=10, help="会员账号的本机每日次数上限")
    p.add_argument("--browser", choices=("msedge", "chrome"), default="msedge", help="专用浏览器")
    p.add_argument("--disable", action="store_true", help="在本机关闭指定会员来源")
    p.add_argument("--member-only", action="store_true", help="只接收已登记的网页只读查询和本机允许的连通测试")
    p.add_argument("--suggest-mapping", action="store_true", help="允许已配置的模型根据列名建议映射，仍需人工确认")
    p.set_defaults(func=main)


def main(args):
    import json
    import os
    import sys
    import httpx
    from . import gate, node, runner
    from .drivers.uia import UIADriver
    from .drivers.windows import StopSignal

    try:
        if (args.report or args.steps_file) and args.action != "scripts":
            raise ValueError("--report 和 --steps-file 仅限 node scripts")
        if args.member_only and args.action not in ("pair", "run", "status"):
            raise ValueError("--member-only 只用于 node pair、run 或 status")
        from . import member
        if args.action == "member":
            return member.configure(args)
        cfg = gate.load()
        if args.member_only:
            cfg = gate.Config(types=tuple(t for t in cfg.types if t == "desk.ping"), apps={})
        with StopSignal() as stop:
            driver = UIADriver(cfg, stop)
            if args.action == "status":
                ready, reason = driver.available()
                print("电脑节点 · " + ("可用" if ready else reason))
                print("允许应用：" + "、".join(cfg.apps))
                print("允许任务：" + "、".join([*cfg.types, *member.enabled_types()]))
                print("鼠标接管：" + ("需本机确认" if cfg.takeover else "关闭"))
                if ready:
                    print("会话状态：" + ("已锁屏" if driver.locked() else "已解锁"))
                    if not driver.locked():
                        for win in driver.windows():
                            apps = [k for k in cfg.apps if not gate.window_ok(cfg, k, win)]
                            if apps:
                                print(f"窗口 {win.handle} · {win.process} · {'、'.join(apps)}")
                return 0
            if args.action in ("pair", "forget", "run"):
                url = node.server_url(args.server or os.getenv("IVYEA_NODE_SERVER", ""))
                if args.action == "forget":
                    node.credential(url, forget=True)
                    print("本机已忘记令牌。如需吊销，请在工作台移除这台电脑。")
                    return 0
                token = node.credential(url, remember=args.action == "pair")
                with node.connection(url, token) as client:
                    from .scripts import Library
                    worker = node.Node(client, driver, cfg, stop=stop, scripts=Library())
                    if args.action == "pair":
                        name = worker.hello()["node"]["name"]
                        node.remember_verified(url, token)
                        print("已配对 · " + name)
                        return 0
                    if args.member_only:
                        print("数据仓只读模式。仅接受已登记的网页查询和已允许的连通测试。", flush=True)
                    print("电脑节点正在连接。连按两次 Esc 或按 Ctrl+C 退出。", flush=True)
                    worker.loop(args.once)
                    return 0
            from .scripts import Library
            library = Library()
            if args.action == "scripts":
                if args.report:
                    if args.script or args.steps_file or args.revision is not None or args.approve:
                        raise ValueError("请单独运行 ivyea node scripts --report")
                    from .script_report import write
                    result = write(library)
                elif args.steps_file:
                    from pathlib import Path
                    path = Path(args.steps_file)
                    if not path.is_file() or path.stat().st_size > 1024 * 1024:
                        raise ValueError("请使用不超过 1 MB 的步骤文件")
                    steps = json.loads(path.read_text(encoding="utf-8-sig"))
                    if not isinstance(steps, list):
                        raise ValueError("步骤文件必须是 JSON 数组")
                    result = library.manage(args.script, args.revision, args.approve, steps)
                else:
                    result = library.manage(args.script, args.revision, args.approve)
            elif args.action == "mcp":
                from .mcp import serve
                return serve(driver, cfg, stop, library, args.mode)
            elif args.action == "bar":
                from .bar import launch
                return launch(driver, cfg, stop, library)
            elif args.action == "bench":
                from .benchmark import benchmark
                result = benchmark(driver, cfg, stop, args.asin)
            else:
                task = {"type": "desk.goal" if args.goal else "desk.inspect",
                        "params": {"app": args.app, "goal": args.goal, "mode": args.mode}}
                hooks = runner.Hooks(local=node.local_confirm, confirm=lambda s: True, interrupted=stop.interrupted,
                                     report=lambda s: print(s.get("summary", ""), s.get("note", "")))
                result = runner.run(task, driver, cfg, hooks, scripts=library)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1 if isinstance(result, dict) and result.get("ok") is False else 0
    except (ValueError, node.Revoked, runner.DriverError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except httpx.HTTPError as exc:
        print(f"工作台连接失败（{type(exc).__name__}），请核对地址与网络", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
