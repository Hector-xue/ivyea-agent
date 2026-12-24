"""安装向导只拼固定命令。所有安装、配对和网页登录都在测试中替换。"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture()
def menu(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "warehouse_menu", Path(__file__).resolve().parents[1] / "scripts" / "warehouse_menu.py"
    )
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    app.BASE = tmp_path
    app.ENV = tmp_path / ".venv"
    app.ENV.mkdir()
    app.NODE = app.ENV / "ivyea.exe"
    app.PYTHON = app.ENV / "python.exe"
    app.SAVED = app.ENV / "warehouse-server.txt"
    app.NODE.touch()
    app.calls = []
    monkeypatch.setattr(app, "run", lambda *args: app.calls.append(list(args)))
    return app


def answer(monkeypatch, *entries):
    values = iter(entries)
    monkeypatch.setattr("builtins.input", lambda *a: next(values))


def test_fixed_install_no_fallback_wheel(menu):
    wheel = menu.BASE / "ivyea_agent-1.0-py3-none-any.whl"
    wheel.write_bytes(b"demo")
    check = hashlib.sha256(b"demo").hexdigest() + "  " + wheel.name
    (menu.BASE / "SHA256SUMS.txt").write_text(check + "\n")
    menu.install()
    assert len(menu.calls) == 3
    assert menu.calls[1][-1] == str(wheel) + "[desk,member]"
    assert menu.calls[2][-1] == "check"
    wheel.write_bytes(b"other")
    with pytest.raises(ValueError):
        menu.install()
    assert len(menu.calls) == 3


@pytest.mark.parametrize("url", ["https://me:pass@example.test", "http://example.test", "file:///test",
                                 "https://example.test/?credential=x", "https://example.test/#top",
                                 "https://example.test/home", "https://example.test:foo"])
def test_pair_accepts_origin_only(menu, url):
    with pytest.raises(ValueError):
        menu.server(url)
    assert not menu.calls


def test_menu_complete_read_only_steps(menu, monkeypatch):
    answer(monkeypatch, "2", "https://ops.example.test/", "3", "1", "US", "2", "", "",
           "3", "3", "CA", "5", "2", "4", "", "5", "3", "OFF", "6", "0")
    menu.menu()
    assert menu.SAVED.read_text().strip() == "https://ops.example.test"
    assert [cmd[2] for cmd in menu.calls] == ["pair", "member", "member", "run", "member", "status"]
    assert all("--member-only" in menu.calls[i] for i in (0, 3, 5))
    assert menu.calls[1][4:] == ["sellersprite", "--site", "US", "--lookup", "keyword", "--limit", "10",
                                "--browser", "msedge"]
    assert menu.calls[2][4:] == ["lingxing", "--site", "CA", "--lookup", "asin", "--limit", "5",
                                "--browser", "chrome"]
    assert menu.calls[4][-1] == "--disable"


def test_menu_no_secret_forwarding(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "scripts" / "warehouse_menu.py"
    mod = importlib.util.spec_from_file_location("menu", path)
    app = importlib.util.module_from_spec(mod)
    mod.loader.exec_module(app)
    seen = []
    def fake(args, **kw):
        seen.append(args)
        assert not kw.get("shell")
        assert not {"PYTHONPATH", "PYTHONHOME", "IVYEA_NODE_TOKEN", "IVYEA_NODE_SERVER"}.intersection(kw["env"])
        return subprocess.CompletedProcess(args, 1)

    monkeypatch.setenv("IVYEA_NODE_TOKEN", "not-for-this-server")
    monkeypatch.setattr(app.subprocess, "run", fake)
    with pytest.raises(ValueError):
        app.run("ivyea", "node", "status")
    assert len(seen) == 1


@pytest.mark.skipif(os.name == "nt", reason="PTY 仅在 Unix 验证")
def test_node_member_only_and_menu_pty(tmp_path):
    import pty

    pyte = pytest.importorskip("pyte")
    script = Path(__file__).resolve().parents[1] / "scripts" / "warehouse_menu.py"
    for args, keys in ((["-m", "ivyea_agent.cli", "node", "status", "--member-only"], b""),
                       (["-c", f"import runpy;runpy.run_path({str(script)!r})['menu']()"], b"0\n")):
        master, slave = pty.openpty()
        try:
            if keys:
                os.write(master, keys)
            p = subprocess.run([sys.executable, *args], stdin=slave, stdout=slave, stderr=slave, timeout=25,
                               env={**os.environ, "IVYEA_HOME": str(tmp_path)})
            data = os.read(master, 8192)
        finally:
            os.close(master)
            os.close(slave)
        screen = pyte.Screen(160, 25)
        pyte.Stream(screen).feed(data.decode())
        text = "\n".join(screen.display)
        assert p.returncode == 0
        if keys:
            assert "数据仓助手" in text and "启动节点" in text
        else:
            assert "desk.ping" in text and "desk.form" not in text and "desk.goal" not in text
