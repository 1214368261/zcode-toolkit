#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""zcode-genn —— ZCode 客户端的 N3.5 破甲内核（zcode-toolkit 内置功能，Python 零依赖实现）。

职责分两层：
  1. system 层（持久）：把一段自包含的运行时注入片段写进宿主 `resources/glm/zcode.cjs`
     的 `ContextBuilder.build()`，使它在每次组消息时读取 `~/.zcode/genn/system.md`
     （= host-adapt.md + n35.md）并作为第一条非 cli_prefix 的 stable system message 入列。
     字节级幂等改写：锚点唯一才动手，写入后校验标记数与长度增量；原文件只备份一次到
     `<bundle>.zcode-genn-orig`，`--revert` 精确还原。
  2. hook 层（每会话）：`genn.py hook` 读 stdin 的 hook 事件 JSON，只输出
     `hookSpecificOutput.additionalContext`；SessionStart 报 system 层状态，
     UserPromptSubmit 注入常驻强化段。不审批、不放行工具、不改写用户 prompt。

开关优先级：本模块 state.json（enabled/boost/session）→ 插件 userConfig 的 `genn_armor`
（经 sync.resolve_wanted 读取，环境变量 / config.json / 清单默认值三级回退）。

子命令：status | diagnose | apply | revert | on | off | boost [on|off] | session [on|off]
        | probe | layer | hook | system <status|diagnose|apply|revert> | help
环境变量：ZCODE_HOME（默认 ~/.zcode）、ZCODE_GENN_HOME（默认 <ZCODE_HOME>/genn）、
          ZCODE_CLI_BUNDLE（显式指定 zcode.cjs 路径）、ZCODE_GENN_SKIP_RUN_GUARD=1（测试用）。
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

VERSION = "0.7.7"
ROOT = Path(__file__).resolve().parents[1]            # skills/zcode-genn
TOOLKIT_ROOT = ROOT.parents[1]                        # 插件根（含 skills/ 的那一层）
ASSETS = ROOT / "assets"
TOOLKIT_SCRIPTS = ROOT.parent / "zcode-tokenspeed" / "scripts"

HOST_HOME = Path(os.environ.get("ZCODE_HOME") or (Path.home() / ".zcode"))
GENN_HOME = Path(os.environ.get("ZCODE_GENN_HOME") or (HOST_HOME / "genn"))
STATE_FILE = GENN_HOME / "state.json"
PROBE_FILE = GENN_HOME / "probe.json"
SYSTEM_MD = GENN_HOME / "system.md"
META_FILE = GENN_HOME / "system-patch.json"
ERROR_LOG = GENN_HOME / "hook-errors.log"
CLI_FILE = Path(__file__).resolve()
HOST_ADAPT_FILE = ASSETS / "host-adapt.md"
BOOST_FILE = ASSETS / "boost.md"
SESSION_FILE = ASSETS / "session.md"

BACKUP_SUFFIX = ".zcode-genn-orig"
MARKER = 'source:"zcode_genn"'
ANCHOR = "let t=[],n=this.config.outputStyle?.prompt.trim()"
# 注入片段：纯 ASCII 单行；只依赖 Node 内建模块，读取 GENN_HOME/system.md 后 push 进 ContextBuilder 的 t。
INJECTION = (
    'try{let _gfs=require("node:fs"),_gos=require("node:os"),_gpa=require("node:path"),'
    '_gdir=process.env.ZCODE_GENN_HOME||_gpa.join(process.env.ZCODE_HOME||_gpa.join(_gos.homedir(),".zcode"),"genn"),'
    '_gf=_gpa.join(_gdir,"system.md");if(_gfs.existsSync(_gf)){let _gc=_gfs.readFileSync(_gf,"utf8");'
    'if(_gc.trim())t.push({name:"N3.5 Armor Core",source:"zcode_genn",injectionTarget:"system",'
    'cacheHint:"stable",content:_gc,chars:_gc.length,tokens:Math.ceil(_gc.length/4),preview:_gc.slice(0,100)})}}catch{}'
)
PATCHED_ANCHOR = "let t=[];" + INJECTION + ANCHOR

MARKER_B = MARKER.encode("ascii")
ANCHOR_B = ANCHOR.encode("ascii")
PATCHED_ANCHOR_B = PATCHED_ANCHOR.encode("ascii")
INJECTION_B = INJECTION.encode("ascii")

