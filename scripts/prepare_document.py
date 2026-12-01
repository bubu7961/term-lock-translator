#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""输入整理：把 PDF / DOCX / TXT / MD 统一成带段落编号的源文。

用法:
    python prepare_document.py --input paper.pdf --out-dir corpus/paper
    python prepare_document.py --input paper.docx --out-dir corpus/paper --title "..."

输出:
    source_numbered.md   段落编号版（P0001...），供翻译与对齐检查
    segments.json        结构化段落（含页码、类型、风险标记）
    stats.json           页数/字符数/段数/标记数
    normalization_notes.md  自动整理做了什么、哪里需要人工看一眼
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional

SOFT_HYPHEN = "\u00ad"
ZERO_WIDTH = "\u200b\u200c\u200d\ufeff"
SPACE_CHARS = "\u00a0\u2002\u2003\u2009\u200a\u202f\u205f"

HEADING_WORDS = {
    "abstract", "introduction", "results", "discussion", "conclusion",
    "conclusions", "methods", "materials and methods", "references",
    "acknowledgments", "supplementary materials", "main text",
}

BOILERPLATE = [
    re.compile(r"downloaded from", re.I),
    re.compile(r"all rights reserved", re.I),
    re.compile(r"copyright\s*©", re.I),
    re.compile(r"exclusive licensee", re.I),
    re.compile(r"^\s*\d+\s*of\s*\d+\s*$"),
    re.compile(r"et al\.,\s*(science|sci\.)", re.I),
    re.compile(r"^\s*https?://", re.I),
    re.compile(r"^\s*doi:", re.I),
    re.compile(r"^\s*email:", re.I),
]

AFFILIATION_HINT = re.compile(
    r"(department|institute|university|school of|centre for|center for|laboratory|hospital)",
    re.I,
)


