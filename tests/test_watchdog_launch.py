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

    def test_role_separates_worker_from_watchdog(self):
        """worker 与看护必须是两条任务：共用一条时看护的 Start 会被 IgnoreNew 静默忽略。"""
        d = Path("/x/plugins/one")
        worker = wl.task_name(d)
        watchdog = wl.task_name(d, "watchdog")
        self.assertNotEqual(worker, watchdog)
        self.assertEqual(wl.task_name(d, wl.ROLE_WORKER), worker)
        self.assertEqual(wl.task_name(d, wl.ROLE_WATCHDOG), watchdog)
        for name in (worker, watchdog):
            self.assertTrue(name.startswith(wl.TASK_PREFIX + "-"))
            self.assertLessEqual(len(name), wl.TASK_NAME_MAX)
            self.assertRegex(name, r"^[A-Za-z0-9_-]+$")

    def test_worker_keeps_legacy_name(self):
        """worker 沿用老名字，免得升级后凭空多出一条孤儿任务定义。"""
        d = Path("/x/plugins/one")
        digest = __import__("hashlib").sha1(str(d.resolve()).encode("utf-8")).hexdigest()
        self.assertEqual(wl.task_name(d), "%s-%s" % (wl.TASK_PREFIX, digest[:10]))

    def test_role_tag_drops_unsafe_chars(self):
        """角色名只留 ASCII 字母数字：任务名要能被 schtasks 原样接受。"""
        name = wl.task_name(Path("/x/one"), "看护 watchdog")
        self.assertRegex(name, r"^[A-Za-z0-9_-]+$")
        self.assertIn("watchdog", name)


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
        self._real_register = wl._register_and_start
        self._real_release = wl.release_task
        self._real_disabled = os.environ.pop(wl.ENV_NO_SCHEDULER, None)
        self.popen_calls = []
        self.register_calls = []
        self.release_calls = []

    def tearDown(self):
        wl.subprocess.run = self._real_run
        wl.subprocess.Popen = self._real_popen
        wl.os = self._real_os
        wl._register_and_start = self._real_register
        wl.release_task = self._real_release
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

    def test_register_uses_role_specific_task_name(self):
        """看护注册的必须是自己的任务名，否则 worker 的定义会被 -Force 覆盖。"""
        wl.subprocess.Popen = self._fake_popen

        def _fake_register(name, *a, **k):
            self.register_calls.append(name)
            return True

        wl._register_and_start = _fake_register
        cwd = Path("C:\\p")
        wl.launch(Path("C:\\p\\apply_after_exit.py"), ["--want=a=on"], cwd,
                  role="watchdog", verify=lambda: True, verify_timeout=0)
        self.assertEqual(self.register_calls, [wl.task_name(cwd, "watchdog")])
        self.assertNotEqual(self.register_calls[0], wl.task_name(cwd))

    def test_no_live_instance_is_not_reported_as_scheduler(self):
        """核心回归：Start 返回 0 但没起新实例时，绝不能返回 "scheduler"。

        这正是线上缺陷的形态——同名任务正在运行，-MultipleInstances IgnoreNew 让
        Start-ScheduledTask 变成空操作，返回码依旧是 0。
        """
        wl.subprocess.Popen = self._fake_popen
        wl._register_and_start = lambda *a, **k: True
        wl.release_task = lambda name: self.release_calls.append(name) or True
        wl.os = type("os_shim", (), {"name": "nt", "environ": os.environ})
        mode = wl.launch(Path("C:\\p\\apply_after_exit.py"), ["--want=a=on"], Path("C:\\p"),
                         role="watchdog", verify=lambda: False, verify_timeout=0)
        self.assertEqual(mode, "detached")
        self.assertEqual(len(self.popen_calls), 1, "校验失败后必须真的退回 detached 启动")
        self.assertEqual(self.release_calls, [wl.task_name(Path("C:\\p"), "watchdog")],
                         "空壳任务定义应被清掉")

    def test_verified_instance_returns_scheduler(self):
        """探针确认存活时才允许报 scheduler。"""
        wl.subprocess.Popen = self._fake_popen
        wl._register_and_start = lambda *a, **k: True
        wl.release_task = lambda name: self.release_calls.append(name) or True
        wl.os = type("os_shim", (), {"name": "nt", "environ": os.environ})
        mode = wl.launch(Path("C:\\p\\apply_after_exit.py"), ["--want=a=on"], Path("C:\\p"),
                         role="watchdog", verify=lambda: True, verify_timeout=0)
        self.assertEqual(mode, "scheduler")
        self.assertEqual(self.popen_calls, [])
        self.assertEqual(self.release_calls, [])

    def test_wait_until_tolerates_flaky_probe(self):
        """探针抛异常只当「还没起来」，不能把启动流程炸掉。"""
        calls = []

        def _probe():
            calls.append(1)
            if len(calls) < 2:
                raise OSError("文件还没写完")
            return True

        self.assertTrue(wl._wait_until(_probe, 5))
        self.assertFalse(wl._wait_until(lambda: False, 0))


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
