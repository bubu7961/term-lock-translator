#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_translation.py 的回归测试（python -m unittest discover -s tests -v）"""

import shutil
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_translation as ct  # noqa: E402


def write_bilingual(path: Path, segments):
    lines = ["# 测试文档", "", "## 术语表", "", "## 双语正文", ""]
    for seg_id, src, tgt in segments:
        lines += [f"#### {seg_id}", f"**原文**：{src}", f"**译文**：{tgt}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


class CheckerTests(unittest.TestCase):
    def setUp(self):
        # 放在工作区内，避免 Windows 沙箱禁止写系统临时目录
        self.tmp_dir = Path(__file__).resolve().parent / ".tmp" / uuid4().hex
        self.tmp_dir.mkdir(parents=True)
        self.root = self.tmp_dir
        self.src = self.root / "src.txt"
        self.bi = self.root / "bilingual.md"

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def run_check(self, source_text, segments, glossary=None):
        self.src.write_text(source_text, encoding="utf-8")
        write_bilingual(self.bi, segments)
        gl = None
        if glossary:
            gl = self.root / "glossary.csv"
            gl.write_text(glossary, encoding="utf-8")
        return ct.check(self.src, self.bi, gl)

    def test_clean_translation_passes(self):
        result = self.run_check(
            "Catalyst A gave 85% yield at 25 °C.\n\nNo side product was found.",
            [
                ("P0001", "Catalyst A gave 85% yield at 25 °C.", "催化剂 A 在 25 °C 下给出 85% 的收率。"),
                ("P0002", "No side product was found.", "未发现副产物。"),
            ],
        )
        self.assertEqual(result["overall"], "PASS")

    def test_missing_paragraph_fails(self):
        result = self.run_check(
            "First paragraph.\n\nSecond paragraph.\n\nThird paragraph.",
            [
                ("P0001", "First paragraph.", "第一段。"),
                ("P0002", "Second paragraph.", "第二段。"),
            ],
        )
        self.assertEqual(result["overall"], "FAIL")
        self.assertEqual(result["checks"][0]["result"], "FAIL")

    def test_id_gap_fails(self):
        result = self.run_check(
            "First.\n\nSecond.",
            [
                ("P0001", "First.", "第一。"),
                ("P0003", "Second.", "第二。"),
            ],
        )
        self.assertEqual(result["checks"][0]["result"], "FAIL")

    def test_missing_number_fails(self):
        result = self.run_check(
            "We achieved 85% conversion at 25 °C.",
            [("P0001", "We achieved 85% conversion at 25 °C.", "我们在 25 °C 下实现了转化。")],
        )
        self.assertEqual(result["overall"], "FAIL")
        missing = [m["number"] for m in result["metrics"]["numbers"]["missing"]]
        self.assertIn("85%", missing)

    def test_number_format_equivalent_passes(self):
        result = self.run_check(
            "The compound weighed 1,024 Da.",
            [("P0001", "The compound weighed 1,024 Da.", "该化合物重 1024 Da。")],
        )
        self.assertEqual(result["metrics"]["numbers"]["missing"], [])

    def test_placeholder_leftover_fails(self):
        result = self.run_check(
            "Yield was 85%.",
            [("P0001", "Yield was 85%.", "收率为 ⟦N001⟧。")],
        )
        self.assertEqual(result["overall"], "FAIL")
        self.assertTrue(result["metrics"]["placeholders"]["leftover"])

    def test_negation_loss_warns(self):
        result = self.run_check(
            "The catalyst did not work.",
            [("P0001", "The catalyst did not work.", "该催化剂工作正常。")],
        )
        self.assertEqual(result["overall"], "WARN")
        self.assertTrue(result["metrics"]["negation_gaps"])

    def test_glossary_forbidden_variant_fails(self):
        glossary = (
            "id,source_term,target_term,pos,domain,freq,status,evidence,forbidden_variants,note\n"
            "T01,catalyst,催化剂,n.,化学,2,locked,P0001,触媒|催化媒介,\n"
        )
        result = self.run_check(
            "The catalyst works.",
            [("P0001", "The catalyst works.", "该触媒有效。")],
            glossary=glossary,
        )
        self.assertEqual(result["overall"], "FAIL")
        self.assertEqual(result["checks"][-1]["id"], "C6")

    def test_unit_loss_warns(self):
        result = self.run_check(
            "Incubated at 37 °C for 2 h.",
            [("P0001", "Incubated at 37 °C for 2 h.", "在 37 下孵育 2 小时。")],
        )
        self.assertEqual(result["overall"], "WARN")
        self.assertTrue(result["metrics"]["units_missing"])

    def test_numbered_source_md_parses(self):
        result = self.run_check(
            "#### P0001\nFirst 85%.\n\n#### P0002\nSecond 25 °C.\n",
            [
                ("P0001", "First 85%.", "第一 85%。"),
                ("P0002", "Second 25 °C.", "第二 25 °C。"),
            ],
        )
        self.assertEqual(result["metrics"]["segments"], 2)
        self.assertEqual(result["overall"], "PASS")


if __name__ == "__main__":
    unittest.main()