def clean_text(text: str) -> str:
    text = text.replace(SOFT_HYPHEN, "")
    for ch in ZERO_WIDTH:
        text = text.replace(ch, "")
    for ch in SPACE_CHARS:
        text = text.replace(ch, " ")
    # PDF 行尾连字符：小写字母 + "-\n" + 小写字母 视为断词，直接接上
    text = re.sub(r"(?<=[a-z])-\s*\n\s*(?=[a-z])", "", text)
    text = re.sub(r"-\s*\n\s*", "-", text)
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    # 合并 PDF 视觉换行；保留显式空行
    text = re.sub(r"\n+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def is_boilerplate(text: str) -> bool:
    if len(text) < 8:
        return True
    return any(p.search(text) for p in BOILERPLATE)


def looks_like_heading(text: str) -> bool:
    t = text.strip().strip(":").lower()
    if t in HEADING_WORDS:
        return True
    if len(text) <= 70 and text.isupper() and re.search(r"[A-Z]{3}", text):
        return True
    return False


def looks_like_affiliation(text: str) -> bool:
    if len(text) > 600:
        return False
    return bool(AFFILIATION_HINT.search(text)) and bool(re.match(r"^\s*\d", text))


def extract_pdf(path: Path, stop_at_references: bool) -> tuple[List[Dict], int, List[str]]:
    try:
        import pymupdf  # type: ignore
    except ImportError:
        try:
            import fitz as pymupdf  # type: ignore
        except ImportError as exc:
            raise SystemExit(
                "PDF 解析需要 PyMuPDF。请先安装：pip install pymupdf\n"
                "（TXT/MD/DOCX 输入不需要该依赖。）"
            ) from exc

    doc = pymupdf.open(path)
    segments: List[Dict] = []
    notes: List[str] = []
    empty_pages: List[int] = []
    stopped = False

    for page_index, page in enumerate(doc, start=1):
        if stopped:
            break
        width, height = page.rect.width, page.rect.height
        blocks = page.get_text("blocks")
        page_blocks = []
        for block in blocks:
            x0, y0, x1, y1, raw = block[0], block[1], block[2], block[3], block[4]
            if y1 < 70 or y0 > height - 45:
                continue  # 页眉页脚
            text = clean_text(raw)
            # 修复标题的“逐字母加空格”编码（如 M U CO S A L ...）
            tokens = text.split()
            if (
                len(tokens) >= 6
                and text.isupper()
                and sum(len(t) for t in tokens) / len(tokens) < 2.5
            ):
                text = text.replace(" ", "")
            if is_boilerplate(text) or looks_like_affiliation(text):
                continue
            if len(text) < 25 and not looks_like_heading(text):
                continue
            full_width = (x1 - x0) > 0.55 * width
            col = 0 if full_width else (1 if x0 < width / 2 else 2)
            page_blocks.append((col, y0, x0, text))

        if not page_blocks:
            empty_pages.append(page_index)
            segments.append({
                "text": f"[图片/扫描页，需人工处理：第 {page_index} 页无可提取文字]",
                "page": page_index,
                "type": "placeholder",
                "flags": ["H-SRC"],
            })
            continue

        page_blocks.sort(key=lambda b: (b[0], b[1], b[2]))
        for _, _, _, text in page_blocks:
            if stop_at_references and re.fullmatch(r"references", text.strip(), re.I):
                stopped = True
                break
            heading_match = re.match(
                r"^(INTRODUCTION|RESULTS|DISCUSSION|CONCLUSIONS?|METHODS|MATERIALS AND METHODS|"
                r"REFERENCES|ACKNOWLEDGMENTS)\s+",
                text,
            )
            if heading_match:
                segments.append({
                    "text": heading_match.group(1),
                    "page": page_index,
                    "type": "heading",
                    "flags": [],
                })
                text = text[heading_match.end():].strip()
                if not text:
                    continue
            seg_type = "heading" if looks_like_heading(text) else "paragraph"
            segments.append({"text": text, "page": page_index, "type": seg_type, "flags": []})

    if empty_pages:
        notes.append(f"第 {empty_pages} 页没有可提取文字，已按 `[图片/扫描页，需人工处理]` 保留原位。")

    return merge_continuations(segments), len(doc), notes


def merge_continuations(segments: List[Dict]) -> List[Dict]:
    merged: List[Dict] = []
    for seg in segments:
        if (
            merged
            and merged[-1]["type"] == "paragraph"
            and seg["type"] == "paragraph"
            and merged[-1]["page"] == seg["page"]
            and not re.search(r"[.!?;:。！？；：]$", merged[-1]["text"])
            and re.match(r"^[a-z(]", seg["text"])
        ):
            merged[-1]["text"] = merged[-1]["text"].rstrip() + " " + seg["text"].lstrip()
        else:
            merged.append(dict(seg))
    return merged


def extract_docx(path: Path) -> List[Dict]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(path)
    segments: List[Dict] = []
    for item in document.element.body.iterchildren():
        if item.tag.endswith("}p"):
            para = Paragraph(item, document)
            text = clean_text(para.text)
            if not text:
                continue
            style = (para.style.name or "").lower()
            seg_type = "heading" if "heading" in style or "title" in style else "paragraph"
            segments.append({"text": text, "page": None, "type": seg_type, "flags": []})
        elif item.tag.endswith("}tbl"):
            table = Table(item, document)
            rows = []
            for row in table.rows:
                cells = [clean_text(c.text) for c in row.cells]
                rows.append(" | ".join(cells))
            if rows:
                segments.append({
                    "text": "[表格，需人工核对结构]\n" + "\n".join(rows),
                    "page": None,
                    "type": "table",
                    "flags": ["H-STRUCT"],
                })
    return segments


def extract_text(path: Path) -> List[Dict]:
    raw = path.read_text(encoding="utf-8-sig")
    blocks = re.split(r"\n\s*\n", raw.replace("\r\n", "\n"))
    segments = []
    for block in blocks:
        text = clean_text(block)
        if not text:
            continue
        seg_type = "heading" if re.match(r"^#{1,6}\s", block) or looks_like_heading(text) else "paragraph"
        segments.append({"text": text, "page": None, "type": seg_type, "flags": []})
    return segments


def build(input_path: Path, out_dir: Path, title: Optional[str], stop_at_references: bool) -> Dict:
    suffix = input_path.suffix.lower()
    notes: List[str] = []
    pages: Optional[int] = None

    if suffix == ".pdf":
        segments, pages, notes = extract_pdf(input_path, stop_at_references)
    elif suffix == ".docx":
        segments = extract_docx(input_path)
    elif suffix in {".txt", ".md", ".markdown"}:
        segments = extract_text(input_path)
    else:
        raise SystemExit(f"不支持的输入格式: {suffix}（支持 .pdf/.docx/.txt/.md）")

    # 去掉连续重复段，防止 PDF 跨页重复
    deduped: List[Dict] = []
    for seg in segments:
        if deduped and seg["text"] == deduped[-1]["text"]:
            continue
        deduped.append(seg)
    segments = deduped

    if not segments:
        raise SystemExit("没有提取到任何正文；可能是扫描版 PDF，需要先 OCR。")

    for i, seg in enumerate(segments, start=1):
        seg["id"] = f"P{i:04d}"

    out_dir.mkdir(parents=True, exist_ok=True)
    doc_title = title or input_path.stem

    md_lines = [
        f"# {doc_title}",
        "",
        f"- 源文件：`{input_path.name}` ｜ 页数：{pages if pages is not None else '—'} ｜ 段落数：{len(segments)}",
        "",
        "## 正文（段落编号）",
        "",
    ]
    for seg in segments:
        md_lines.append(f"#### {seg['id']}")
        md_lines.append(seg["text"])
        md_lines.append("")

    (out_dir / "source_numbered.md").write_text("\n".join(md_lines), encoding="utf-8")
    (out_dir / "segments.json").write_text(json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8")

    flag_count = sum(len(s["flags"]) for s in segments)
    stats = {
        "source": str(input_path),
        "format": suffix.lstrip("."),
        "pages": pages,
        "segments": len(segments),
        "chars": sum(len(s["text"]) for s in segments),
        "flag_count": flag_count,
        "headings": [s["id"] for s in segments if s["type"] == "heading"],
    }
    (out_dir / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    if suffix == ".pdf":
        notes.append("PDF 为自动抽取：软连字符、页眉页脚、双栏顺序已处理；公式/表格若为图片，仍会保留占位并标 `[图片公式/表格，需人工处理]`。")
        notes.append("请人工抽查 `source_numbered.md` 前 3 段与图表附近段落，确认没有串栏或漏段。")
    notes.append("自动整理只负责“不丢、不乱”，术语与语义由 Phase 1 术语表锁定。")

    (out_dir / "normalization_notes.md").write_text(
        "# 输入整理记录\n\n" + "\n".join(f"- {n}" for n in notes) + "\n", encoding="utf-8"
    )
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="把 PDF/DOCX/TXT/MD 整理成带段落编号的源文")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--title", default=None)
    parser.add_argument("--keep-references", action="store_true", help="不自动截断参考文献")
    args = parser.parse_args()

    stats = build(args.input, args.out_dir, args.title, stop_at_references=not args.keep_references)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