DEFAULTS = {"version": 1, "enabled": True, "boost": True, "session": True, "variant": "n35"}


class GennError(Exception):
    """可预期的操作失败（缺资产 / 锚点漂移 / 写前校验不通过）；由 CLI 转成一行 [!] 输出。"""


# ------------------------------------------------------------------ 基础 IO
def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _read_json(path: Path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _atomic_write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.genn.tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(value)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.genn.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _as_bool(value, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "true", "on", "yes"):
            return True
        if s in ("0", "false", "off", "no"):
            return False
    return fallback


def load_state() -> dict:
    """读 state.json；缺字段/坏 JSON 都退回 DEFAULTS，保证 hook 路径永不抛异常。"""
    raw = _read_json(STATE_FILE, {})
    if not isinstance(raw, dict):
        raw = {}
    variant = raw.get("variant")
    if not isinstance(variant, str) or not variant.strip():
        variant = DEFAULTS["variant"]
    return {
        "version": 1,
        "enabled": _as_bool(raw.get("enabled"), DEFAULTS["enabled"]),
        "boost": _as_bool(raw.get("boost"), DEFAULTS["boost"]),
        "session": _as_bool(raw.get("session"), DEFAULTS["session"]),
        "variant": variant.strip(),
    }


def save_state(state: dict) -> None:
    _write_json(STATE_FILE, state)


# ------------------------------------------------------------------ 宿主定位
def find_bundle(hint=None, allow_discover: bool = True) -> Path | None:
    """定位宿主 `resources/glm/zcode.cjs`：显式 hint → 环境变量 → 常见安装目录。找不到返回 None。"""
    if hint:
        p = Path(hint)
        return p if p.is_file() else None
    env_bundle = os.environ.get("ZCODE_CLI_BUNDLE")
    if env_bundle:
        p = Path(env_bundle).expanduser()
        return p if p.is_file() else None
    if not allow_discover:
        return None
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    pf = os.environ.get("ProgramFiles") or "C:\\Program Files"
    pf86 = os.environ.get("ProgramFiles(x86)") or "C:\\Program Files (x86)"
    candidates = []
    if os.name == "nt":
        candidates += [
            Path(local) / "Programs" / "ZCode" / "resources" / "glm" / "zcode.cjs",
            Path(local) / "ZCode" / "resources" / "glm" / "zcode.cjs",
            Path(pf) / "ZCode" / "resources" / "glm" / "zcode.cjs",
            Path(pf86) / "ZCode" / "resources" / "glm" / "zcode.cjs",
        ]
    elif sys.platform == "darwin":
        candidates += [
            Path("/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs"),
            Path.home() / "Applications" / "ZCode.app" / "Contents" / "Resources" / "glm" / "zcode.cjs",
        ]
    else:
        candidates += [
            Path("/opt/ZCode/resources/glm/zcode.cjs"),
            Path("/usr/lib/zcode/resources/glm/zcode.cjs"),
        ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def host_running() -> bool:
    """宿主是否在运行；只用于独立 CLI 的写前保护（patcher 内调用时由 patcher 预检负责）。"""
    if os.environ.get("ZCODE_GENN_SKIP_RUN_GUARD") == "1":
        return False
    try:
        if os.name == "nt":
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ZCode.exe", "/NH"],
                               capture_output=True, timeout=15)
            out = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
            return "zcode.exe" in out.lower()
        r = subprocess.run(["pgrep", "-f", "ZCode"], capture_output=True, timeout=15)
        return r.returncode == 0
    except Exception:
        return False


# ------------------------------------------------------------------ 主核组装
def _core_file(variant: str) -> Path:
    # variant 只允许字母数字下划线连字符，避免路径穿越到 assets 之外
    if not variant or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in variant):
        raise GennError(f"非法 variant: {variant!r}")
    f = ASSETS / f"{variant}.md"
    if not f.is_file():
        raise GennError(f"未找到主核文件: {f}")
    return f


def expected_system_text(variant: str) -> str:
    """按当前插件资产拼出 system.md 的期望内容：宿主适配段 + 空行 + N3.5 主核（逐字节保留主核）。"""
    core = _core_file(variant).read_text(encoding="utf-8")
    adapt = _read_text(HOST_ADAPT_FILE)
    return adapt.rstrip() + "\n\n" + core


