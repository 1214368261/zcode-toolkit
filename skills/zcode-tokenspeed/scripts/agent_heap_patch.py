#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""宿主 Agent 独立 Node 大堆补丁（开关键：``agent_heap_8g``，默认 8192 MB）。

背景
----
ZCode 桌面端默认用 Electron 自带的 ``process.execPath`` 加 ``ELECTRON_RUN_AS_NODE=1``
来拉起 ``zcode.cjs app-server``。Electron 内置 V8 的指针压缩堆上限实测被硬钳在
4192 MB（``--max-old-space-size`` 与 ``NODE_OPTIONS`` 都调不大），并发子代理多、长会话
消息水合（hydrate）压力大时，堆涨到约 3.7~3.9 GB 就抛
``FATAL ERROR: CALL_AND_RETRY_LAST Allocation failed - JavaScript heap out of memory``，
宿主以退出码 134（``AgentOutOfMemory``）崩溃并被自动重启。

原理
----
改写 ``app.asar`` 内 ``out/host/*.js`` 中的 ``resolveDefaultZCodeAgentCommand`` 函数
（压缩名常为 ``Dl``）：

1. 保留原生 ``ZCODE_AGENT_SERVER_COMMAND`` 显式覆盖分支（上游语义不变，锚点也保留用于幂等识别）。
2. 在默认分支 ``r = iE(t) ?? aE(t)`` 拿到原生启动描述后，尝试解析本机独立 ``node.exe``
   （优先 ``ZCODE_AGENT_NODE_BIN``，再依次查 ``PATH``、``NVM_SYMLINK``、``ProgramFiles\\nodejs``，
   逐个校验真实可执行且 ``node:sqlite`` 支持 ``isTransaction`` 属性，结果缓存在
   ``process.__zcodeHeap8gNodeBin`` 只探一次）。
3. 找到独立 Node 时，仅替换 ``command`` 与前置 ``--max-old-space-size=<MB>``（MB 可由
   ``ZCODE_AGENT_HEAP_MB`` 覆盖，合法区间 1024~32768，默认 8192），**完整保留**
   ``r.args``、``storagePreparationEntry``、``cwd``，并给 ``Cl(..., presentationSurface)``
   保持 ``supportsStorageStartup: true``，因此存储启动预检（``--prepare-storage`` Worker）
   与握手照常通过。同时从子进程 ``env`` 中去掉仅 Electron 需要的 ``ELECTRON_RUN_AS_NODE``。
4. 找不到合格独立 Node 或任何一步抛异常时静默回退原生 ``r``（``catch`` 兜底），绝不导致启动失败。

写入与还原
----------
通过 ``zcode_patcher._repack_asar`` 流式重打包原子替换（只改命中的 ``Dl`` 所在条目，其它补丁
条目原样字节拷贝），还原（``--revert``）时按当前压缩符号名重建原版 ``Dl`` 函数体精确写回。
客户端运行中本函数不会被直接写盘（``zcode_patcher`` 预检 + ``sync.PATCHES`` 的 ``repack=True``
双重保证），统一交给退出后看护落盘。

线程/并发约束：无跨进程共享可变状态；写盘互斥由 ``_repack_asar`` 内部的 ``_AsarWriteLock`` 保证。
"""

from __future__ import annotations

import base64
import os
import json
import re
import sys
from pathlib import Path

#: 补丁版本标记（注释形式嵌入函数体首行）。升级替换逻辑时递增版本号即可让旧版识别为 stale。
HEAP_MARKER = b"zcode-tokenspeed:heap8g v2"

#: 独立 Node 能力探针脚本：ZCode SQLite 迁移器断言 ``db.isTransaction === !!transactionOpen``，
#: 而 ``isTransaction`` 在 Node v22.14.0 等旧版 ``node:sqlite`` 的 ``DatabaseSync`` 上不存在
#: （``undefined !== false`` 恒成立，直接抛 ``Migration transaction ownership mismatch`` 使 Agent
#: 进程启动即退出并被宿主无限重启），因此必须实测该能力而非仅判断版本号 >= 20。
#: 支持时向 stdout 输出 ``"1"``；缺 ``node:sqlite``、无该属性或探针抛异常时输出 ``"0"``。
#: 只打开内存库 ``:memory:`` 并立即关闭，不触碰磁盘文件，可通过 ``node --no-warnings -e`` 直接执行。
_NODE_PROBE_JS = (
    "try{const {DatabaseSync}=require('node:sqlite');const d=new DatabaseSync(':memory:');"
    "const ok='isTransaction' in d;d.close();process.stdout.write(ok?'1':'0')}"
    "catch(_){process.stdout.write('0')}"
)

#: 原生 ``Dl`` 锚点，上游显式覆盖环境变量分支的标志子串。
ANCHOR = b"process.env.ZCODE_AGENT_SERVER_COMMAND?.trim()"

#: 侧车记录文件名后缀（仅作审计留档，不参与还原正确性）。
SIDECAR_SUFFIX = ".heap8g-patch.json"

#: 单条目最大扫描尺寸（``Dl`` 所在的 host chunk 实测约 325 KB，留足余量同时避免扫大二进制）。
_MAX_ENTRY_SIZE = 3 * 1024 * 1024

_FUNC_HEAD_RE = re.compile(
    rb"function\s+([A-Za-z_$][\w$]*)\s*\(\s*([A-Za-z_$][\w$]*)\s*\)\s*\{"
)
_N_ARGS_RE = re.compile(
    rb"([A-Za-z_$][\w$]*)\(process\.env\.ZCODE_AGENT_SERVER_ARGS_JSON\)"
)


def _zp(zp=None):
    """惰性取得 ``zcode_patcher`` 模块。

    由 ``zcode_patcher.py`` 调用时由调用方显式传入 ``sys.modules[__name__]``，避免把以
    ``__main__`` 执行的脚本再按模块名执行一遍；独立导入测试时回退普通 import。
    """
    if zp is not None:
        return zp
    import zcode_patcher as z
    return z


def _match_brace(js: bytes, open_pos: int) -> int:
    """从 ``open_pos`` 处的 ``{`` 起配对大括号，返回闭合 ``}`` 的下标（找不到返回 -1）。

    扫描时跳过单/双引号字符串、模板字符串与行/块注释里的花括号，防止字符串中的 ``{`` 干扰配对。
    """
    depth = 0
    i = open_pos
    n = len(js)
    while i < n:
        ch = js[i]
        if ch in (0x27, 0x22, 0x60):  # ' " `
            quote = ch
            i += 1
            while i < n:
                c = js[i]
                if c == 0x5C:  # 反斜杠转义
                    i += 2
                    continue
                if c == quote:
                    break
                i += 1
        elif ch == 0x2F and i + 1 < n and js[i + 1] == 0x2F:  # //
            nl = js.find(b"\n", i + 2)
            i = n if nl < 0 else nl
        elif ch == 0x2F and i + 1 < n and js[i + 1] == 0x2A:  # /*
            end = js.find(b"*/", i + 2)
            i = n if end < 0 else end + 1
        elif ch == 0x7B:  # {
            depth += 1
        elif ch == 0x7D:  # }
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _extract_dl(entry_bytes: bytes):
    """在条目字节里定位 ``Dl`` 函数，返回 ``(start, end, ids_dict)``；找不到返回 ``None``。

    ``end`` 为闭区间 ``}`` 的后一字节偏移（切片 ``entry_bytes[start:end]`` 即完整函数源码）。
    ``ids`` 保存从当前函数体里动态捕获的 5 个外部压缩符号（``Cl``/``nE``/``iE``/``aE``/``sE``），
    因此兼容官方原版 ``Dl``、历史手改 ``Dl`` 与本插件已注入的 ``Dl``。
    """
    pos = entry_bytes.find(ANCHOR)
    while pos >= 0:
        h_start = entry_bytes.rfind(b"function ", 0, pos)
        while h_start >= 0:
            m = _FUNC_HEAD_RE.match(entry_bytes, h_start)
            if m and m.start() == h_start and h_start < pos:
                open_brace = m.end() - 1
                close_brace = _match_brace(entry_bytes, open_brace)
                if open_brace < pos < close_brace and close_brace - open_brace < 6000:
                    end = close_brace + 1
                    fn_bytes = entry_bytes[h_start:end]
                    ids = _parse_ids(fn_bytes, m.group(2).decode("ascii"))
                    if ids is not None:
                        return h_start, end, ids
                    break
            h_start = entry_bytes.rfind(b"function ", 0, h_start)
        pos = entry_bytes.find(ANCHOR, pos + len(ANCHOR))
    return None


