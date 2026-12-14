#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把看护进程真正送出 ZCode 的进程树（Windows 走任务计划程序，POSIX 走新会话）。

背景
----
用 ``subprocess.Popen(..., DETACHED_PROCESS)`` 只脱离控制台，**没有脱离父进程所在的
Job 对象**。ZCode 退出时 Job 带 ``KILL_ON_JOB_CLOSE``，钩子里的看护会被整树清掉，
日志只留「看护启动」一行——既没有「ZCode 已退出」也没有异常栈，因为进程树清理不走
Python 的异常路径。表现就是「退出 ZCode 后什么都没发生」。

因此 Windows 上改由**任务计划程序**托管：父进程变成 ``svchost``，ZCode 退出杀不到它。
任务**不注册任何触发器**，只在注册后立刻 ``Start-ScheduledTask`` 手动拉起一次，所以不会
在半夜自己跑起来；看护跑完后自己把这条任务删掉（已实测：删掉任务定义不会终止正在运行的
实例，见 ``_e2e/sched_probe.py``）。

可移植性
--------
本模块**不含任何硬编码盘符或解释器绝对路径**：解释器取 ``sys.executable``（可用环境变量
``ZCODE_PATCH_PYTHON`` 覆盖），脚本与工作目录一律相对 ``__file__`` 解析，任务名由安装
目录的哈希派生，因此同一台机器装多份、或整个目录搬到别的电脑都不会互相冲突。

对外接口
--------
* :func:`task_name` —— 由安装目录 + 角色派生稳定、唯一、字符集安全的任务名。
* :func:`launch` —— 后台拉起脚本，返回实际使用的模式；可要求它先自证「确实起来了」。
* :func:`consume_task_name` —— 从 argv 里取出 ``--task-name=<名>`` 并剔除。
* :func:`release_task` —— 删除任务定义（看护收尾时调用，幂等）。

为什么要区分角色
----------------
同一条计划任务既跑「后台同步 worker」又跑「退出后看护」时会互相踩：worker 本身就在该
任务实例里运行，再看护对同名任务 ``Start-ScheduledTask``，会被 ``-MultipleInstances
IgnoreNew`` 当成「已有实例」直接忽略——**返回码仍是 0**，于是调用方以为启动成功。
实际现象是日志写着「已启动退出后看护」，进程列表里却什么都没有，补丁永远不落地。
所以任务名带上角色，两条任务各用各的定义。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

#: 任务名前缀。``release_task`` 只肯删带这个前缀的任务，避免误删别人的计划任务。
TASK_PREFIX = "ZCodePatchApply"
#: 任务名长度上限。Windows 任务计划对名称长度有 238 字符上限，这里取保守值留余量。
TASK_NAME_MAX = 60
#: 传递任务名的命令行开关。用参数而不是环境变量：任务计划程序不方便只给单次实例设环境。
TASK_ARG = "--task-name="
#: 计划任务的两类角色。worker = 钩子拉起的后台同步进程；watchdog = 等待客户端退出的看护。
ROLE_WORKER = "worker"
ROLE_WATCHDOG = "watchdog"
#: ``launch`` 等「角色真的起来了」的默认超时秒数。正常 <3s；留足余量以免冷启动误判。
VERIFY_TIMEOUT_SEC = 15
#: 允许用环境变量指定解释器（跨机器换环境时不必改代码）。
ENV_PYTHON = "ZCODE_PATCH_PYTHON"
#: 置为 ``1`` 时跳过任务计划程序，退回普通后台进程。给自动化测试与受限环境留的逃生口：
#: 测试里若真去注册计划任务，会留下等待 24 小时开外的隐藏进程。
ENV_NO_SCHEDULER = "ZCODE_PATCH_NO_SCHEDULER"
#: 注册/启动计划任务的超时秒数。正常 <2s；留足余量以免机器卡顿时误判失败。
PS_TIMEOUT_SEC = 180
#: POSIX 下的 ``start_new_session`` 与 Windows 下的创建标志常量。
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008


def task_name(directory: Path, role: str = ROLE_WORKER) -> str:
    """由安装目录 + 角色派生计划任务名。

    同一个目录 + 同一个角色永远得到同一个名字（幂等注册），不同目录或不同角色得到不同
    名字。角色必须区分，否则 worker 与看护会共用一条任务定义（见模块文档的说明）。

    worker 刻意**保持不带角色后缀**的旧名字：老版本只注册过这一条任务，沿用原名既让
    已存在的定义继续被幂等复用，也不会凭空留下一条孤儿任务。只有看护加后缀。

    :param directory: 插件脚本目录，通常是 ``Path(__file__).resolve().parent``。
    :param role: :data:`ROLE_WORKER` 或 :data:`ROLE_WATCHDOG`。
    :return: 形如 ``ZCodePatchApply-3f9a1c2b7d``（worker）或
        ``ZCodePatchApply-3f9a1c2b7d-watchdog``（看护）的任务名，只含字母、数字、``-``。
    """
    digest = hashlib.sha1(str(Path(directory).resolve()).encode("utf-8")).hexdigest()
    tag = _role_tag(role)
    suffix = f"-{tag}" if tag else ""
    return f"{TASK_PREFIX}-{digest[:10]}{suffix}"[:TASK_NAME_MAX]