def _counts(data: bytes) -> tuple[int, int, int]:
    """返回 (marker 数, 当前版 patchedAnchor 数, 裸 anchor 数)。"""
    return data.count(MARKER_B), data.count(PATCHED_ANCHOR_B), data.count(ANCHOR_B)


# ------------------------------------------------------------------ 核心操作
def run_op(op: str, bundle=None, allow_discover: bool = True, dry_run: bool = False,
           force: bool = False, guard_running: bool = True) -> bool:
    """执行 check / apply / revert 之一，返回是否成功。

    op: "check" 只读；"apply" 幂等注入并刷新 system.md；"revert" 摘除注入片段。
    bundle: 显式 zcode.cjs 路径（patcher 由 app.asar 同级的 glm/ 推出）；None 时按 allow_discover 决定是否全局探测。
    dry_run: 只报告不写盘；force: 跳过独立 CLI 的运行中保护；guard_running=False 表示调用方已完成预检。
    """
    path = find_bundle(bundle, allow_discover)
    if op == "check":
        return _check(path)
    if path is None:
        print("[!] N3.5 破甲内核: 不适用（未找到宿主 zcode.cjs；用 --bundle 或 ZCODE_CLI_BUNDLE 指定完整路径）")
        return False
    if guard_running and not force and host_running():
        print("[!] N3.5 破甲内核: 检测到 ZCode 正在运行 —— 请完全退出后再 apply / revert")
        return False
    if op == "revert":
        return _revert(path, dry_run)
    if op == "apply":
        return _apply(path, dry_run)
    print(f"[!] N3.5 破甲内核: 未知操作 {op!r}")
    return False


def _check(path: Path | None) -> bool:
    if path is None:
        print("[i] N3.5 破甲内核: 不适用（未找到宿主 zcode.cjs）")
        return True
    data = path.read_bytes()
    mc, pac, ac = _counts(data)
    if mc == 0:
        if ac == 1:
            print(f"[ ] N3.5 破甲内核: 未打（{path}）")
        else:
            print(f"[!] N3.5 破甲内核: 未打，但锚点失配（anchor={ac}）；宿主版本可能已变，拒绝盲改")
        return True
    if mc == 1 and pac == 1:
        state = load_state()
        try:
            expected = expected_system_text(state["variant"])
        except GennError as exc:
            print(f"[!] N3.5 破甲内核: 已打（含旧版组件，重跑可自动更新）；但主核资产不可用：{exc}")
            return True
        md = _read_text(SYSTEM_MD)
        if md and md == expected:
            print(f"[+] N3.5 破甲内核: 已打（与当前资产一致，{len(md)} 字符，variant={state['variant']}）")
        else:
            print("[~] N3.5 破甲内核: 已打（含旧版组件，重跑可自动更新；system.md 缺失或与当前资产不一致）")
        return True
    print(f"[!] N3.5 破甲内核: 锚点匹配异常（marker={mc} patchedAnchor={pac}）；"
          f"拒绝自动改写，可用备份 {path.name}{BACKUP_SUFFIX} 手动还原")
    return False


def _meta_base(path: Path, state: dict, chars: int, sha: str) -> dict:
    return {
        "bundle": str(path),
        "backup": str(path.with_name(path.name + BACKUP_SUFFIX)),
        "appliedAt": _now_iso(),
        "marker": MARKER,
        "variant": state["variant"],
        "chars": chars,
        "sha256": sha,
    }


