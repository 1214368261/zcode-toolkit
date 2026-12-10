#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""应用语义：先 old 后 new、幂等、失配不猜、子集重放确定性、产物校验。"""

import hashlib
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "zcode-tokenspeed" / "scripts"))

import patch_engine as eng  # noqa: E402
from patch_table import Feature, Op, Table  # noqa: E402

BASE = "0123456789ABCDEF" + "RIGHT_ANCHOR_CONTEXT_0123456789" + "TAIL_0123456789"


def _feature(fid="f1", ops=()):
    return Feature(id=fid, name=fid, switch="sw", ops=tuple(ops))


class _Stub:
    """只提供 features 的最小球桩：full=False 时不读哈希字段。"""

    features = ()


class TestApply(unittest.TestCase):
    def test_replace_applied_then_skipped(self):
        f = _feature(ops=[Op("0123456789ABCDEF", "REPLACED", "", "")])
        text1, out1 = eng.apply_feature(BASE, f)
        self.assertTrue(out1.ok())
        self.assertIn("REPLACED", text1)
        text2, out2 = eng.apply_feature(text1, f)
        self.assertTrue(out2.ok())
        self.assertEqual(out2.ops[0].action, "skipped")
        self.assertEqual(text1, text2)

    def test_insert_applied_once(self):
        op = Op("", "INS_", "", "RIGHT_ANCHOR_CONTEXT_0123456789")
        f = _feature(ops=[op])
        text1, out1 = eng.apply_feature(BASE, f)
        self.assertTrue(out1.ok())
        self.assertEqual(text1.count("INS_"), 1)
        text2, out2 = eng.apply_feature(text1, f)
        self.assertEqual(text2, text1)
        self.assertEqual(out2.ops[0].action, "skipped")

    def test_insert_not_duplicated_when_new_already_present(self):
        # 幂等：new 已在文本里时插入型 op 必须 skipped，不能再插一次
        op = Op("", "INS_", "", "RIGHT_ANCHOR_CONTEXT_0123456789")
        pre = BASE.replace("0123456789ABCDEF", "0123456789ABCDEF" + "INS_")
        text, out = eng.apply_feature(pre, _feature(ops=[op]))
        self.assertEqual(text, pre)
        self.assertEqual(out.ops[0].action, "skipped")

    def test_misfit_is_audible(self):
        f = _feature(ops=[Op("NO_SUCH_STRING_HERE", "X", "", "")])
        text, out = eng.apply_feature(BASE, f)
        self.assertFalse(out.ok())
        self.assertEqual(out.ops[0].action, "failed")
        self.assertEqual(text, BASE)

    def test_apply_table_subset_is_deterministic(self):
        f1 = _feature("a", [Op("0123456789ABCDEF", "MARK_A_", "", "")])
        f2 = _feature("b", [Op("TAIL_0123456789", "MARK_B_", "", "")])
        r1 = eng.apply_table(BASE, [f1])
        r2 = eng.apply_table(BASE, [f1, f2])
        self.assertEqual(r1.text.count("MARK_A_"), 1)
        self.assertIn("TAIL_0123456789", r1.text)
        self.assertIn("MARK_B_", r2.text)
        self.assertEqual(eng.apply_table(BASE, [f1]).text, r1.text)

    def test_verify_detects_backtick_parity_change(self):
        # 真实 bundle 的反引号本来就是奇数，只能判"奇偶性有没有被本表翻转"
        base = "`a` + `b`"
        self.assertEqual(eng.verify(base + "`c`", _Stub(), [], base), [])
        problems = eng.verify(base + "`c", _Stub(), [], base)
        self.assertTrue(any("反引号" in p for p in problems))

    def test_verify_detects_paren_drift(self):
        base = "f(1)g(2)"
        self.assertEqual(eng.verify("f(1,3)g(2)", _Stub(), [], base), [])
        problems = eng.verify("f((1)g(2)", _Stub(), [], base)
        self.assertTrue(any("圆括号" in p for p in problems))

    def test_verify_reports_missing_new(self):
        f = _feature(ops=[Op("0123456789ABCDEF", "REPLACED_SIGNATURE_XXXX", "", "")])
        text, _ = eng.apply_feature(BASE, f)
        self.assertEqual(eng.verify(text, _Stub(), [f]), [])
        self.assertTrue(eng.verify(BASE, _Stub(), [f]))

    def test_verify_check_sha_compares_table_hashes(self):
        f = _feature(ops=[Op("0123456789ABCDEF", "REPLACED", "", "")])
        text, _ = eng.apply_feature(BASE, f)
        good = Table(
            version="x", base_sha="a" * 64, base_bytes=len(BASE.encode()),
            enhanced_sha=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            enhanced_bytes=len(text.encode("utf-8")), features=(f,))
        self.assertEqual(eng.verify(text, good, [f], check_sha=True), [])
        bad = Table(
            version="x", base_sha="a" * 64, base_bytes=len(BASE.encode()),
            enhanced_sha="b" * 64, enhanced_bytes=1, features=(f,))
        problems = eng.verify(text, bad, [f], check_sha=True)
        self.assertTrue(any("enhancedSha" in p for p in problems))
        self.assertTrue(any("enhancedBytes" in p for p in problems))

if __name__ == "__main__":
    unittest.main()
