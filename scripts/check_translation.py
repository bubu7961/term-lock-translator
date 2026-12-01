#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""术语锁定式翻译自检脚本（C1/C2/C8 为主，C3/C5/C6 为辅助）

用法:
    python check_translation.py --source original.txt \
        --translation bilingual.md --glossary glossary.csv \
        --report qa_check.md --json qa_check.json

退出码:
    0 = PASS 或仅 WARN
    1 = FAIL（段落/数字/占位符等硬性检查未通过）
    2 = 输入错误（文件缺失、格式无法解析）
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 解析 bilingual.md
# ---------------------------------------------------------------------------

SEG_RE = re.compile(r"^\s*#{2,4}\s*(P\d{4})\s*$")
LABEL_RE = re.compile(r"^\s*\*\*\s*(原文|译文)\s*(?:[（(][^）)]*[）)])?\s*\*\*\s*[：:]\s*(.*)$")
HEADING_RE = re.compile(r"^\s*#{1,6}\s+")
NOTE_RE = re.compile(r"^\s*>\s*译注")
FENCE_RE = re.compile(r"^\s*```")

# 只排除紧邻拉丁字母/数字的情形（如 p53、P0001），允许中文紧邻数字（如“实现了85%”）
NUMBER_RE = re.compile(r"(?<![A-Za-z0-9])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?%?(?![A-Za-z])")

PLACEHOLDER_RE = re.compile(r"⟦\s*([NUFCR])\s*(\d{3})\s*⟧")

UNIT_RE = re.compile(
    r"(?<![A-Za-z])(?:"
    r"wt%|vol%|ppm|ppb|rpm|kDa|MeV|keV|eV|MPa|kPa|Pa|kHz|MHz|Hz|"
    r"mmol|μmol|nmol|mol|mM|μM|nM|mg|μg|ng|kg|mL|μL|nL|"
    r"nm|μm|mm|cm|km|Da|pH"
    r")(?![A-Za-z])|°\s*[CF]|%"
)

NEG_EN_RE = re.compile(
    r"\b(?:not|never|no|none|without|cannot|can't|failed?\s+to|neither|nor|absence|free\s+of)\b",
    re.IGNORECASE,
)
NEG_ZH_RE = re.compile(r"(?:不|未|无|没有|并非|无法|不能|非|否)")


@dataclass
class Segment:
    seg_id: str
    src: str = ""
    tgt: str = ""
    note: str = ""


def parse_bilingual(path: Path) -> List[Segment]:
    text = path.read_text(encoding="utf-8-sig")
    segments: List[Segment] = []
    cur: Optional[Segment] = None
    mode: Optional[str] = None
    buf: List[str] = []

    def flush() -> None:
        nonlocal buf
        if cur is not None and mode is not None:
            value = "\n".join(buf).strip()
            if mode == "src":
                cur.src = value
            else:
                cur.tgt = value
        buf = []

    for raw in text.splitlines():
        if SEG_RE.match(raw):
            flush()
            cur = Segment(seg_id=SEG_RE.match(raw).group(1))  # type: ignore[union-attr]
            segments.append(cur)
            mode = None
            continue
        if cur is None:
            continue
        label = LABEL_RE.match(raw)
        if label:
            flush()
            mode = "src" if label.group(1) == "原文" else "tgt"
            buf = [label.group(2)]
            continue
        if HEADING_RE.match(raw) or NOTE_RE.match(raw) or FENCE_RE.match(raw):
            flush()
            mode = None
            continue
        if mode is not None:
            buf.append(raw)
    flush()
    return segments


# ---------------------------------------------------------------------------
# 解析源文件 / 数字 / 单位
# ---------------------------------------------------------------------------

