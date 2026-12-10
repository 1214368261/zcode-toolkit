#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""特性表模式：应用 / 幂等 / 还原 / 状态判定 / 版本不匹配。"""

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "zcode-tokenspeed" / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import feature_table as ft  # noqa: E402
import patch_table  # noqa: E402
import zcode_patcher as zp  # noqa: E402
from test_patcher import build_asar, read_entry, quiet  # noqa: E402

ENTRY = "out/renderer/assets/styles-x.js"
BASE = ("function a(){return 1}function b(){return 2}"
        "function c(){return 3}const d=()=>4;const e=()=>5;"
        "function f(){return 6}const g=()=>7;const h=()=>8;")
OLD = "function a(){return 1}"
NEW = "function a(){return 11}"


def _table(base_sha="", enhanced_sha=None, enhanced_bytes=None, version="4.2.0",
           base_bytes=None, old=OLD, new=NEW):
    feat = patch_table.Feature(id="k", name="k", switch="sw",
                               ops=(patch_table.Op(old, new, "", ""),))
    expect = BASE.replace(old, new).encode()
    return patch_table.Table(
        version=version, base_sha=base_sha or ft.sha256(BASE.encode()),
        base_bytes=len(BASE.encode()) if base_bytes is None else base_bytes,
        enhanced_sha=ft.sha256(expect) if enhanced_sha is None else enhanced_sha,
        enhanced_bytes=len(expect) if enhanced_bytes is None else enhanced_bytes,
        features=(feat,))


class TestFeatureTable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.asar = Path(self.tmp.name) / "app.asar"
        build_asar(self.asar, {
            "package.json": b'{"version":"4.2.0"}',
            ENTRY: BASE.encode(),
            "out/main/index.js": b"x" * 99999,
            "out/renderer/assets/index-abc.js": b"y" * 100,
        })

    def _run(self, table, **kw):
        kw.setdefault("check", False)
        kw.setdefault("revert", False)
        kw.setdefault("dry_run", False)
        kw.setdefault("version", "4.2.0")
        return quiet(ft.run_one, self.asar, table, ["sw"], **kw)

    def test_entry_chosen_is_renderer_asset(self):
        header, _ = zp._read_asar_header(self.asar)
        self.assertEqual(ft.patch_engine.choose_entry(ft.entry_candidates(header)),
                         ENTRY)

    def test_apply_then_idempotent_then_revert(self):
        table = _table()
        self.assertEqual(self._run(table), ft.EXIT_OK)
        got = read_entry(self.asar, ENTRY).decode()
        self.assertIn(NEW, got)
        self.assertTrue(ft.base_path(self.asar).is_file())
        self.assertEqual(ft.sha256(ft.base_path(self.asar).read_bytes()),
                         table.base_sha)
        self.assertEqual(self._run(table), ft.EXIT_OK)      # 第二次：无需改动
        self.assertEqual(read_entry(self.asar, ENTRY).decode(), got)
        self.assertEqual(self._run(table, revert=True), ft.EXIT_OK)
        self.assertEqual(read_entry(self.asar, ENTRY).decode(), BASE)

    def test_check_reports_off_then_on(self):
        table = _table()
        self.assertEqual(self._run(table, check=True), ft.CHECK_OFF)
        self._run(table)
        self.assertEqual(self._run(table, check=True), ft.CHECK_ON)

    def test_check_stale_when_third_party_edit(self):
        table = _table()
        self._run(table)
        zp._repack_asar(self.asar, {ENTRY: b"totally different"}, set())
        self.assertEqual(self._run(table, check=True), ft.CHECK_STALE)

    def test_version_mismatch_refused(self):
        table = _table(base_sha="f" * 64)
        self.assertEqual(self._run(table), ft.EXIT_NO_TABLE)
        self.assertEqual(read_entry(self.asar, ENTRY).decode(), BASE)

    def test_dry_run_does_not_write(self):
        self.assertEqual(self._run(_table(), dry_run=True), ft.EXIT_OK)
        self.assertEqual(read_entry(self.asar, ENTRY).decode(), BASE)

    def test_bad_enhanced_sha_blocks_write(self):
        table = _table(enhanced_sha="b" * 64, enhanced_bytes=1)
        self.assertEqual(self._run(table), ft.EXIT_INTEGRITY)
        self.assertEqual(read_entry(self.asar, ENTRY).decode(), BASE)


if __name__ == "__main__":
    unittest.main()
