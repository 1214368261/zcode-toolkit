#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""agent_heap_8g（宿主 Agent 独立 Node 8G 内存堆）补丁单元测试。"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "skills" / "zcode-tokenspeed" / "scripts"
sys.path.insert(0, str(_SCRIPTS))
sys.path.insert(0, str(_ROOT / "tests"))

import agent_heap_patch as ahp  # noqa: E402
import zcode_patcher as zp  # noqa: E402
from test_patcher import build_asar  # noqa: E402

STOCK_IDS = {"fn": "Dl", "p": "t", "cl": "Cl", "ne": "nE", "ie": "iE", "ae": "aE", "se": "sE"}
STOCK_351 = (
    b'function Dl(t){let e=process.env.ZCODE_AGENT_SERVER_COMMAND?.trim();'
    b'if(e)return Cl({command:e,args:nE(process.env.ZCODE_AGENT_SERVER_ARGS_JSON)??["app-server","--stdio"],'
    b'cwd:process.env.ZCODE_AGENT_SERVER_CWD?.trim()||t.workspacePath},t.presentationSurface);'
    b'let r=iE(t)??aE(t);return Cl(r?{...r,supportsStorageStartup:!0}:sE(t),t.presentationSurface)}'
)


def _entry_source(fn_js: bytes) -> bytes:
    return (
        b'const X=1;function keep(){return "{nested}"}/*{*/'
        + fn_js
        + b';export{Dl as resolveAgentCommand};'
    )