def _parse_ids(fn_bytes: bytes, param: str):
    """从函数源码提取外部函数压缩符号名；任一关键符号缺失返回 ``None``。"""
    ne_m = _N_ARGS_RE.search(fn_bytes)
    # 末次 `return <Ident>(...` 对应最终返回 Cl(...) 的语句（兼容 if(e)return Cl 与手改版）。
    ret_ms = list(re.finditer(rb"return\s+([A-Za-z_$][\w$]*)\(", fn_bytes))
    pair_m = re.search(rb"([A-Za-z_$][\w$]*)\(" + re.escape(param.encode())
                       + rb"\)\?\?([A-Za-z_$][\w$]*)\(" + re.escape(param.encode()) + rb"\)", fn_bytes)
    tail_m = re.search(rb":([A-Za-z_$][\w$]*)\(" + re.escape(param.encode())
                       + rb"\)," + re.escape(param.encode()) + rb"\.presentationSurface\)\}$", fn_bytes)
    fn_head = _FUNC_HEAD_RE.match(fn_bytes)
    if not (fn_head and ne_m and ret_ms and pair_m and tail_m):
        return None
    return {
        "fn": fn_head.group(1).decode("ascii"),
        "p": param,
        "cl": ret_ms[-1].group(1).decode("ascii"),
        "ne": ne_m.group(1).decode("ascii"),
        "ie": pair_m.group(1).decode("ascii"),
        "ae": pair_m.group(2).decode("ascii"),
        "se": tail_m.group(1).decode("ascii"),
    }


