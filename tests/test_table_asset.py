#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""资产表结构验收：哈希、体量、op 分类、开关覆盖。"""

import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / "skills" / "zcode-tokenspeed" / "assets" / "features-4.2.0.json"
SWITCHES = {
    "tps_inline", "ctx_panel", "file_open",
    "sidebar_project", "composer_badge", "session_actions",
}


class TestTableAsset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = json.loads(ASSET.read_text(encoding="utf-8"))

    def test_version_and_hashes(self):
        self.assertEqual(self.t["version"], "4.2.0")
        self.assertEqual(len(self.t["baseSha"]), 64)
        self.assertEqual(len(self.t["enhancedSha"]), 64)
        self.assertEqual(self.t["baseBytes"], 7322185)
        self.assertEqual(self.t["enhancedBytes"], 7345471)

    def test_feature_and_op_counts(self):
        feats = self.t["features"]
        self.assertEqual(len(feats), 21)
        self.assertEqual(sum(len(f["ops"]) for f in feats), 50)

    def test_every_feature_has_known_switch(self):
        for f in self.t["features"]:
            self.assertIn(f["switch"], SWITCHES, f["id"])

    def test_op_kind_invariants(self):
        for f in self.t["features"]:
            for op in f["ops"]:
                if op["old"]:
                    self.assertGreaterEqual(len(op["old"]), 8, f["id"])
                    self.assertNotEqual(op["old"], op["new"], f["id"])
                else:
                    self.assertGreaterEqual(len(op["right"][:70]), 20, f["id"])

    def test_ids_unique_and_slug(self):
        ids = [f["id"] for f in self.t["features"]]
        self.assertEqual(len(ids), len(set(ids)))
        for i in ids:
            self.assertRegex(i, r"^[A-Za-z][A-Za-z0-9_]*$")


if __name__ == "__main__":
    unittest.main()