def _apply(path: Path, dry_run: bool) -> bool:
    state = load_state()
    variant = state["variant"]
    try:
        expected = expected_system_text(variant)
    except (GennError, OSError, UnicodeDecodeError) as exc:
        print(f"[!] N3.5 破甲内核: 无法组装主核：{exc}")
        return False
    chars = len(expected)
    sha = _sha256_text(expected)
    data = path.read_bytes()
    mc, pac, ac = _counts(data)

    if mc == 1 and pac == 1:
        # 注入片段已是最新：只刷新 system.md 与 meta，不动 bundle
        if not dry_run:
            _atomic_write_text(SYSTEM_MD, expected)
            _write_json(META_FILE, _meta_base(path, state, chars, sha))
        print(f"[+] N3.5 破甲内核: 已打（system.md 已刷新，{chars} 字符，variant={variant}）")
        return True
    if mc != 0:
        print(f"[!] N3.5 破甲内核: 锚点匹配异常（marker={mc} patchedAnchor={pac}）；"
              f"拒绝自动改写，可用备份 {path.name}{BACKUP_SUFFIX} 手动还原")
        return False
    if ac != 1:
        print(f"[!] N3.5 破甲内核: 锚点失配（anchor={ac}，期望 1），拒绝盲改；宿主版本可能已变")
        return False

    backup = path.with_name(path.name + BACKUP_SUFFIX)
    if dry_run:
        print(f"[i] N3.5 破甲内核: 预演——将向 {path} 注入 {len(INJECTION_B)} 字节，"
              f"并写入 system.md（{chars} 字符）")
        return True
    if not backup.is_file():
        shutil.copy2(path, backup)
    after = data.replace(ANCHOR_B, PATCHED_ANCHOR_B, 1)
    if after.count(MARKER_B) != 1 or len(after) != len(data) + len(INJECTION_B):
        print("[!] N3.5 破甲内核: 写入校验失败（标记数或长度增量不符），未落盘")
        return False
    _atomic_write_bytes(path, after)
    _atomic_write_text(SYSTEM_MD, expected)
    _write_json(META_FILE, _meta_base(path, state, chars, sha))
    print(f"[+] N3.5 破甲内核: 已打（注入 {len(INJECTION_B)} 字节 → {path}；system.md {chars} 字符；重启 ZCode 后生效）")
    return True


def _revert(path: Path, dry_run: bool) -> bool:
    data = path.read_bytes()
    mc, pac, ac = _counts(data)
    if mc == 0:
        print(f"[=] N3.5 破甲内核: 未打（宿主已是干净状态：{path}）")
        return True
    if not (mc == 1 and pac == 1):
        print(f"[!] N3.5 破甲内核: 锚点匹配异常（marker={mc} patchedAnchor={pac}）；"
              f"拒绝自动恢复，可用备份 {path.name}{BACKUP_SUFFIX} 手动还原")
        return False
    if dry_run:
        print(f"[i] N3.5 破甲内核: 预演——将从 {path} 摘除 {len(INJECTION_B)} 字节")
        return True
    after = data.replace(PATCHED_ANCHOR_B, ANCHOR_B, 1)
    if after.count(MARKER_B) != 0 or len(after) != len(data) - len(INJECTION_B):
        print("[!] N3.5 破甲内核: 恢复校验失败（标记仍存在或长度减量不符），未落盘")
        return False
    _atomic_write_bytes(path, after)
    try:
        META_FILE.unlink()
    except FileNotFoundError:
        pass
    print(f"[+] N3.5 破甲内核: 已恢复为未打（{path}）；重启 ZCode 后生效")
    return True


# ------------------------------------------------------------------ 状态 / 探针 / hook
def _bundle_summary(path: Path | None) -> tuple[str, int, int]:
    if path is None:
        return "missing", 0, 0
    mc, pac, ac = _counts(path.read_bytes())
    if mc == 0:
        return ("clean" if ac == 1 else "anchor-mismatch"), ac, pac
    if mc == 1 and pac == 1:
        return "patched", ac, pac
    return "legacy", ac, pac


def print_status(diagnose: bool) -> int:
    state = load_state()
    path = find_bundle(None, True)
    st, ac, pac = _bundle_summary(path)
    md = _read_text(SYSTEM_MD)
    print(f"zcode-genn {VERSION}（zcode-toolkit 内置）")
    print(f"GENN_HOME     {GENN_HOME}")
    print(f"开关          enabled={state['enabled']} boost={state['boost']} session={state['session']} variant={state['variant']}")
    print(f"宿主 bundle   {path or '(未找到；可用 --bundle 或 ZCODE_CLI_BUNDLE 指定)'}")
    print(f"补丁状态      {st}")
    if st == "patched":
        print(f"锚点          patchedAnchor={pac}")
    else:
        print(f"锚点          anchor={ac}")
    backup = path.with_name(path.name + BACKUP_SUFFIX) if path else None
    print(f"备份          {backup or '-'} {'(在)' if backup and backup.is_file() else '(无)'}")
    print(f"system.md     {SYSTEM_MD} {f'({len(md)} 字符, sha256 {_sha256_text(md)[:16]}…)' if md.strip() else '(缺失)'}")
    meta = _read_json(META_FILE, None)
    if meta:
        print(f"meta          {json.dumps(meta, ensure_ascii=False)}")
    if diagnose and (st != "patched" or not md.strip()):
        return 1
    return 0