def build_stock(ids: dict) -> bytes:
    """按捕获到的压缩符号重建官方原版 ``Dl`` 源码（用于 ``--revert`` 精确还原）。"""
    fn, p = ids["fn"], ids["p"]
    return (
        f"function {fn}({p}){{let e=process.env.ZCODE_AGENT_SERVER_COMMAND?.trim();"
        f"if(e)return {ids['cl']}({{command:e,args:{ids['ne']}(process.env.ZCODE_AGENT_SERVER_ARGS_JSON)"
        f"??[\"app-server\",\"--stdio\"],cwd:process.env.ZCODE_AGENT_SERVER_CWD?.trim()||{p}.workspacePath}},"
        f"{p}.presentationSurface);let r={ids['ie']}({p})??{ids['ae']}({p});"
        f"return {ids['cl']}(r?{{...r,supportsStorageStartup:!0}}:{ids['se']}({p}),{p}.presentationSurface)}}"
    ).encode("utf-8")


def build_patched(ids: dict) -> bytes:
    """构建带 ``agent_heap_8g`` 标记与独立 Node 大堆解析逻辑的 ``Dl`` 源码。"""
    fn, p = ids["fn"], ids["p"]
    probe_arg = json.dumps(_NODE_PROBE_JS)
    js = (
        f"function {fn}({p}){{/*" + HEAP_MARKER.decode("ascii") + f"*/"
        f"let e=process.env.ZCODE_AGENT_SERVER_COMMAND?.trim();"
        f"if(e)return {ids['cl']}({{command:e,args:{ids['ne']}(process.env.ZCODE_AGENT_SERVER_ARGS_JSON)"
        f"??[\"app-server\",\"--stdio\"],cwd:process.env.ZCODE_AGENT_SERVER_CWD?.trim()||{p}.workspacePath}},"
        f"{p}.presentationSurface);"
        f"let r={ids['ie']}({p})??{ids['ae']}({p});"
        f"if(r)try{{"
        f"let n=(process.__zcodeHeap8gNodeBin!==void 0?process.__zcodeHeap8gNodeBin:"
        f"(process.__zcodeHeap8gNodeBin=(()=>{{try{{"
        f"let fs=process.getBuiltinModule(\"node:fs\"),cp=process.getBuiltinModule(\"node:child_process\"),"
        f"sep=process.platform===\"win32\"?\"\\\\\":\"/\",exe=process.platform===\"win32\"?\"node.exe\":\"node\",C=[],"
        f"u=process.env.ZCODE_AGENT_NODE_BIN;if(u)C.push(u);"
        f"for(let q of (process.env.PATH||\"\").split(process.platform===\"win32\"?\";\":\":\"))if(q)C.push(q+sep+exe);"
        f"if(process.env.NVM_SYMLINK)C.push(process.env.NVM_SYMLINK+sep+exe);"
        f"if(process.env.ProgramFiles&&process.platform===\"win32\")C.push(process.env.ProgramFiles+\"\\\\nodejs\\\\node.exe\");"
        f"for(let c of C){{try{{if(!fs.existsSync(c))continue;"
        f"let r=cp.spawnSync(c,[\"--no-warnings\",\"-e\",{probe_arg}],"
        f"{{encoding:\"utf8\",timeout:1500,windowsHide:!0}});"
        f"if(r&&r.status===0&&String(r.stdout).trim()===\"1\")return c}}catch(_){{}}}}"
        f"return\"\"}}catch(_){{return\"\"}}}})()));"
        f"if(n){{let m=parseInt(process.env.ZCODE_AGENT_HEAP_MB||\"8192\",10);"
        f"if(!(m>=1024&&m<=32768))m=8192;let ev={{...r.env}};delete ev.ELECTRON_RUN_AS_NODE;"
        f"r={{...r,command:n,args:[\"--max-old-space-size=\"+m,...r.args],env:ev}}}}"
        f"}}catch(_){{}}"
        f"return {ids['cl']}(r?{{...r,supportsStorageStartup:!0}}:{ids['se']}({p}),{p}.presentationSurface)}}"
    )
    return js.encode("utf-8")


