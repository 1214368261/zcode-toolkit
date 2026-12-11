#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""表加载与校验：好表通过、坏表必须报错且错误信息含定位信息。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "zcode-tokenspeed" / "scripts"))

import patch_table  # noqa: E402

ASSET = ROOT / "skills" / "zcode-tokenspeed" / "assets" / "features-4.2.0.json"


def _write(tmp, obj):
    p = Path(tmp) / "t.json"
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return p


class TestPatchTable(unittest.TestCase):
    def test_load_real_asset(self):
        t = patch_table.load(ASSET)
        self.assertEqual(t.version, "4.2.0")
        self.assertEqual(len(t.features), 21)
        self.assertEqual(len(t.switches()), 6)

    def test_for_switches_filters(self):
        t = patch_table.load(ASSET)
        got = t.for_switches({"tps_inline"})
        self.assertEqual([f.id for f in got], ["tps"])

    def test_unknown_switch_is_not_an_error(self):
        t = patch_table.load(ASSET)
        self.assertEqual(t.for_switches({"nope"}), [])

    def test_reject_bad_sha(self):
        obj = json.loads(ASSET.read_text(encoding="utf-8"))
        obj["baseSha"] = "xyz"
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(patch_table.TableError) as cm:
                patch_table.load(_write(d, obj))
        self.assertIn("baseSha", str(cm.exception))

    def test_reject_short_old(self):
        obj = json.loads(ASSET.read_text(encoding="utf-8"))
        obj["features"][0]["ops"][0] = {"old": "abc", "new": "zzz", "left": "", "right": ""}
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(patch_table.TableError) as cm:
                patch_table.load(_write(d, obj))
        self.assertIn("old 太短", str(cm.exception))

    def test_reject_insert_without_right_anchor(self):
        obj = json.loads(ASSET.read_text(encoding="utf-8"))
        obj["features"][0]["ops"][0] = {"old": "", "new": "zzz", "left": "", "right": "short"}
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(patch_table.TableError) as cm:
                patch_table.load(_write(d, obj))
        self.assertIn("right 锚点太短", str(cm.exception))

    def test_reject_duplicate_feature_id(self):
        obj = json.loads(ASSET.read_text(encoding="utf-8"))
        obj["features"].append(dict(obj["features"][0]))
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(patch_table.TableError) as cm:
                patch_table.load(_write(d, obj))
        self.assertIn("重复", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
