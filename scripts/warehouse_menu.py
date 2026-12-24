"""解压目录里的 Windows 数据仓向导。仅按用户选择启动本机命令，不读取令牌或浏览器配置。"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

BASE = Path(__file__).resolve().parent
ENV = BASE / ".venv"
PYTHON = ENV / "Scripts" / "python.exe"
NODE = ENV / "Scripts" / "ivyea.exe"
SAVED = ENV / "warehouse-server.txt"
APPS = {"1": "sellersprite", "2": "helium10", "3": "lingxing"}
SITES = "US CA UK DE FR IT ES JP AU MX IN BR".split()


def wheel():
    files = list(BASE.glob("ivyea_agent-*-py3-none-any.whl"))
    if len(files) != 1:
        raise ValueError("请将安装包完整解压到一个新目录，确保只有一个本包提供的 whl 文件。")
    file, = files
    line = hashlib.sha256(file.read_bytes()).hexdigest() + "  " + file.name
    if line not in (BASE / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        raise ValueError("安装包文件和清单不符，请重新获取完整的配套安装包。")
    return file


def run(*args):
    env = os.environ.copy()
    # 令牌只能由节点本身在终端隐式输入，或从该地址的 Windows 凭据管理器取得。
    for key in ("IVYEA_NODE_TOKEN", "IVYEA_NODE_SERVER", "PYTHONPATH", "PYTHONHOME"):
        env.pop(key, None)
    result = subprocess.run([str(arg) for arg in args], env=env, cwd=BASE, check=False)
    if result.returncode:
        raise ValueError("本次操作未完成，请根据上方提示处理。未自动重试。")


def install():
    file = wheel()
    if not PYTHON.is_file():
        run(sys.executable, "-I", "-m", "venv", ENV)
    run(PYTHON, "-I", "-m", "pip", "install", "--disable-pip-version-check", str(file) + "[desk,member]")
    run(PYTHON, "-I", "-m", "pip", "check")
    if not NODE.is_file():
        raise ValueError("找不到安装后的节点，请核对上方安装信息。")
    print("安装完成。请在工作台的「系统配置 → 电脑节点」添加电脑，再选 2 配对。")


def server(text):
    url = text.strip().rstrip("/")
    p = urlsplit(url)
    if (not p.hostname or p.username is not None or p.query or p.fragment or p.path
            or p.port == 0 or re.search(r"[\\\s?#]", url)
            or (p.scheme != "https" and not (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1")))):
        raise ValueError("请填工作台 HTTPS 根地址，例如 https://ops.example.com，不要带页面路径、账号或参数。")
    return url


def connect(pair):
    previous = server(SAVED.read_text(encoding="utf-8")) if not pair and SAVED.exists() else ""
    label = f"（回车使用 {previous}）" if previous else "（例如 https://ops.example.com）"
    target = server(input("输入自己的工作台根地址" + label + " ").strip() or previous)
    if pair:
        print("下一步请按节点提示粘贴工作台显示的电脑令牌。终端会隐藏输入，不要粘贴网站密码。")
        run(NODE, "node", "pair", "--member-only", "--server", target)
        SAVED.write_text(target + "\n", encoding="utf-8")
        print("配对完成。现在选 3 登记网页。")
    else:
        print("请保持本窗口运行，电脑不要锁屏。回到「本机数据仓 → 接入来源」刷新、选电脑并授权。")
        print("如需重新登记，请先按 Ctrl+C 停止节点。")
        run(NODE, "node", "run", "--member-only", "--server", target)


def register(disable):
    print("1  卖家精灵    2  Helium 10    3  领星")
    provider = APPS.get(input("选择一个来源（回车返回） ").strip())
    if not provider:
        return
    args = [NODE, "node", "member", "--app", provider]
    if disable:
        if input("输入 OFF 删除该来源的本机登记，浏览器登录状态另行保留。 ").strip() == "OFF":
            run(*args, "--disable")
        return
    site = input("站点代码（回车选 US） " + " / ".join(SITES) + " ").strip().upper() or "US"
    if site not in SITES:
        raise ValueError("请选择上方列出的一个站点代码。")
    lookup = "asin"
    if provider == "lingxing":
        print("请准备好店铺在领星列表中的全名。选择站点和店铺，打开 Listing，选择按 ASIN 检索。")
        print("让表格显示店铺、ASIN、MSKU 和 FBA可售、近30天销量或售价。")
    else:
        choice = input("这次登记哪一类？1 商品 ASIN，2 关键词（回车选 1） ").strip() or "1"
        if choice not in ("1", "2"):
            raise ValueError("查询类型只能选 1 或 2。")
        lookup = "asin" if choice == "1" else "keyword"
    limit = input("本机每日上限 1 至 40 次（回车选 10） ").strip() or "10"
    if not limit.isascii() or not limit.isdigit() or len(limit) > 2 or not 1 <= int(limit) <= 40:
        raise ValueError("请填写 1 至 40 的整数。")
    browser = input("打开已安装的浏览器，1 Edge，2 Chrome（回车选 1） ").strip() or "1"
    if browser not in ("1", "2"):
        raise ValueError("浏览器只能选 1 或 2。")
    print("只在网站允许自动访问时继续。确认 ALLOW 后请自己在新窗口登录，选好查询页，回这里按回车。")
    run(*args, "--site", site, "--lookup", lookup, "--limit", limit,
        "--browser", "chrome" if browser == "2" else "msedge")
    print("登记完成。需要其他类型或店铺可再选 3。全部登记好后选 4 启动节点。")


def menu():
    print("Ivyea  ·  本机数据仓助手\n首次使用依次选 1 → 2 → 3 → 4。以后通常只需选 4。")
    print("已有自己的领星 HTTP 接口时，可直接在工作台「接入来源」登记，无需运行此助手。")
    while True:
        print("\n1  安装网页查询组件（联网下载 Python 依赖）\n2  配对工作台\n3  登记网页\n4  启动节点（只读）")
        print("5  关闭本机网页授权\n6  查看本机状态\n0  退出")
        try:
            action = input("输入数字并回车 ").strip()
            if action in ("0", ""):
                return
            if action == "1":
                install()
            elif not NODE.is_file():
                print("请先选 1 安装本包的节点。")
            elif action in ("2", "4"):
                connect(action == "2")
            elif action in ("3", "5"):
                register(action == "5")
            elif action == "6":
                run(NODE, "node", "status", "--member-only")
            else:
                print("请选择 0 至 6。")
        except EOFError:
            return
        except KeyboardInterrupt:
            print("\n已停止等待。请确认节点是否退出。")
        except ValueError as exc:
            print(str(exc))
        except OSError:
            print("未找到所需文件或目录不可写。请完整解压到有写入权限的新目录，再重新打开助手。")


if __name__ == "__main__":
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12):
        raise SystemExit("请在装有 Python 3.12 的 Windows 电脑上运行。")
    menu()
