#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI 端到端：表驱动模式的 list / off / apply / on / revert / 未知开关。"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATCHER = ROOT / "skills" / "zcode-tokenspeed" / "scripts" / "zcode_patcher.py"
sys.path.insert(0, str(ROOT / "tests"))

from test_patcher import build_asar, read_entry  # noqa: E402

ENTRY = "out/renderer/assets/styles-x.js"
BASE = "function a(){return 1}function b(){return 2}const c=()=>3;"
NEW = "function a(){return 11}"
SW = "sw"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _write_table(path: Path) -> None:
    expect = BASE.replace("function a(){return 1}", NEW).encode()
    path.write_text(json.dumps({
        "version": "4.2.0",
        "baseSha": _sha(BASE.encode()),
        "baseBytes": len(BASE.encode()),
        "enhancedSha": _sha(expect),
        "enhancedBytes": len(expect),
        "features": [{
            "id": "k", "name": "k", "switch": SW,
            "ops": [{"old": "function a(){return 1}", "new": NEW,
                     "left": None, "right": None}],
        }],
    }), encoding="utf-8")


class TestCliFeatures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # 真实布局：<resources>/app.asar + <resources>/glm/zcode.cjs
        res = self.root / "resources"
        (res / "glm").mkdir(parents=True)
        (res / "glm" / "zcode.cjs").write_bytes(b"// stub")
        self.asar = res / "app.asar"
        self.target = res / "glm" / "zcode.cjs"
        build_asar(self.asar, {
            "package.json": b'{"version":"4.2.0"}',
            ENTRY: BASE.encode(),
        })
        self.table = self.root / "t.json"
        _write_table(self.table)

    def _cli(self, *args):
        env = dict(os.environ, ZCODE_PATCH_SKIP_RUN_GUARD="1")
        return subprocess.run(
            [sys.executable, str(PATCHER), *args, str(self.root)],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", env=env)

    def test_list_needs_no_install(self):
        r = subprocess.run([sys.executable, str(PATCHER), "--features-list"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("tps_inline", r.stdout)   # 无安装时按版本未知取最新资产

    def test_check_off_apply_on_revert(self):
        base = ["--features-table", str(self.table)]
        r = self._cli("--features", SW, "--features-check", *base)
        self.assertEqual(r.returncode, 11, r.stdout)
        r = self._cli("--features", SW, *base)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn(NEW, read_entry(self.asar, ENTRY).decode())
        r = self._cli("--features", SW, "--features-check", *base)
        self.assertEqual(r.returncode, 0, r.stdout)
        r = self._cli("--features-revert", *base)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(read_entry(self.asar, ENTRY).decode(), BASE)

    def test_check_without_switches_remembers_state(self):
        """`--features-check` 不重复传开关时必须靠 state.json 记住上次装了哪些。"""
        base = ["--features-table", str(self.table)]
        self.assertEqual(self._cli("--features", SW, *base).returncode, 0)
        r = self._cli("--features-check", *base)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self._cli("--features-revert", *base).returncode, 0)
        r = self._cli("--features-check", *base)
        self.assertEqual(r.returncode, 11, r.stdout)

    def test_unknown_switch_is_rejected(self):
        r = self._cli("--features", "nope", "--features-table", str(self.table))
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertIn("nope", r.stdout)   # 子进程 stdout 是 cp936，只断言 ASCII

    def test_check_never_leaks_write_codes(self):
        # 契约：写盘模式用 1–4，--features-check 只许出 0/11/12/13
        bad = self.root / "bad.json"
        data = json.loads(self.table.read_text(encoding="utf-8"))
        data["baseSha"] = "0" * 64
        bad.write_text(json.dumps(data), encoding="utf-8")
        r = self._cli("--features", SW, "--features-table", str(bad))
        self.assertEqual(r.returncode, 3, r.stdout)
        r = self._cli("--features", SW, "--features-check",
                      "--features-table", str(bad))
        self.assertEqual(r.returncode, 13, r.stdout)

    def test_dry_run_leaves_asar_untouched(self):
        r = self._cli("--features", SW, "--dry-run",
                      "--features-table", str(self.table))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(read_entry(self.asar, ENTRY).decode(), BASE)
        self.assertFalse((self.asar.parent / (self.asar.name + ".table.base.js")).exists())


if __name__ == "__main__":
    unittest.main()
