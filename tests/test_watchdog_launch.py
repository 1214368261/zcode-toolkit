#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看护启动器验收：任务名派生、命令行拼装、参数剔除、计划任务自清理、可移植性。

这些用例全部离线：不注册真实计划任务、不启动任何进程，``subprocess`` 一律被替换。
"""

import io
import os
import re
import sys
import tempfile
import tokenize
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "zcode-tokenspeed" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import watchdog_launch as wl  # noqa: E402


class _FakeProc:
    def __init__(self, returncode: int = 0):
        self.returncode = returncode
        self.stdout = ""
        self.stderr = ""


class TestTaskName(unittest.TestCase):
    def test_stable_and_scoped(self):
        a = wl.task_name(Path("/x/plugins/one"))
        b = wl.task_name(Path("/x/plugins/one"))
        c = wl.task_name(Path("/x/plugins/two"))
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_charset_and_cap(self):
        name = wl.task_name(Path("/" + "很长的中文路径/" * 60))
        self.assertTrue(name.startswith(wl.TASK_PREFIX + "-"))
        self.assertLessEqual(len(name), wl.TASK_NAME_MAX)
        self.assertRegex(name, r"^[A-Za-z0-9_-]+$")


class TestPowerShellLiteral(unittest.TestCase):
    def test_doubles_single_quotes(self):
        self.assertEqual(wl._ps_literal("a'b"), "a''b")
        self.assertEqual(wl._ps_literal("C:\\a b\\c"), "C:\\a b\\c")


class TestInterpreterArgLine(unittest.TestCase):
    def test_script_quoted_and_spaced_args_quoted(self):
        line = wl._interpreter_arg_line(Path(r"C:\a b\watch.py"), ["--want=x=on", "--name=a b"])
        self.assertEqual(line, r'"C:\a b\watch.py" --want=x=on "--name=a b"')
        self.assertNotIn("/c", line)


class TestConsolelessPython(unittest.TestCase):
    def test_prefers_sibling_pythonw(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = Path(tmp) / "pythonw.exe"
            runner.write_bytes(b"")
            self.assertEqual(wl._consoleless_python(str(Path(tmp) / "python.exe")), str(runner))

    def test_falls_back_when_pythonw_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            plain = str(Path(tmp) / "python.exe")
            self.assertEqual(wl._consoleless_python(plain), plain)


class TestConsumeTaskName(unittest.TestCase):
    def test_strips_in_place(self):
        argv = ["watch.py", "--want=a=on", f"{wl.TASK_ARG}ZCodePatchApply-abc", "--x"]
        name = wl.consume_task_name(argv)
        self.assertEqual(name, "ZCodePatchApply-abc")
        self.assertEqual(argv, ["watch.py", "--want=a=on", "--x"])

    def test_absent_returns_empty(self):
        argv = ["watch.py", "--want=a=on"]
        self.assertEqual(wl.consume_task_name(argv), "")
        self.assertEqual(argv, ["watch.py", "--want=a=on"])


class TestReleaseTask(unittest.TestCase):
    def test_rejects_foreign_name_without_calling_schtasks(self):
        calls = []
        original = wl.subprocess.run
        wl.subprocess.run = lambda *a, **k: calls.append(a) or _FakeProc(0)
        try:
            self.assertFalse(wl.release_task("SomeOtherTask"))
            self.assertFalse(wl.release_task(""))
            self.assertEqual(calls, [])
        finally:
            wl.subprocess.run = original

    def test_deletes_own_task(self):
        seen = {}
        original = wl.subprocess.run

        def fake(argv, **kwargs):
            seen["argv"] = argv
            return _FakeProc(0)

        wl.subprocess.run = fake
        try:
            self.assertTrue(wl.release_task("ZCodePatchApply-deadbeef00"))
        finally:
            wl.subprocess.run = original
        self.assertEqual(
            seen["argv"], ["schtasks", "/Delete", "/TN", "ZCodePatchApply-deadbeef00", "/F"]
        )


class TestLaunch(unittest.TestCase):
    def setUp(self):
        self._real_run = wl.subprocess.run
        self._real_popen = wl.subprocess.Popen
        self._real_os = wl.os
        self._real_disabled = os.environ.pop(wl.ENV_NO_SCHEDULER, None)
        self.popen_calls = []

    def tearDown(self):
        wl.subprocess.run = self._real_run
        wl.subprocess.Popen = self._real_popen
        wl.os = self._real_os
        os.environ.pop(wl.ENV_NO_SCHEDULER, None)
        if self._real_disabled is not None:
            os.environ[wl.ENV_NO_SCHEDULER] = self._real_disabled

    def _fake_popen(self, *args, **kwargs):
        self.popen_calls.append((args, kwargs))
        return _FakeProc(0)

    def test_prefers_scheduler(self):
        wl.subprocess.Popen = self._fake_popen
        wl._register_and_start = lambda *a, **k: True
        mode = wl.launch(Path("C:\\p\\apply_after_exit.py"), ["--want=a=on"], Path("C:\\p"))
        self.assertEqual(mode, "scheduler")
        self.assertEqual(self.popen_calls, [])

    def test_falls_back_to_detached_when_scheduler_fails(self):
        wl.subprocess.Popen = self._fake_popen
        wl._register_and_start = lambda *a, **k: False
        wl.os = type("os_shim", (), {"name": "nt", "environ": os.environ})
        mode = wl.launch(Path("C:\\p\\apply_after_exit.py"), ["--want=a=on"], Path("C:\\p"))
        self.assertEqual(mode, "detached")
        self.assertEqual(len(self.popen_calls), 1)
        argv = self.popen_calls[0][0][0]
        self.assertTrue(any(a.startswith(wl.TASK_ARG) for a in argv))
        self.assertIn("--want=a=on", argv)

    def test_scheduler_can_be_disabled_by_env(self):
        """自动化测试必须能一键关掉计划任务，否则每次跑套件都留一个隐藏进程。"""
        wl.subprocess.Popen = self._fake_popen
        called = []
        wl._register_and_start = lambda *a, **k: called.append(1) or True
        wl.os = type("os_shim", (), {"name": "nt", "environ": os.environ})
        os.environ[wl.ENV_NO_SCHEDULER] = "1"
        mode = wl.launch(Path("C:\\p\\apply_after_exit.py"), ["--want=a=on"], Path("C:\\p"))
        self.assertEqual(mode, "detached")
        self.assertEqual(called, [])
        self.assertEqual(len(self.popen_calls), 1)

    def test_posix_uses_new_session(self):
        wl.subprocess.Popen = self._fake_popen
        wl.os = type("os_shim", (), {"name": "posix", "environ": os.environ})
        mode = wl.launch(Path("/p/apply_after_exit.py"), [], Path("/p"))
        self.assertEqual(mode, "session")
        self.assertTrue(self.popen_calls[0][1].get("start_new_session"))


class TestPortability(unittest.TestCase):
    """模块里不得出现硬编码盘符路径 —— 插件要能原样搬到别人的电脑。"""

    def test_no_hardcoded_drive_paths(self):
        source = SCRIPTS.joinpath("watchdog_launch.py").read_text(encoding="utf-8")
        code = []
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type in (tokenize.COMMENT, tokenize.STRING):
                continue
            code.append(tok.string)
        joined = " ".join(code)
        self.assertIsNone(re.search(r"[A-Za-z]:[\\/]", joined), "代码里出现了硬编码盘符路径")

    def test_interpreter_comes_from_runtime(self):
        source = SCRIPTS.joinpath("watchdog_launch.py").read_text(encoding="utf-8")
        self.assertIn("sys.executable", source)
        self.assertIn("ZCODE_PATCH_PYTHON", source)


if __name__ == "__main__":
    unittest.main()
