#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清单一致性：plugin.json 开关 ↔ sync.py PATCHES ↔ CLI 参数 ↔ 特性表。

这三处任何一处漏写，用户界面上就会有一个"勾了却没反应"的开关，或者一个
"打了补丁但界面上关不掉"的功能。用测试把三边钉死。
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "zcode-tokenspeed" / "scripts"
PATCHER = SCRIPTS / "zcode_patcher.py"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "tests"))

import patch_table  # noqa: E402
import sync  # noqa: E402
from test_patcher import build_asar  # noqa: E402

PLUGIN = json.loads((ROOT / ".zcode-plugin" / "plugin.json").read_text(encoding="utf-8"))
MARKET = ROOT / "marketplace.json"


class TestManifests(unittest.TestCase):
    def test_every_patch_is_declared_in_plugin_json(self):
        cfg = PLUGIN["userConfig"]
        missing = [k for k, _, _ in sync.PATCHES if k not in cfg]
        self.assertEqual(missing, [], "sync.PATCHES 里有键没在 plugin.json 声明")

    def test_every_declared_switch_is_wired_in_sync(self):
        cfg = set(PLUGIN["userConfig"])
        wired = {k for k, _, _ in sync.PATCHES}
        self.assertEqual(cfg - wired, set(), "plugin.json 声明了没人执行的开关")

    def test_table_switches_are_all_reachable_from_ui(self):
        table = patch_table.load(sorted(
            (ROOT / "skills" / "zcode-tokenspeed" / "assets").glob("features-*.json"))[-1])
        cfg = set(PLUGIN["userConfig"])
        self.assertEqual(set(table.switches()) - cfg, set(),
                         "特性表里的开关在插件界面上勾不到")

    def test_all_patch_flags_are_accepted_by_cli(self):
        """每个开关的 argv 都要能被 argparse 接受（退出码 2 = 参数不认识）。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        res = Path(tmp.name) / "resources"
        (res / "glm").mkdir(parents=True)
        (res / "glm" / "zcode.cjs").write_bytes(b"// stub")
        build_asar(res / "app.asar", {"out/renderer/assets/s-x.js": b"var a=1;"})
        for key, argv, _ in sync.PATCHES:
            with self.subTest(key=key):
                r = subprocess.run(
                    [sys.executable, str(PATCHER), *argv, "--dry-run",
                     "--features-table",
                     str(ROOT / "skills" / "zcode-tokenspeed" / "assets"
                         / "features-4.2.0.json"), str(tmp.name)],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace")
                self.assertNotEqual(r.returncode, 2,
                                    "%s 的参数不被 CLI 接受：%s" % (key, r.stderr))

    def test_version_bumped_and_marketplace_in_sync(self):
        self.assertTrue(PLUGIN["version"].startswith("0.7."),
                        "新功能应升 minor 版本，当前 %s" % PLUGIN["version"])
        if MARKET.is_file():
            m = json.loads(MARKET.read_text(encoding="utf-8"))
            if "version" in m:
                self.assertEqual(m["version"], PLUGIN["version"])


if __name__ == "__main__":
    unittest.main()