def _role_tag(role: str) -> str:
    """把角色名规整成任务名里能用的片段（只留字母数字，worker 视为「无后缀」）。

    任务名只允许 ``[A-Za-z0-9_-]``（见 :func:`task_name` 的断言），这里先剔掉其它字符，
    避免调用方传进来一个带空格或中文的角色名，导致 ``schtasks`` 解析出乱码任务名。

    :param role: 角色名，通常是模块常量。
    :return: 规整后的片段；worker 或规整后为空时返回空串，表示不追加后缀。
    """
    if not role or role == ROLE_WORKER:
        return ""
    return "".join(ch for ch in str(role) if ch.isalnum() and ch.isascii())


def _wait_until(probe, timeout: float) -> bool:
    """轮询 ``probe`` 直到为真或超时。

    只用来确认「刚拉起的进程是否已经留下可观测痕迹」，所以对 probe 的异常一律当作
    「还没起来」继续等——例如 pid 文件正被另一个进程写了一半。

    :param probe: 无参可调用，返回真值表示已就绪。
    :param timeout: 超时秒数；``<= 0`` 时只探一次，供测试免等待。
    :return: True 表示超时前就绪；False 表示超时。
    """
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        try:
            if probe():
                return True
        except Exception:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def _ps_literal(text: str) -> str:
    """把任意字符串转成 PowerShell 单引号字面量（内部单引号双写转义）。

    :param text: 原文，可含空格、引号、反斜杠。
    :return: 可直接嵌进单引号字面量的内容（不含外层引号）。
    """
    return str(text).replace("'", "''")


def _interpreter_arg_line(script: Path, args: list[str]) -> str:
    """拼出计划任务 ``-Argument`` 用的参数行（不含解释器本身）。

    这里刻意**不再**包一层 ``cmd.exe /c``。任务计划把 ``-Execute`` 直接当进程启动，
    而 ``New-ScheduledTaskSettingsSet -Hidden`` 只隐藏计划任务列表里的条目，管不到
    ``cmd.exe`` 自己分配的控制台窗口——于是每次会话启动都会闪一个黑框。改为把无控制台的
    ``pythonw.exe`` 作为宿主后，参数行只剩「脚本 + 参数」，含空格的项逐项加双引号
    （``-Execute`` 不会替我们给含空格的路径补引号）。

    :param script: 待执行的脚本路径。
    :param args: 传给脚本的参数列表。
    :return: 形如 ``"C:\\a b\\x.py" --want=k=on`` 的字符串（不含外层引号，也不含解释器）。
    """
    parts = [f'"{script}"', *[f'"{a}"' if " " in a or not a else a for a in args]]
    return " ".join(parts)


def _consoleless_python(python: str) -> str:
    """把解释器换成同目录下的 ``pythonw.exe``，让它不分配控制台窗口。

    ``python.exe`` 是控制台程序，即使由任务计划直接启动也会新建一个控制台；
    ``pythonw.exe`` 是同一份解释器的 GUI 版本，根本不分配控制台，``print`` 输出会被丢弃
    （调用方一律用 ``capture_output`` 写文件，不依赖 stdout）。

    :param python: 原解释器路径。
    :return: 同目录下存在的 ``pythonw.exe`` 路径；不存在时原样返回 ``python``（唯一安全退路）。
    """
    runner = Path(python).with_name("pythonw.exe")
    return str(runner) if runner.exists() else python


def _register_and_start(name: str, python: str, script: Path, args: list[str], cwd: Path) -> bool:
    """注册一条无触发器的计划任务并立刻手动启动一次。

    宿主固定为无控制台的 ``pythonw.exe``（见 :func:`_consoleless_python`）：``-Hidden``
    只能隐藏计划任务条目，隐藏不了 ``cmd.exe`` 新建的控制台，所以不再经过 ``cmd /c``。

    ``-Force`` 只用于让**本角色本目录**的任务定义可重复注册（幂等）。任务名里已经带了
    角色，因此它不可能覆盖到另一角色（worker / 看护）的定义；看护那条定义里记的是
    看护自己的脚本，不会被后台 worker 抢走。

    :param name: 任务名，来自 ``task_name(cwd, role)``。
    :param python: 解释器路径（内部会换成同目录的 ``pythonw.exe``）。
    :param script: 待执行的脚本路径。
    :param args: 传给脚本的参数列表（已含 ``--task-name=``）。
    :param cwd: 工作目录。
    :return: True 表示注册与 Start 都返回成功；**不代表进程真的起来了**（同名实例在跑时
        ``-MultipleInstances IgnoreNew`` 会把它静默变成空操作，返回码依然为 0），
        所以调用方还须用 :func:`_wait_until` 观察实际痕迹。
    """
    host = _consoleless_python(str(python))
    ps = (
        "$ErrorActionPreference='Stop';"
        f"$a=New-ScheduledTaskAction -Execute '{_ps_literal(host)}'"
        f" -Argument '{_ps_literal(_interpreter_arg_line(script, args))}'"
        f" -WorkingDirectory '{_ps_literal(cwd)}';"
        "$s=New-ScheduledTaskSettingsSet -Hidden -AllowStartIfOnBatteries"
        " -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)"
        " -MultipleInstances IgnoreNew;"
        f"Register-ScheduledTask -TaskName '{_ps_literal(name)}' -Action $a -Settings $s -Force"
        " -ErrorAction Stop | Out-Null;"
        f"Start-ScheduledTask -TaskName '{_ps_literal(name)}' -ErrorAction Stop"
    )
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=PS_TIMEOUT_SEC,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _scheduler_disabled() -> bool:
    """判断调用方是否显式关闭了任务计划程序。

    :return: 环境变量 ``ZCODE_PATCH_NO_SCHEDULER`` 为 ``1`` 时返回 ``True``。
    """
    return os.environ.get(ENV_NO_SCHEDULER, "").strip() == "1"


