#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定位算法：三分支、打分、平票即失配。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "zcode-tokenspeed" / "scripts"))

import patch_engine as eng  # noqa: E402
from patch_table import Op  # noqa: E402

RIGHT = "RIGHT_ANCHOR_CONTEXT_0123456789"  # 30 字符，>= MIN_ANCHOR_LEN


class TestLocate(unittest.TestCase):
    def test_replace_unique(self):
        text = "aaa" + "0123456789abcdef" + "zzz"
        op = Op(old="0123456789abcdef", new="X", left="", right="")
        self.assertEqual(eng.locate(text, op, op.old), 3)

    def test_replace_missing(self):
        op = Op(old="NOT_PRESENT_ANYWHERE", new="X", left="", right="")
        self.assertEqual(eng.locate("hello", op, op.old), -1)

    def test_replace_ambiguous_without_context_is_refused(self):
        # 两处相同 needle，左右上下文都不匹配 → 打分相同 → 平票 → -1
        op = Op(old="DUPLICATED_NEEDLE", new="X", left="", right="")
        text = "DUPLICATED_NEEDLE|DUPLICATED_NEEDLE"
        self.assertEqual(eng.locate(text, op, op.old), -1)

    def test_replace_ambiguous_resolved_by_context(self):
        # 两处相同 needle；上下文各 24 字符（MIN_SCORE=24，短了永远不达标）
        left, right = "L" * 24, "R" * 24
        needle = "DUPLICATED_NEEDLE_16CH"
        op = Op(old=needle, new="X", left=left, right=right)
        text = left + needle + right + "|" + "Q" * 24 + needle + "zzz"
        self.assertEqual(eng.locate(text, op, op.old), len(left))

    def test_insert_by_unique_right_anchor(self):
        op = Op(old="", new="INSERTED", left="", right=RIGHT)
        text = "prefix" + RIGHT + "suffix"
        self.assertEqual(eng.locate(text, op, ""), 6)

    def test_insert_duplicate_right_anchor_scored_by_left(self):
        left_ctx, right_ctx = "L" * 24, "R" * 24
        op = Op(old="", new="I", left=left_ctx, right=right_ctx)
        text = "noise" + right_ctx + "|" + left_ctx + right_ctx + "tail"
        # 第二处右锚点左侧紧邻 24 个 L，打分 24 达标；第一处只有 "noise"
        self.assertEqual(eng.locate(text, op, ""),
                         text.index(left_ctx + right_ctx) + len(left_ctx))

    def test_insert_missing(self):
        op = Op(old="", new="I", left="", right=RIGHT)
        self.assertEqual(eng.locate("nothing here", op, ""), -1)


if __name__ == "__main__":
    unittest.main()