def _state_of(fn_bytes: bytes, ids: dict) -> str:
    """判定当前 ``Dl`` 切片补丁状态：``on`` / ``stale`` / ``off``。"""
    if HEAP_MARKER in fn_bytes:
        return "on" if fn_bytes == build_patched(ids) else "stale"
    return "off"


def _find_dl_in_asar(asar: Path, zp):
    """在 ``app.asar`` 中定位含 ``Dl`` 的 ``out/host``（或兜底其它 JS）条目。

    返回 ``(entry_path, old_entry_bytes, start, end, ids)``；未找到返回 ``None``。
    采用流式分块读文件内容（单条目上限 ``_MAX_ENTRY_SIZE``），不把 389 MB 整包读进内存。
    """
    z = _zp(zp)
    raw_head, data_start = _read_asar_prefix(z, asar)
    candidates = []
    for path, ent in z._asar_walk_entries(raw_head):
        p = str(path)
        size = int(ent.get("size", 0))
        if not (0 < size <= _MAX_ENTRY_SIZE):
            continue
        if p.startswith("out/host/") and p.endswith((".js", ".cjs", ".mjs")):
            candidates.append((0, p, ent))
        elif p.endswith((".js", ".cjs", ".mjs")) and not p.startswith("out/renderer/"):
            candidates.append((1, p, ent))
    candidates.sort(key=lambda x: x[0])
    for _prio, path, ent in candidates:
        off = data_start + int(ent["offset"])
        size = int(ent["size"])
        with open(asar, "rb") as f:
            f.seek(off)
            blob = f.read(size)
        if ANCHOR not in blob:
            continue
        ext = _extract_dl(blob)
        if ext is not None:
            start, end, ids = ext
            return path, blob, start, end, ids
    return None


def _read_asar_prefix(zp_mod, asar: Path):
    """读取 asar 头部 JSON 与数据区起始偏移（只读头部几 KB，不读整包）。"""
    import struct
    with open(asar, "rb") as f:
        head = f.read(16)
        if len(head) < 16:
            raise ValueError("app.asar 文件过小，非有效 asar")
        header_size = struct.unpack("<I", head[4:8])[0]
        json_len = struct.unpack("<I", head[12:16])[0]
        f.seek(16)
        header = json.loads(f.read(json_len).decode("utf-8"))
    return header, 8 + header_size


def _sidecar_path(asar: Path) -> Path:
    return Path(str(asar) + SIDECAR_SUFFIX)


def _write_sidecar(asar: Path, entry_path: str, original_fn: bytes, patched: bool) -> None:
    """尽力写审计侧车（失败只打印不阻断主流程）。"""
    try:
        data = {
            "entry": entry_path,
            "patched": patched,
            "marker": HEAP_MARKER.decode("ascii"),
            "original_dl_b64": base64.b64encode(original_fn).decode("ascii"),
        }
        _sidecar_path(asar).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as e:
        print(f"    [!] 侧车记录写入失败（不影响补丁）：{e}")