def launch(script: Path, args: list[str], cwd: Path, python: str | None = None,
           role: str = ROLE_WORKER, verify=None, verify_timeout: float | None = None) -> str:
    """后台拉起看护脚本，立刻返回，不阻塞调用方。

    Windows 优先走任务计划程序（父进程 ``svchost``，ZCode 退出杀不到），失败则退回
    ``DETACHED_PROCESS`` 的普通后台进程；POSIX 用 ``start_new_session`` 自成会话组。
    设 ``ZCODE_PATCH_NO_SCHEDULER=1`` 可跳过任务计划程序（自动化测试用）。

    ``Start-ScheduledTask`` 的返回码不可信：同名任务正在运行时，``IgnoreNew`` 会让它
    什么都不做却照样返回 0。所以需要确证的场景（例如看护）要传 :param:`verify`，由它
    轮询「进程真的起来了」的证据；拿不到证据就退回 detached，绝不谎报 ``"scheduler"``。

    :param script: 要拉起的脚本路径。
    :param args: 传给脚本的参数列表。
    :param cwd: 子进程工作目录。
    :param python: 解释器路径，缺省依次取 ``ZCODE_PATCH_PYTHON``、``sys.executable``。
    :param role: 计划任务角色，决定任务名（见 :func:`task_name`）。
    :param verify: 可选的存活探针，无参可调用；``None`` 表示只按返回码判断。
    :param verify_timeout: 探针超时秒数，缺省取 :data:`VERIFY_TIMEOUT_SEC`。
    :return: ``"scheduler"`` / ``"detached"`` / ``"session"``，表示实际生效的方式。
    :raises OSError: 所有方式都起不来时抛出，由调用方决定是否改为前台执行。
    """
    interpreter = python or os.environ.get(ENV_PYTHON) or sys.executable or "python"
    script = Path(script)
    cwd = Path(cwd)
    name = task_name(cwd, role)
    full_args = [*args, f"{TASK_ARG}{name}"]
    timeout = VERIFY_TIMEOUT_SEC if verify_timeout is None else verify_timeout

    if os.name == "nt":
        if not _scheduler_disabled() and _register_and_start(
            name, interpreter, script, full_args, cwd
        ):
            if verify is None or _wait_until(verify, timeout):
                return "scheduler"
            # 注册与 Start 都「成功」却没等到实例：几乎必然是同名任务正在运行，
            # IgnoreNew 把启动变成了空操作。删掉这条空壳定义再退回 detached。
            release_task(name)
        try:
            subprocess.Popen(
                [interpreter, str(script), *full_args],
                cwd=str(cwd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW,  # no-window-ok: 含 CREATE_NO_WINDOW
            )
            return "detached"
        except OSError:
            raise
    subprocess.Popen(
        [interpreter, str(script), *full_args],
        cwd=str(cwd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )  # no-window-ok: POSIX 分支用 start_new_session 脱离会话，没有控制台窗口概念
    return "session"


def consume_task_name(argv: list[str]) -> str:
    """从参数表里取出并**就地剔除** ``--task-name=<名>``。

    看护脚本需要在解析业务参数前先拿掉这个开关，否则它会混进 ``--want=`` 的解析与落盘。

    :param argv: 通常是 ``sys.argv``；函数会直接修改该列表。
    :return: 任务名；没有该开关时返回空字符串。
    """
    found = ""
    kept: list[str] = []
    for item in argv:
        if item.startswith(TASK_ARG):
            found = item[len(TASK_ARG):]
        else:
            kept.append(item)
    argv[:] = kept
    return found


def release_task(name: str) -> bool:
    """删除计划任务定义（看护收尾时调用，可重复调用）。

    只接受带 :data:`TASK_PREFIX` 前缀的名字，防止误删其他任务。实测删除任务定义**不会**
    终止正在运行的实例，所以看护可以在自己退出前安全地清理。

    :param name: 任务名。
    :return: True 表示已删除（或本来就不存在）；False 表示删除失败或名字被拒绝。
    """
    if not name or not name.startswith(TASK_PREFIX):
        return False
    try:
        done = subprocess.run(
            ["schtasks", "/Delete", "/TN", name, "/F"],
            capture_output=True, text=True, timeout=PS_TIMEOUT_SEC,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0
