"""本机剧本的只读快照。无脚本、无外链，表单参数与控件内容不出现在报告里。"""
from __future__ import annotations

import os
import tempfile
from datetime import datetime
from html import escape

_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Ivyea · 本机剧本库</title>
<style>
*{box-sizing:border-box}body{margin:0;font:15px/1.58 system-ui,"Microsoft YaHei",sans-serif;
background:#f4f7f6;color:#152e28}main{max-width:980px;margin:auto;padding:40px 22px}
h1,h2,p{margin:0}h1{font-size:28px}h2{font-size:18px}header,article{display:flex;flex-wrap:wrap;
align-items:center;gap:16px;justify-content:space-between}header{margin-bottom:24px}
article{background:white;margin-bottom:12px;border:1px solid #dbe6e0;border-radius:14px;padding:20px}
section{flex:1 1 18rem;overflow-wrap:anywhere;min-width:0}small,p,dt{color:#536a62;font-size:13px}
em{display:inline-block;font-style:normal;font-weight:600;border-radius:6px;font-size:13px;
color:#126341;background:#e0f4e9;padding:2px 8px;margin:4px 4px 5px 0}
em.warn{background:#fff0d9;color:#864a0a}dl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));
flex:1 1 19rem;margin:0;gap:10px}dd{margin:2px 0;font-size:18px;font-weight:600;font-variant-numeric:tabular-nums}
details{width:100%;border-top:1px solid #e2ebe6;padding-top:10px;font-size:14px}summary{cursor:pointer;
color:#116244}code{display:block;overflow-wrap:anywhere;font-size:13px}footer{margin-top:18px}
@media(max-width:440px){main{padding:22px 12px}article{padding:14px}dd{font-size:16px}}
</style></head><body><main><header><div><small>IVYEA · 此电脑</small><h1>本机剧本库</h1></div>"""


def _card(row):
    key = escape(row["id"])
    if row.get("invalid"):
        return (f'<article><section><em class="warn">格式异常</em><h2>{key}.json</h2>'
                '<p>请在本机检查文件结构和版本号。</p></section></article>')
    approved = row["active"]
    latest = row["versions"]
    tags = f'<em>启用 v{approved}</em>' if approved else f'<em class="warn">待核对 v{latest}</em>'
    if approved and latest != approved:
        tags += f'<em class="warn">另有 v{latest}</em>'
    if row["last_ok"] is False:
        tags += '<em class="warn">上次未完成</em>'
    rate = f'{row["success_pct"]:g}%' if row["runs"] else '—'
    elapsed = f'{row["avg_ms"]} ms' if row["runs"] else '—'
    return f"""<article><section>{tags}<h2>{escape(row['goal'])}</h2>
    <p>{escape(row["app"])} · {key}</p></section>
    <dl><div><dt>成功 / 总次数</dt><dd>{row["success"]} / {row["runs"]}</dd></div>
    <div><dt>成功率</dt><dd>{rate}</dd></div><div><dt>平均用时</dt><dd>{elapsed}</dd></div></dl>
    <details><summary>查看与切换版本</summary>
    <p>在本机终端检查各版本的步骤和参数</p><code>ivyea node scripts --script {key}</code>
    <p>核对后选择版本，将 N 换成 1 至 {latest} 之间的编号</p>
    <code>ivyea node scripts --script {key} --revision N</code></details></article>"""


def write(library):
    rows = list(library.inventory())
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    path = library.folder.parent / "desk-scripts.html"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    html = _PAGE + f"<p>共 {len(rows)} 份 · 生成于 {now}</p></header>"
    html += "".join(_card(row) for row in rows) or "<article>还没有剧本。完成一次本机任务后再检查。</article>"
    html += ("<footer><p>统计覆盖各版本的实际重放，演练不计入。运行成功不等于平台已受理。"
             "本报告保存在本机，目标可能含有业务信息。重新运行 ivyea node scripts --report 可更新。</p>"
             "</footer></main></body></html>")
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as f:
        f.write(html)
    os.replace(f.name, path)
    return {"report": str(path), "scripts": len(rows)}