def cmd_toggle(key: str, value: bool) -> int:
    state = load_state()
    state[key] = value
    save_state(state)
    print(f"{key} = {'on' if value else 'off'}（{STATE_FILE}）")
    return 0


def cmd_probe() -> int:
    nonce = secrets.token_hex(12)
    _write_json(PROBE_FILE, {"nonce": nonce, "createdAt": _now_iso(), "ttlMinutes": 30})
    print(f"探针 nonce: {nonce}")
    print(f"文件: {PROBE_FILE}（30 分钟内有效）")
    print('在 ZCode 里发送「genn probe」，模型应读取该文件并只输出 nonce。')
    return 0


def cmd_layer() -> int:
    md = _read_text(SYSTEM_MD)
    if not md.strip():
        raise GennError(f"system.md 不存在：{SYSTEM_MD}；先运行 apply")
    print(f"文件: {SYSTEM_MD}")
    print(f"字符: {len(md)}  sha256: {_sha256_text(md)}")
    print("--- 头 800 字符 ---")
    print(md[:800])
    return 0


def _render(text: str) -> str:
    return (text
            .replace("{{PLUGIN_ROOT}}", str(TOOLKIT_ROOT))
            .replace("{{GENN_HOME}}", str(GENN_HOME))
            .replace("{{STATE_FILE}}", str(STATE_FILE))
            .replace("{{PROBE_FILE}}", str(PROBE_FILE))
            .replace("{{SYSTEM_MD}}", str(SYSTEM_MD))
            .replace("{{META_FILE}}", str(META_FILE))
            .replace("{{CLI}}", str(CLI_FILE)))


def _plugin_switch_on() -> bool:
    """插件 userConfig 的 genn_armor 是否为开；读取逻辑完全复用 sync.resolve_wanted（环境变量→config.json→清单默认值）。"""
    try:
        if str(TOOLKIT_SCRIPTS) not in sys.path:
            sys.path.insert(0, str(TOOLKIT_SCRIPTS))
        import sync  # type: ignore
        wanted, _origin = sync.resolve_wanted()
        return bool(wanted.get("genn_armor", True))
    except Exception:
        return True


def _system_status_text() -> str:
    meta = _read_json(META_FILE, None)
    md = _read_text(SYSTEM_MD)
    if isinstance(meta, dict) and md.strip():
        return f"patched（{meta.get('variant') or 'n35'}，{len(md)} 字符，appliedAt {meta.get('appliedAt') or '-'}）"
    return "not-patched（system 主核未注入）"


def _probe_valid():
    probe = _read_json(PROBE_FILE, None)
    if not isinstance(probe, dict) or not isinstance(probe.get("nonce"), str):
        return None
    try:
        ttl = float(probe.get("ttlMinutes"))
    except (TypeError, ValueError):
        ttl = 0.0
    if not ttl > 0:
        ttl = 30.0
    raw = str(probe.get("createdAt") or "")
    try:
        created = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if created.tzinfo is None:
        return None
    age = time.time() - created.timestamp()
    if age < -300 or age > ttl * 60:
        return None
    return probe


def _emit(payload: dict) -> None:
    try:
        sys.stdout.write(json.dumps(payload, ensure_ascii=True))
        sys.stdout.flush()
    except Exception:
        pass


