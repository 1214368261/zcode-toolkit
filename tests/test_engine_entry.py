#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""入口选择：只在 out/renderer/assets/ 里挑最大的非 .map 文件。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "zcode-tokenspeed" / "scripts"))

import patch_engine as eng  # noqa: E402

STYLES = "out/renderer/assets/styles-CcuRr74i.js"


class TestChooseEntry(unittest.TestCase):
    def test_picks_largest_renderer_asset(self):
        cands = [
            (STYLES, 7200000),
            ("out/renderer/assets/index-abc.js", 120000),
            ("out/renderer/assets/shim-def.js", 90000),
        ]
        self.assertEqual(eng.choose_entry(cands), STYLES)

    def test_ignores_not_renderer_and_maps(self):
        cands = [
            ("out/main/index.js", 9999999),                       # 不在 renderer/assets
            (STYLES + ".map", 9999999),                           # sourcemap
            ("out/renderer/assets/styles-x.js", 42),              # 唯一合法项
        ]
        self.assertEqual(eng.choose_entry(cands),
                         "out/renderer/assets/styles-x.js")

    def test_raises_when_empty(self):
        with self.assertRaises(eng.EntryNotFound):
            eng.choose_entry([])
        with self.assertRaises(eng.EntryNotFound):
            eng.choose_entry([("out/main/index.js", 10),
                              (STYLES + ".map", 10)])


if __name__ == "__main__":
    unittest.main()