class TestAgentHeapPatch(unittest.TestCase):
    def setUp(self):
        patcher = __import__("unittest.mock", fromlist=["patch"]).patch.object(ahp, "_cleanup_manual_env_overrides", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "install"
        self.res = self.root / "resources"
        (self.res / "glm").mkdir(parents=True)
        (self.res / "glm" / "zcode.cjs").write_bytes(b"// stub")
        self.host_rel = "out/host/chunk-TEST.js"
        self.other_rel = "out/renderer/assets/index-test.js"
        self.other_bytes = b"console.log('other untouched');"
        self.asar = self.res / "app.asar"
        build_asar(self.asar, {
            self.host_rel: _entry_source(STOCK_351),
            self.other_rel: self.other_bytes,
        })

    def _read_host(self):
        raw, header, data_start = zp._asar_header_raw(self.asar)
        ent = zp._asar_find_entry(header, self.host_rel)
        self.assertIsNotNone(ent)
        return zp._asar_entry_bytes(raw, data_start, ent)

    def test_build_stock_exact_bytes(self):
        self.assertEqual(ahp.build_stock(STOCK_IDS), STOCK_351)
        ids = dict(STOCK_IDS, fn="X9", cl="Qa")
        rebuilt = ahp.build_stock(ids)
        start, end, got = ahp._extract_dl(_entry_source(rebuilt))
        self.assertEqual(got["cl"], "Qa")
        self.assertEqual(got["fn"], "X9")
        self.assertEqual(ahp.build_stock(got), rebuilt)

    def test_off_apply_on_idempotent_revert(self):
        self.assertTrue(ahp.process_agent_heap(self.asar, check_only=True, revert=False, zp=zp))
        # 应用插件补丁
        self.assertTrue(ahp.process_agent_heap(self.asar, check_only=False, revert=False, zp=zp))
        self.assertTrue(ahp.process_agent_heap(self.asar, check_only=True, revert=False, zp=zp))
        body_after = self._read_host()
        self.assertIn(ahp.HEAP_MARKER, body_after)
        # 幂等：第二次 apply 内容不变
        before_second = body_after
        self.assertTrue(ahp.process_agent_heap(self.asar, check_only=False, revert=False, zp=zp))
        self.assertEqual(self._read_host(), before_second)
        # 无关条目完全不变
        raw, header, ds = zp._asar_header_raw(self.asar)
        ent = zp._asar_find_entry(header, self.other_rel)
        self.assertEqual(zp._asar_entry_bytes(raw, ds, ent), self.other_bytes)
        # 还原回官方原版 351B 字节
        self.assertTrue(ahp.process_agent_heap(self.asar, check_only=False, revert=True, zp=zp))
        self.assertTrue(ahp.process_agent_heap(self.asar, check_only=True, revert=False, zp=zp))
        self.assertIn(STOCK_351, self._read_host())

    def test_dry_run_does_not_touch_disk(self):
        before = self.asar.read_bytes()
        self.assertTrue(ahp.process_agent_heap(self.asar, check_only=False, revert=False, dry_run=True, zp=zp))
        self.assertEqual(self.asar.read_bytes(), before)

    def test_not_applicable_entry_returns_true_without_na_word_failure(self):
        build_asar(self.asar, {"out/host/other.js": b"var a=1;"})
        self.assertTrue(ahp.process_agent_heap(self.asar, check_only=True, revert=False, zp=zp))

    def test_cli_dry_run_accepts_flag_and_lists_in_summary(self):
        env = dict(os.environ, ZCODE_PATCH_SKIP_RUN_GUARD="1", PYTHONIOENCODING="utf-8")
        r = subprocess.run(
            [sys.executable, str(_SCRIPTS / "zcode_patcher.py"), "--agent-heap-8g", "--dry-run", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("合计 1 项：成功 1，失败 0", r.stdout)
        # CLI 真实写入测试（假目录 + 跳过运行守卫）
        r2 = subprocess.run(
            [sys.executable, str(_SCRIPTS / "zcode_patcher.py"), "--agent-heap-8g", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120,
        )
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn(ahp.HEAP_MARKER.decode(), self._read_host().decode("utf-8"))

    @unittest.skipUnless(shutil.which("node"), "需要本机 node 执行 JS 行为验证")
    def test_patched_dl_spawns_standalone_node_with_8g_heap_and_keeps_storage(self):
        patched = ahp.build_patched(STOCK_IDS).decode("utf-8")
        tmp = Path(self._tmp.name)
        fake_entry = tmp / "probe.js"
        fake_entry.write_text(
            'const v8=require("node:v8");'
            'console.log(JSON.stringify({limit:v8.getHeapStatistics().heap_size_limit,runAsNode:process.env.ELECTRON_RUN_AS_NODE||null}));',
            encoding="utf-8",
        )
        harness = tmp / "harness.js"
        harness.write_text(
            'const vm=require("node:vm"),cp=require("node:child_process");'
            f'const src={json.dumps(patched)},entry={json.dumps(fake_entry.as_posix())};'
            'function mk(extra){'
            '  const ctx={process:{env:Object.assign({},process.env,extra||{}),platform:process.platform,getBuiltinModule:process.getBuiltinModule.bind(process)},console:console,'
            '  iE:(t)=>({command:"electron-should-be-replaced",args:[entry,"app-server","--stdio"],storagePreparationEntry:entry,cwd:t.workspacePath,env:{ELECTRON_RUN_AS_NODE:"1"}}),'
            '  aE:()=>null,sE:()=>null,'
            '  Cl:(t,s)=>{if(!t||s!=="desktop")return t;return Object.assign({},t,{args:[...t.args,"--surface","desktop"]});},'
            '  nE:(s)=>JSON.parse(s)};'
            '  vm.runInNewContext(src,ctx);return vm.runInContext("Dl",ctx);}'
            'const d1=mk({ZCODE_AGENT_SERVER_COMMAND:""})({workspacePath:"/w",presentationSurface:"desktop"});'
            'console.log("CMD="+JSON.stringify({command:d1.command,storage:d1.storagePreparationEntry,ok:d1.supportsStorageStartup}));'
            'const cleanArgs=d1.args.filter(a=>a!=="--surface"&&a!=="desktop");'
            'const r=cp.spawnSync(d1.command,cleanArgs,{env:d1.env,encoding:"utf8"});'
            'console.log("SPAWN="+r.stdout.trim());'
            'const d2=mk({ZCODE_AGENT_SERVER_COMMAND:"/custom/agent",ZCODE_AGENT_SERVER_ARGS_JSON:"[\\"--custom\\"]"})("x");'
            'console.log("EXPLICIT="+d2.command);'
            'const d3=mk({ZCODE_AGENT_SERVER_COMMAND:"",ZCODE_AGENT_NODE_BIN:"/no/such/node",PATH:"/no/such/dir",NVM_SYMLINK:"/no/such/nvm",ProgramFiles:"/no/such/pf"})({workspacePath:"/w"});'
            'console.log("FALLBACK="+d3.command+"|"+d3.env.ELECTRON_RUN_AS_NODE);',
            encoding="utf-8",
        )
        env = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
        r = subprocess.run([shutil.which("node"), str(harness)], capture_output=True,
                           text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = {line.split("=", 1)[0]: line.split("=", 1)[1] for line in r.stdout.splitlines() if "=" in line}
        cmd_info = json.loads(lines["CMD"])
        self.assertTrue(cmd_info["ok"])
        self.assertTrue(os.path.isfile(cmd_info["storage"]))
        self.assertNotEqual(cmd_info["command"], "electron-should-be-replaced")
        spawn_info = json.loads(lines["SPAWN"])
        self.assertGreaterEqual(spawn_info["limit"], 8192 * 1024 * 1024)
        self.assertIsNone(spawn_info["runAsNode"])
        self.assertEqual(lines["EXPLICIT"], "/custom/agent")
        self.assertEqual(lines["FALLBACK"], "electron-should-be-replaced|1")

    @unittest.skipUnless(shutil.which("node"), "需要本机 node 执行探针脚本验证")
    def test_node_probe_checks_is_transaction_and_handles_missing_module(self):
        real = subprocess.run(
            [shutil.which("node"), "--no-warnings", "-e", ahp._NODE_PROBE_JS],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
        probe_own = (
            "const {DatabaseSync}=require('node:sqlite');const d=new DatabaseSync(':memory:');"
            "process.stdout.write(('isTransaction' in d)?'1':'0');d.close();"
        )
        expected = subprocess.run(
            [shutil.which("node"), "--no-warnings", "-e", probe_own],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        ).stdout
        self.assertEqual(real.stdout.strip(), expected)

        harness_js = (
            f"const probe={json.dumps(ahp._NODE_PROBE_JS)};"
            "function run(fakeRequire){let out='';new Function('require','process',probe)("
            "fakeRequire,{stdout:{write:s=>{out+=String(s)}}});return out.trim();}"
            "class Modern{constructor(){this.isTransaction=false}close(){}}"
            "class Legacy{close(){}}"
            "process.stdout.write(JSON.stringify({"
            "modern:run(()=>({DatabaseSync:Modern})),"
            "legacy:run(()=>({DatabaseSync:Legacy})),"
            "noSqlite:run(()=>{throw new Error('Cannot find module node:sqlite')})"
            "}));"
        )
        r = subprocess.run([shutil.which("node"), "-e", harness_js],
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        res = json.loads(r.stdout.strip())
        self.assertEqual(res, {"modern": "1", "legacy": "0", "noSqlite": "0"})

    def test_patched_dl_falls_back_to_electron_when_candidate_lacks_is_transaction(self):
        patched = ahp.build_patched(STOCK_IDS).decode("utf-8")
        tmp = Path(self._tmp.name)
        fake_node = tmp / "old-node" / "node.exe"
        fake_node.parent.mkdir(parents=True, exist_ok=True)
        fake_node.write_bytes(b"MZ fake")
        harness = tmp / "probe-gate.js"
        harness.write_text(
            'const vm=require("node:vm");'
            f'const src={json.dumps(patched)},fakeNode={json.dumps(fake_node.as_posix())};'
            'function resolve(probeStdout){'
            '  const realCbm=process.getBuiltinModule.bind(process);'
            '  const ctx={process:{env:{ZCODE_AGENT_NODE_BIN:fakeNode,PATH:"",NVM_SYMLINK:""},platform:process.platform,'
            '    getBuiltinModule:(n)=>n==="node:child_process"?{spawnSync:()=>({status:0,stdout:probeStdout})}:realCbm(n)},console:console,'
            '    iE:()=>({command:"electron-native",args:["zcode.cjs","app-server","--stdio"],env:{ELECTRON_RUN_AS_NODE:"1"}}),'
            '    aE:()=>null,sE:()=>({command:"electron-native",args:[],env:{ELECTRON_RUN_AS_NODE:"1"}}),'
            '    Cl:(t)=>t,nE:()=>null};'
            '  vm.runInNewContext(src,ctx);'
            '  return vm.runInContext("Dl",ctx)({workspacePath:"/w",presentationSurface:"desktop"});}'
            'console.log(JSON.stringify({legacy:resolve("0"),modern:resolve("1")}));',
            encoding="utf-8",
        )
        r = subprocess.run([shutil.which("node"), str(harness)], capture_output=True,
                           text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        res = json.loads(r.stdout.strip())
        self.assertEqual(res["legacy"]["command"], "electron-native")
        self.assertEqual(res["legacy"]["env"]["ELECTRON_RUN_AS_NODE"], "1")
        self.assertEqual(res["modern"]["command"], fake_node.as_posix())
        self.assertIn("--max-old-space-size=8192", res["modern"]["args"])
        self.assertNotIn("ELECTRON_RUN_AS_NODE", res["modern"]["env"])




import unittest.mock as mock


class TestManualEnvCleanup(unittest.TestCase):
    """插件打上 8G 补丁后必须清掉旧手工环境变量，防止绕过插件 storagePreparationEntry。"""

    def test_cleanup_deletes_expected_keys_and_survives_errors(self):
        fake_key = object()
        fake_winreg = mock.MagicMock()
        fake_winreg.HKEY_CURRENT_USER = 0x80000001
        fake_winreg.KEY_SET_VALUE = 2
        fake_winreg.KEY_QUERY_VALUE = 1
        fake_winreg.OpenKey.return_value.__enter__.return_value = fake_key
        fake_winreg.DeleteValue.side_effect = [None, FileNotFoundError(), None]
        fake_user32 = mock.MagicMock()
        fake_ctypes = mock.MagicMock()
        fake_ctypes.windll.user32 = fake_user32
        fake_ctypes.byref.return_value = None
        fake_ctypes.c_ulong.return_value = 0
        with mock.patch.dict("sys.modules", {"winreg": fake_winreg, "ctypes": fake_ctypes}):
            with mock.patch.object(ahp.os, "name", "nt"):
                ahp._cleanup_manual_env_overrides()
        names = [c.args[1] for c in fake_winreg.DeleteValue.call_args_list]
        self.assertEqual(names, [
            "ZCODE_AGENT_SERVER_COMMAND",
            "ZCODE_AGENT_SERVER_ARGS_JSON",
            "ZCODE_AGENT_SERVER_CWD",
        ])


if __name__ == "__main__":
    unittest.main()