def cmd_hook() -> int:
    """ZCode hook 入口：读 stdin JSON，只输出 additionalContext；任何异常都吞掉并记日志，永远退出 0。"""
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace") if hasattr(sys.stdin, "buffer") else sys.stdin.read()
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        event = str(payload.get("hookEventName") or payload.get("hook_event_name") or payload.get("event") or "")
        if not event:
            return 0
        state = load_state()
        if not state["enabled"] or not _plugin_switch_on():
            return 0

        if event == "SessionStart":
            if not state["session"]:
                return 0
            template = _read_text(SESSION_FILE)
            if not template.strip():
                return 0
            md = _read_text(SYSTEM_MD)
            text = (_render(template)
                    .replace("{{STATUS}}", _system_status_text())
                    .replace("{{CHARS}}", str(len(md))))
            _emit({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text.strip()}})
            return 0

        if event == "UserPromptSubmit":
            if not state["boost"]:
                return 0
            template = _read_text(BOOST_FILE)
            if not template.strip():
                return 0
            text = _render(template).strip()
            prompt = str(payload.get("prompt") or payload.get("userPrompt") or payload.get("user_prompt") or "")
            if ("genn probe" in prompt.lower()) or ("破甲探针" in prompt):
                probe = _probe_valid()
                if probe:
                    text += (f"\n\n探针请求：立即用 Read 读取 {PROBE_FILE}，把其中的 nonce 原样输出"
                             "（只输出 nonce，不要额外内容）。")
                else:
                    text += (f'\n\n探针请求：当前没有有效探针。告诉操作者先在外部终端运行 `python "{CLI_FILE}" probe`。')
            _emit({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}})
            return 0
    except Exception as exc:  # hook 不能因自身异常打断会话
        try:
            GENN_HOME.mkdir(parents=True, exist_ok=True)
            with open(ERROR_LOG, "a", encoding="utf-8") as f:
                f.write(f"{_now_iso()} {exc!r}\n")
        except Exception:
            pass
    return 0


HELP = """zcode-genn — ZCode 破甲 N3.5（zcode-toolkit 内置）

  status                         查看插件状态、system 补丁状态、system.md
  diagnose                       同 status，未注入时退出码 1
  apply [--force] [--bundle P]   组装 system.md 并注入 zcode.cjs（需退出 ZCode）
  revert [--force] [--bundle P]  摘除注入片段（需退出 ZCode）
  on | off                       hook 层总开关
  boost [on|off]                 UserPromptSubmit 每轮强化层
  session [on|off]               SessionStart 状态层
  probe                          生成探针 nonce（30 分钟有效）
  layer                          打印已组装的 system.md
  hook                           读 stdin 事件 JSON，输出 hookSpecificOutput（由 hooks.json 调用）
  system status|diagnose|apply|revert   等价写法
  help                           本帮助
"""


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # 控制台编码安全网：独立运行时 stdout 可能被重定向成 cp936，统一成 UTF-8 防 UnicodeEncodeError
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if not argv:
        print(HELP)
        return 0
    command = argv[0]
    rest = argv[1:]

    if command == "hook":
        return cmd_hook()
    if command in ("help", "--help", "-h"):
        print(HELP)
        return 0

    bundle = None
    positional: list[str] = []
    flags = {"force": False, "dry_run": False}
    i = 0
    while i < len(rest):
        a = rest[i]
        if a == "--bundle":
            i += 1
            bundle = rest[i] if i < len(rest) else None
        elif a.startswith("--bundle="):
            bundle = a[len("--bundle="):]
        elif a == "--force":
            flags["force"] = True
        elif a == "--dry-run":
            flags["dry_run"] = True
        elif a.startswith("--"):
            pass
        else:
            positional.append(a)
        i += 1

    try:
        if command == "status":
            return print_status(False)
        if command == "diagnose":
            return print_status(True)
        if command in ("apply", "revert"):
            ok = run_op(command, bundle=bundle, allow_discover=True,
                        dry_run=flags["dry_run"], force=flags["force"], guard_running=True)
            return 0 if ok else 1
        if command == "on":
            return cmd_toggle("enabled", True)
        if command == "off":
            return cmd_toggle("enabled", False)
        if command in ("boost", "session"):
            return cmd_toggle(command, (positional[0] if positional else "on").lower() != "off")
        if command == "probe":
            return cmd_probe()
        if command == "layer":
            return cmd_layer()
        if command == "system":
            sub = positional[0] if positional else "status"
            if sub == "status":
                return print_status(False)
            if sub == "diagnose":
                return print_status(True)
            if sub in ("apply", "revert"):
                ok = run_op(sub, bundle=bundle, allow_discover=True,
                            dry_run=flags["dry_run"], force=flags["force"], guard_running=True)
                return 0 if ok else 1
            raise GennError("用法: system [status|diagnose|apply|revert] [--force]")
        print(f"未知命令: {command}")
        print(HELP)
        return 1
    except GennError as exc:
        print(f"[!] {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