def _cleanup_manual_env_overrides() -> None:
    """插件版 8G 补丁生效后，清理早先手工写入的 ``ZCODE_AGENT_SERVER_*`` 用户环境变量。

    早先手工切 8G 的变通方案在 ``HKCU\Environment`` 写了这三个变量；若不清掉，
    插件 ``Dl`` 会优先进入 ``ZCODE_AGENT_SERVER_COMMAND`` 显式覆盖分支，拿不到
    ``storagePreparationEntry``，再次触发「无法完成启动准备」弹窗。清理失败不影响补丁本身。
    """
    if os.name != "nt":
        return
    try:
        import ctypes
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                            winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
            for name in ("ZCODE_AGENT_SERVER_COMMAND",
                         "ZCODE_AGENT_SERVER_ARGS_JSON",
                         "ZCODE_AGENT_SERVER_CWD"):
                try:
                    winreg.DeleteValue(key, name)
                    print(f"  [-] 已清理手工环境变量 {name}，后续由插件统一托管 8G 内存")
                except FileNotFoundError:
                    pass
        res = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, ctypes.byref(res))
    except Exception as e:
        print(f"  [~] 清理手工环境变量时跳过：{type(e).__name__}: {e}")



def process_agent_heap(asar: Path, check_only: bool, revert: bool, *,
                       dry_run: bool = False, zp=None) -> bool:
    """``zcode_patcher`` 补丁入口：检查 / 应用 / 还原 Agent 独立 Node 8G 内存堆补丁。

    :param asar: 目标 ``app.asar`` 路径。
    :param check_only: True 时只读检查并输出 ``已打`` / ``未打`` / ``含旧版组件`` / ``不适用`` 措辞。
    :param revert: True 时还原官方原版 ``Dl``；False 时注入/更新插件 ``Dl``。
    :param dry_run: True 时只预演计算不写盘。
    :param zp: ``zcode_patcher`` 模块对象（由 ``zcode_patcher.py`` 显式传入避免重执行 ``__main__``）。
    :return: True 表示成功或本补丁不适用；False 表示写入失败。
    """
    asar = Path(asar)
    z = _zp(zp)
    found = _find_dl_in_asar(asar, z)
    if found is None:
        print(f"  [-] {asar.name} | 本补丁不适用（未找到宿主 Agent 启动命令解析锚点）")
        return True
    entry_path, blob, start, end, ids = found
    current_fn = blob[start:end]
    state = _state_of(current_fn, ids)
    # 首次打上时留一份原版字节在侧车便于审计；若已是手改版，build_stock 重建的仍是上游原版结构。
    stock_fn = build_stock(ids)
    patched_fn = build_patched(ids)

    if check_only:
        if state == "on":
            print(f"  [✓] {asar.name} | 已打（Agent 独立 Node 8G 内存堆，重启客户端后生效）")
        elif state == "stale":
            print(f"  [~] {asar.name} | 已打（含旧版组件，重跑可更新：Agent 独立 Node 8G 内存堆）")
        else:
            print(f"  [ ] {asar.name} | 未打（Agent 独立 Node 8G 内存堆）")
        return True

    target_fn = stock_fn if revert else patched_fn
    if current_fn == target_fn:
        if not revert:
            _cleanup_manual_env_overrides()
        print(f"  [✓] {asar.name} | Agent 独立 Node 8G 内存堆已是目标状态（幂等跳过）")
        return True
    if dry_run:
        print(f"  [预演] {asar.name} | 将改写 {entry_path} 内 {ids['fn']} "
              f"({len(current_fn)} B -> {len(target_fn)} B)")
        return True

    try:
        new_blob = blob[:start] + target_fn + blob[end:]
        z._repack_asar(asar, {entry_path: new_blob}, set())
    except Exception as e:
        print(f"  [!] {asar.name} 写入失败：{type(e).__name__}: {e}")
        return False

    # 回读校验：确认重打包后目标切片确实为新函数体
    verify = _find_dl_in_asar(asar, z)
    ok = bool(verify) and verify[1][verify[2]:verify[3]] == target_fn
    _write_sidecar(asar, entry_path, stock_fn, not revert)
    if ok:
        if not revert:
            _cleanup_manual_env_overrides()
        print(f"  [✓] {asar.name} | 已{'还原原版' if revert else '打入 Agent 独立 Node 8G 内存堆'}"
              f"（需完全退出并重启客户端生效）")
    else:
        print(f"  [!] {asar.name} 写入后回读校验不符")
    return ok


# 保证直接以脚本方式调试时 stdout 中文不触发 cp936 编码异常
if __name__ == "__main__":
    sys.exit(0)