def split_paragraphs(text: str) -> List[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # prepare_document.py 产出的编号源文：直接按 P0001 标记切分
    if re.search(r"^####\s+P\d{4}\s*$", text, flags=re.MULTILINE):
        parts = re.split(r"^####\s+P\d{4}\s*$", text, flags=re.MULTILINE)[1:]
        return [re.sub(r"\s+", " ", part).strip() for part in parts if part.strip()]
    blocks = re.split(r"\n\s*\n", text)
    result = []
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        block = re.sub(r"^\s*#{1,6}\s+", "", block, flags=re.MULTILINE)
        result.append(block.strip())
    return result


def normalize_number(token: str) -> str:
    percent = token.endswith("%")
    body = token[:-1] if percent else token
    try:
        value = Decimal(body.replace(",", "").lstrip("+"))
    except InvalidOperation:
        return token
    suffix = "%" if percent else ""
    if value == value.to_integral_value():
        return f"{int(value)}{suffix}"
    return f"{format(value.normalize(), 'f')}{suffix}"


def extract_numbers(text: str) -> List[str]:
    return [normalize_number(m.group(0)) for m in NUMBER_RE.finditer(text)]


def extract_units(text: str) -> List[str]:
    units = []
    for m in UNIT_RE.finditer(text):
        units.append(re.sub(r"\s+", "", m.group(0)))
    return units


def count_negation(text: str, lang: str) -> int:
    if lang == "zh":
        return len(NEG_ZH_RE.findall(text))
    return len(NEG_EN_RE.findall(text))


# ---------------------------------------------------------------------------
# 术语表
# ---------------------------------------------------------------------------

@dataclass
class GlossaryItem:
    source_term: str
    target_term: str
    status: str = "locked"
    forbidden: List[str] = field(default_factory=list)


def parse_glossary(path: Path) -> List[GlossaryItem]:
    items: List[GlossaryItem] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            source = (row.get("source_term") or "").strip()
            target = (row.get("target_term") or "").strip()
            if not source:
                continue
            forbidden = [v.strip() for v in re.split(r"[|；;]", row.get("forbidden_variants") or "") if v.strip()]
            items.append(
                GlossaryItem(
                    source_term=source,
                    target_term=target,
                    status=(row.get("status") or "locked").strip() or "locked",
                    forbidden=forbidden,
                )
            )
    return items


def term_pattern(term: str) -> re.Pattern:
    escaped = re.escape(term)
    if re.search(r"[A-Za-z]", term):
        # 英文名词允许简单复数：catalyst / catalysts、complex / complexes
        plural = r"(?:s|es)?" if not term.lower().endswith("s") else ""
        return re.compile(rf"(?<![A-Za-z]){escaped}{plural}(?![A-Za-z])", re.IGNORECASE)
    return re.compile(escaped)


def check_glossary(items: List[GlossaryItem], full_src: str, full_tgt: str) -> Dict[str, object]:
    details = []
    fail = False
    for item in items:
        if item.status == "do-not-translate":
            details.append({"term": item.source_term, "target": item.target_term, "status": "SKIP"})
            continue
        src_hits = len(term_pattern(item.source_term).findall(full_src))
        tgt_hits = len(term_pattern(item.target_term).findall(full_tgt)) if item.target_term else 0
        forbidden_hits = []
        for bad in item.forbidden:
            n = len(term_pattern(bad).findall(full_tgt))
            if n:
                forbidden_hits.append((bad, n))
        if forbidden_hits:
            fail = True
        details.append(
            {
                "term": item.source_term,
                "target": item.target_term,
                "src_hits": src_hits,
                "tgt_hits": tgt_hits,
                "forbidden_hits": forbidden_hits,
                "status": "FAIL" if forbidden_hits else ("WARN" if src_hits and not tgt_hits else "PASS"),
            }
        )
    return {"details": details, "fail": fail}


# ---------------------------------------------------------------------------
# 检查主流程
# ---------------------------------------------------------------------------

def check(source_path: Optional[Path], bilingual_path: Path, glossary_path: Optional[Path]) -> Dict[str, object]:
    segments = parse_bilingual(bilingual_path)
    if not segments:
        raise ValueError("bilingual.md 中未解析到任何 `#### P0001` 段落，请检查格式")

    checks: List[Dict[str, str]] = []
    issues: List[str] = []

    # C1 段落对齐
    src_paragraphs: List[str] = []
    if source_path:
        src_paragraphs = split_paragraphs(source_path.read_text(encoding="utf-8-sig"))
    expected = len(src_paragraphs) if src_paragraphs else len(segments)
    ids = [s.seg_id for s in segments]
    id_ok = ids == [f"P{i:04d}" for i in range(1, len(ids) + 1)]
    missing_fields = [s.seg_id for s in segments if not s.src.strip() or not s.tgt.strip()]
    src_rewritten = []
    if src_paragraphs and len(src_paragraphs) == len(segments):
        for seg, para in zip(segments, src_paragraphs):
            ratio = SequenceMatcher(None, re.sub(r"\s+", " ", seg.src).strip(), re.sub(r"\s+", " ", para).strip()).ratio()
            if ratio < 0.95:
                src_rewritten.append({"seg": seg.seg_id, "similarity": round(ratio, 3)})

    c1_fail = (len(segments) != expected) or (not id_ok) or bool(missing_fields)
    checks.append(
        {
            "id": "C1",
            "name": "段落对齐",
            "result": "FAIL" if c1_fail else ("WARN" if src_rewritten else "PASS"),
            "detail": f"源文件段落 {len(src_paragraphs) if src_paragraphs else '未提供'} / 译文件段落 {len(segments)}"
            + ("；编号不连续" if not id_ok else "")
            + (f"；缺原文或译文: {', '.join(missing_fields)}" if missing_fields else "")
            + (f"；原文疑似被改写: {src_rewritten}" if src_rewritten else ""),
        }
    )
    if c1_fail:
        issues.append("段落数量或编号不一致，疑似漏段/并段")

    # C2 数字
    missing_numbers: List[Dict[str, str]] = []
    extra_numbers: List[Dict[str, str]] = []
    total_src_numbers = total_tgt_numbers = 0
    for seg in segments:
        src_nums = Counter(extract_numbers(seg.src))
        tgt_nums = Counter(extract_numbers(seg.tgt))
        total_src_numbers += sum(src_nums.values())
        total_tgt_numbers += sum(tgt_nums.values())
        for token, count in (src_nums - tgt_nums).items():
            missing_numbers.append({"seg": seg.seg_id, "number": token, "count": count})
        for token, count in (tgt_nums - src_nums).items():
            extra_numbers.append({"seg": seg.seg_id, "number": token, "count": count})
    c2_fail = bool(missing_numbers) or bool(extra_numbers)
    checks.append(
        {
            "id": "C2",
            "name": "数字保留",
            "result": "FAIL" if c2_fail else "PASS",
            "detail": f"原文数字 {total_src_numbers} 个 / 译文数字 {total_tgt_numbers} 个"
            + (f"；缺失 {missing_numbers}" if missing_numbers else "")
            + (f"；新增 {extra_numbers}" if extra_numbers else ""),
        }
    )
    if c2_fail:
        issues.append("译文缺失或改写了原文数字")

    # C8 占位符
    leftover: List[Dict[str, str]] = []
    src_ph = tgt_ph = 0
    for seg in segments:
        found = PLACEHOLDER_RE.findall(seg.tgt)
        tgt_ph += len(found)
        if found:
            leftover.append({"seg": seg.seg_id, "placeholders": ["".join(x) for x in found]})
        src_ph += len(PLACEHOLDER_RE.findall(seg.src))
    c8_fail = bool(leftover) or (src_ph > 0 and tgt_ph != src_ph)
    checks.append(
        {
            "id": "C8",
            "name": "占位符还原",
            "result": "FAIL" if c8_fail else ("PASS" if src_ph else "SKIP"),
            "detail": f"原文占位符 {src_ph} 个 / 译文残留 {tgt_ph} 个"
            + (f"；残留位置 {leftover}" if leftover else ""),
        }
    )
    if c8_fail:
        issues.append("译文中仍有未还原的占位符（⟦N001⟧ 等）")

    # C3 单位（辅助）
    unit_gaps = []
    for seg in segments:
        src_units = Counter(extract_units(seg.src))
        tgt_units = Counter(extract_units(seg.tgt))
        for unit, count in (src_units - tgt_units).items():
            unit_gaps.append({"seg": seg.seg_id, "unit": unit, "count": count})
    checks.append(
        {
            "id": "C3",
            "name": "单位保留（辅助）",
            "result": "WARN" if unit_gaps else "PASS",
            "detail": f"缺失单位 {unit_gaps}" if unit_gaps else "单位符号齐全",
        }
    )
    if unit_gaps:
        issues.append("存在单位符号缺失，需人工确认")

    # C5 否定（辅助）
    neg_gaps = []
    for seg in segments:
        en = count_negation(seg.src, "en")
        zh = count_negation(seg.tgt, "zh")
        if en and not zh:
            neg_gaps.append({"seg": seg.seg_id, "src_neg": en, "tgt_neg": zh})
    checks.append(
        {
            "id": "C5",
            "name": "否定保留（辅助）",
            "result": "WARN" if neg_gaps else "PASS",
            "detail": f"疑似否定丢失 {neg_gaps}" if neg_gaps else "未发现否定丢失",
        }
    )
    if neg_gaps:
        issues.append("原文有否定词而译文无否定表达，需人工核对")

    # C6 术语一致性（需 glossary）
    glossary_result = None
    if glossary_path:
        items = parse_glossary(glossary_path)
        glossary_result = check_glossary(items, "\n".join(s.src for s in segments), "\n".join(s.tgt for s in segments))
        gl_fail = bool(glossary_result["fail"])
        bad_terms = [d for d in glossary_result["details"] if d["status"] == "FAIL"]  # type: ignore[index]
        checks.append(
            {
                "id": "C6",
                "name": "术语一致性",
                "result": "FAIL" if gl_fail else "PASS",
                "detail": f"命中禁用变体 {bad_terms}" if bad_terms else f"锁定术语 {len(items)} 条，未发现禁用变体",
            }
        )
        if gl_fail:
            issues.append("译文出现术语禁用变体")

    overall = "FAIL" if any(c["result"] == "FAIL" for c in checks) else (
        "WARN" if any(c["result"] == "WARN" for c in checks) else "PASS"
    )

    return {
        "segments": segments,
        "checks": checks,
        "issues": issues,
        "overall": overall,
        "metrics": {
            "source_paragraphs": len(src_paragraphs) if src_paragraphs else None,
            "segments": len(segments),
            "numbers": {
                "src": total_src_numbers,
                "tgt": total_tgt_numbers,
                "missing": missing_numbers,
                "extra": extra_numbers,
            },
            "placeholders": {"src": src_ph, "leftover": tgt_ph},
            "units_missing": unit_gaps,
            "negation_gaps": neg_gaps,
            "glossary": glossary_result,
        },
    }


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------

def render_report(result: Dict[str, object], source_path: Optional[Path], bilingual_path: Path) -> str:
    overall = result["overall"]
    icon = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌"}[overall]
    lines = [
        "# 翻译自检报告",
        "",
        f"- 源文件：`{source_path}`" if source_path else "- 源文件：未提供（仅检查双语文件内部一致性）",
        f"- 译文文件：`{bilingual_path}`",
        f"- 段落数：{result['metrics']['segments']}",  # type: ignore[index]
        f"- 总结论：**{icon} {overall}**",
        "",
        "## 检查结果",
        "",
        "| 编号 | 检查项 | 结果 | 详情 |",
        "|------|--------|------|------|",
    ]
    for check in result["checks"]:  # type: ignore[union-attr]
        lines.append(f"| {check['id']} | {check['name']} | {check['result']} | {check['detail']} |")
    lines += ["", "## 需人工确认", ""]
    if result["issues"]:
        for issue in result["issues"]:  # type: ignore[union-attr]
            lines.append(f"- {issue}")
    else:
        lines.append("- 无")
    lines += ["", "## 数字明细", ""]
    nums = result["metrics"]["numbers"]  # type: ignore[index]
    lines.append(f"- 原文数字：{nums['src']} 个；译文数字：{nums['tgt']} 个")
    if nums["missing"]:
        lines.append(f"- 缺失：{nums['missing']}")
    if nums["extra"]:
        lines.append(f"- 新增：{nums['extra']}")
    if not nums["missing"] and not nums["extra"]:
        lines.append("- 逐段数字多重集一致")
    lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="术语锁定式翻译自检：段落对齐 / 数字 / 占位符 / 术语")
    parser.add_argument("--source", type=Path, help="原文文件（按空行分段）；未提供则只检查双语文件内部一致性")
    parser.add_argument("--translation", type=Path, required=True, help="bilingual.md")
    parser.add_argument("--glossary", type=Path, help="glossary.csv（可选，检查禁用变体）")
    parser.add_argument("--report", type=Path, help="输出 Markdown 报告路径")
    parser.add_argument("--json", type=Path, help="输出 JSON 指标路径")
    args = parser.parse_args(argv)

    if not args.translation.exists():
        print(f"[输入错误] 译文文件不存在: {args.translation}", file=sys.stderr)
        return 2
    if args.source and not args.source.exists():
        print(f"[输入错误] 源文件不存在: {args.source}", file=sys.stderr)
        return 2
    if args.glossary and not args.glossary.exists():
        print(f"[输入错误] 术语表不存在: {args.glossary}", file=sys.stderr)
        return 2

    try:
        result = check(args.source, args.translation, args.glossary)
    except ValueError as exc:
        print(f"[输入错误] {exc}", file=sys.stderr)
        return 2

    report = render_report(result, args.source, args.translation)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report, encoding="utf-8")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "overall": result["overall"],
            "checks": result["checks"],
            "issues": result["issues"],
            "metrics": result["metrics"],
            "segments": [
                {"id": s.seg_id, "src_chars": len(s.src), "tgt_chars": len(s.tgt)}
                for s in result["segments"]  # type: ignore[union-attr]
            ],
        }
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(report)
    print(f"RESULT: {result['overall']}")
    return 1 if result["overall"] == "FAIL" else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
