"""read_file 读文档：docx / xlsx / pptx / pdf / csv。

以前读这些只能让模型自己写 Python，只读档干脆读不了。docx / xlsx / pptx 用标准库直接
解压解析 —— 不新增依赖，离线包和 Windows 上都能用；PDF 需要 pypdf，没装就说清楚。
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

SUFFIXES = {".docx", ".xlsx", ".xlsm", ".pptx", ".pdf"}
_MAX_BYTES = 60 * 1024 * 1024
#: 解压后单个部件的上限，防压缩炸弹
_MAX_PART = 80 * 1024 * 1024
_MAX_ROWS = 20000


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _part(z: zipfile.ZipFile, name: str) -> bytes:
    info = z.getinfo(name)
    if info.file_size > _MAX_PART:
        raise ValueError(f"{name} 解压后超过 {_MAX_PART // 1024 // 1024}MB，不读")
    with z.open(info) as f:
        raw = f.read(_MAX_PART + 1)
    if len(raw) > _MAX_PART:
        raise ValueError(f"{name} 解压后过大")
    return raw


def _xml(raw: bytes) -> ET.Element:
    # Office 文件不该有 DTD；有的话多半是实体炸弹
    if b"<!DOCTYPE" in raw[:4096] or b"<!ENTITY" in raw[:4096]:
        raise ValueError("文档里有 DTD 声明，拒绝解析")
    return ET.fromstring(raw)


def _docx(z: zipfile.ZipFile) -> str:
    root = _xml(_part(z, "word/document.xml"))
    body = next((e for e in root if _local(e.tag) == "body"), root)

    def para(p: ET.Element) -> str:
        out = []
        for e in p.iter():
            t = _local(e.tag)
            if t == "t":
                out.append(e.text or "")
            elif t == "tab":
                out.append("\t")
            elif t in ("br", "cr"):
                out.append("\n")
        style = next((next(iter(e.attrib.values()), "") for e in p.iter() if _local(e.tag) == "pStyle"), "")
        m = re.match(r"(?:Heading|标题)\s*(\d)", style, re.I)
        text = "".join(out).strip()
        return f"{'#' * int(m.group(1))} {text}" if m and text else text

    lines = []
    for e in body:
        t = _local(e.tag)
        if t == "p":
            lines.append(para(e))
        elif t == "tbl":
            for tr in (x for x in e if _local(x.tag) == "tr"):
                cells = [" ".join(para(p) for p in tc.iter() if _local(p.tag) == "p").strip()
                         for tc in tr if _local(tc.tag) == "tc"]
                lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _pptx(z: zipfile.ZipFile) -> str:
    names = [n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
    names.sort(key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    out = []
    for i, n in enumerate(names, 1):
        out.append(f"## 第 {i} 页")
        for p in _xml(_part(z, n)).iter():
            if _local(p.tag) == "p":
                t = "".join(x.text or "" for x in p.iter() if _local(x.tag) == "t").strip()
                if t:
                    out.append(t)
    return "\n".join(out)


def _xlsx(raw: bytes, sheet: str = "") -> str:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        names = [sheet] if sheet and sheet in wb.sheetnames else wb.sheetnames
        out = []
        if len(wb.sheetnames) > 1:
            out.append("工作表：" + "、".join(wb.sheetnames))
        n = 0
        for name in names:
            out.append(f"## {name}")
            for row in wb[name].iter_rows(values_only=True):
                cells = ["" if c is None else str(c).replace("\n", " ") for c in row]
                while cells and not cells[-1]:
                    cells.pop()
                if not cells:
                    continue
                n += 1
                if n > _MAX_ROWS:
                    out.append(f"…（超过 {_MAX_ROWS} 行，后面的没读。要算数用 run_python + pandas）")
                    return "\n".join(out)
                out.append("\t".join(cells))
        return "\n".join(out)
    finally:
        wb.close()


def _pdf(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ValueError("读 PDF 需要 pypdf，这台机器没装：pip install pypdf") from None
    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("PDF 有密码")
    out = []
    for i, page in enumerate(reader.pages, 1):
        out.append(f"## 第 {i} 页\n" + (page.extract_text() or "").strip())
    text = "\n".join(out)
    if len(re.sub(r"## 第 \d+ 页|\s", "", text)) < 20:
        raise ValueError("这份 PDF 里没有文字（多半是扫描件），要识别请先转成图片用图片识字")
    return text


def extract(path: Path) -> str:
    """文档 → 文本。读不了抛 ValueError，消息直接给用户看。"""
    if path.stat().st_size > _MAX_BYTES:
        raise ValueError(f"文件超过 {_MAX_BYTES // 1024 // 1024}MB")
    raw = path.read_bytes()
    suffix = path.suffix.lower()
    try:
        if suffix == ".pdf":
            return _pdf(raw)
        if suffix in (".xlsx", ".xlsm"):
            return _xlsx(raw)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            return _docx(z) if suffix == ".docx" else _pptx(z)
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001 —— 各种损坏文件
        raise ValueError(f"文件损坏或格式不对：{e}") from e
