#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""特性表模式：把 4.2.0 的 20 个 renderer 功能按开关写进 app.asar。

设计要点（与仓库既有脚本的分工）：

* **只重写一个 asar 条目** —— `out/renderer/assets/styles-*.js`。整包重打包由
  `zcode_patcher._repack_asar` 完成（它会重排 offset、重算 integrity、持写锁、
  写临时文件后回读校验再原子替换）。
* **干净基线单独存盘** —— `<asar>.table.base.js`。不复用整包 `.bak`：tps 等注入
  补丁也会重写同一个 asar，整包备份的指纹会被它们刷新，混用会让"关开关"失去
  可回退的原始文本。基线文件的 sha 必须等于特性表的 `baseSha` 才允许动手。
* **无状态可查** —— 三个 sha（基线 / 当前 / 全开产物）就足以判断
  on / off / stale，不需要记录"上次打过什么"。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import List, Sequence, Tuple

import patch_engine
import patch_table
import zcode_patcher as zp

EXIT_OK = 0          # 全部成功（--features-check 下的"已就绪"）
EXIT_PARTIAL = 1     # 部分安装点失败
EXIT_NO_TABLE = 3    # 表不可用 / 版本不匹配 / 有 op 失配
EXIT_INTEGRITY = 4   # 产物没过校验，拒绝落盘

CHECK_ON = 0         # --features-check：已就绪（与 EXIT_OK 同值，sync.py 只认 0）
CHECK_OFF = 11       # --features-check：未打
CHECK_STALE = 12     # --features-check：打过但与本表不一致
CHECK_NA = 13        # --features-check：没有可用的客户端 / 表

ASSET_DIR = Path(__file__).resolve().parent.parent / "assets"
TABLE_GLOB = "features-*.json"


def pick_table_asset(asset_dir: Path, version: str | None) -> Path:
    """按客户端版本挑特性表；找不到对应版本时退回最新一张。

    Args:
        asset_dir: 资产目录（`skills/zcode-tokenspeed/assets`）。
        version: 客户端版本，如 "4.2.0"；未知时传 None。

    Returns:
        选中的资产路径。

    Raises:
        FileNotFoundError: 目录里一张表都没有。
    """
    files = sorted(asset_dir.glob(TABLE_GLOB))
    if not files:
        raise FileNotFoundError("资产目录里没有 %s" % TABLE_GLOB)
    if version:
        want = "features-%s.json" % version
        for f in files:
            if f.name == want:
                return f
    return files[-1]


def entry_candidates(header: dict) -> List[Tuple[str, int]]:
    """列出 asar 里所有 renderer 资产候选 [(路径, 字节数)]。"""
    return [(name, int(ent.get("size") or 0))
            for name, ent in zp._asar_walk_entries(header)]


def read_entry(asar: Path, name: str) -> bytes:
    """只读一个条目的字节：先读头，再 seek 读数据区，不把整包读进内存。

    Args:
        asar: app.asar 路径。
        name: 条目相对路径。

    Returns:
        条目原始字节。

    Raises:
        patch_engine.EntryNotFound: 条目不存在。
    """
    header, data_start = zp._read_asar_header(asar)
    ent = zp._asar_find_entry(header, name)
    if ent is None:
        raise patch_engine.EntryNotFound(name)
    with open(asar, "rb") as f:
        f.seek(data_start + int(ent["offset"]))
        return f.read(int(ent["size"]))


def sha256(data: bytes) -> str:
    """字节串的 sha256 十六进制摘要。"""
    return hashlib.sha256(data).hexdigest()


def base_path(asar: Path) -> Path:
    """干净基线副本路径（与 asar 同目录、同前缀）。"""
    return asar.with_name(asar.name + ".table.base.js")


def state_path(asar: Path) -> Path:
    """基线元信息路径（记录 baseSha / 条目名 / 版本）。"""
    return asar.with_name(asar.name + ".table.state.json")


def _load_state(asar: Path) -> dict:
    p = state_path(asar)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(asar: Path, entry: str, base_sha: str, version: str | None,
                switches: Sequence[str] | None = None) -> None:
    """写基线元信息；`switches` 为 None 时保留原有记录（不覆盖已装开关）。

    `switches` 是 `--features-check` 的唯一记忆来源：调用方不重复传开关时，
    只能靠它判断"上次到底装了什么"，否则空开关会被误读成"什么都没装"。
    """
    old = _load_state(asar)
    data = dict(old)
    data.update({"entry": entry, "baseSha": base_sha, "version": version})
    if switches is not None:
        data["switches"] = sorted(switches)
    state_path(asar).write_text(json.dumps(data, ensure_ascii=False),
                                encoding="utf-8")


def ensure_base(asar: Path, table: patch_table.Table, entry: str,
                dry_run: bool = False) -> bytes:
    """取出该 asar 的干净基线文本，必要时从当前文件固化成基线副本。

    Args:
        asar: app.asar。
        table: 特性表（用其 baseSha 判定版本是否对上）。
        entry: renderer 条目相对路径。
        dry_run: 预演模式下不落盘基线副本（只读当前文件）。

    Returns:
        干净基线字节。

    Raises:
        patch_engine.EntryNotFound: 当前条目既不是基线版本也不是本表产物
            （客户端升级过，或别的补丁改过它）。
    """
    bp = base_path(asar)
    if bp.is_file():
        data = bp.read_bytes()
        if sha256(data) == table.base_sha:
            return data
    cur = read_entry(asar, entry)
    if sha256(cur) == table.base_sha:
        if not dry_run:
            bp.write_bytes(cur)
            _save_state(asar, entry, table.base_sha, table.version)
        return cur
    raise patch_engine.EntryNotFound(
        "%s 既不是基线 %s… 也不是本表产物（客户端已升级或该条目被其他补丁改过）"
        % (entry, table.base_sha[:16]))


def run_one(asar: Path, table: patch_table.Table, enabled: Sequence[str], *,
            check: bool, revert: bool, dry_run: bool,
            version: str | None) -> int:
    """对单个安装点执行一次特性表操作。

    Args:
        asar: app.asar 路径。
        table: 特性表。
        enabled: 已启用的开关名（revert 时忽略）。
        check: 只检查状态，不写盘。
        revert: 用基线覆盖当前条目。
        dry_run: 预演，不写盘。
        version: 客户端版本。

    Returns:
        EXIT_* / CHECK_* 退出码。
    """
    if check and not list(enabled):
        enabled = tuple(_load_state(asar).get("switches") or ())
    header, _ = zp._read_asar_header(asar)
    try:
        entry = patch_engine.choose_entry(entry_candidates(header))
    except patch_engine.EntryNotFound as e:
        print("[!] %s\n    找不到 renderer bundle：%s" % (asar, e))
        return EXIT_NO_TABLE

    features = table.for_switches(enabled) if not revert else ()
    try:
        base = ensure_base(asar, table, entry, dry_run=dry_run)
    except patch_engine.EntryNotFound as e:
        print("[!] %s\n    %s" % (asar, e))
        return EXIT_NO_TABLE

    cur = read_entry(asar, entry)
    if revert:
        target = base
        tag = "还原"
    else:
        out = patch_engine.apply_table(base.decode("utf-8"), list(features))
        failed = out.failed()
        if failed:
            for fo in out.features:
                bad = [o for o in fo.ops if o.action == "failed"]
                if bad:
                    print("[!] %s  op#%d 定位失败（表与 bundle 不匹配）"
                          % (fo.feature_id, bad[0].index))
            print("[!] %s\n    %d 个功能失配，未写盘" % (asar, len(failed)))
            return EXIT_NO_TABLE
        problems = patch_engine.verify(
            out.text, table, list(features),
            base_text=base.decode("utf-8"),
            check_sha=len(features) == len(table.features))
        if problems:
            print("[!] %s\n    产物校验未通过，未写盘：" % asar)
            for p in problems:
                print("      -", p)
            return EXIT_INTEGRITY
        target = out.text.encode("utf-8")
        tag = "应用（%d 个功能）" % len(features)

    if check:
        cur_sha, tgt_sha = sha256(cur), sha256(target)
        if revert:
            return CHECK_OFF if cur_sha == tgt_sha else CHECK_STALE
        if cur_sha == tgt_sha:
            print("[✓] %s 已是目标状态（%s）" % (asar.name, tgt_sha[:16]))
            return CHECK_OFF if not features else CHECK_ON
        return CHECK_OFF if cur_sha == table.base_sha else CHECK_STALE

    if sha256(cur) == sha256(target):
        print("[=] %s 无需改动（%s）" % (asar.name, sha256(target)[:16]))
        return EXIT_OK
    if dry_run:
        print("[~] %s 将%s：%s -> %s" % (asar.name, tag,
                                        sha256(cur)[:16], sha256(target)[:16]))
        return EXIT_OK
    size = zp._repack_asar(asar, {entry: target}, set())
    _save_state(asar, entry, table.base_sha, table.version,
                switches=() if revert else tuple(enabled))
    print("[+] %s\n    %s完成，%s 重写为 %s（%d 字节，asar %d 字节）"
          % (asar, tag, entry, sha256(target)[:16], len(target), size))
    return EXIT_OK


def _as_check(code: int) -> int:
    """把写盘模式的退出码折算成 --features-check 的语义码。

    契约：`--features-check` 只返回 0 / 11 / 12 / 13，绝不漏出 1–4
    （1–4 是"写盘模式"的语言，sync.py 会把它们当成失败）。
    """
    return {EXIT_OK: CHECK_ON, EXIT_PARTIAL: CHECK_STALE,
            EXIT_NO_TABLE: CHECK_NA, EXIT_INTEGRITY: CHECK_STALE}.get(code, code)


def run(asars: Sequence[Path], table: patch_table.Table,
        enabled: Sequence[str], *, check: bool, revert: bool, dry_run: bool,
        version: str | None) -> int:
    """对所有安装点执行，返回最严重的退出码（不提前中断）。

    Args:
        asars: app.asar 路径列表。
        table: 特性表。
        enabled: 已启用开关名序列。
        check / revert / dry_run / version: 语义同 `run_one`。

    Returns:
        聚合后的退出码。
    """
    rc = EXIT_OK
    for asar in asars:
        try:
            one = run_one(asar, table, enabled, check=check, revert=revert,
                          dry_run=dry_run, version=version)
        except Exception as e:                       # 任何异常都收敛成"这一处失败"
            print("[!] %s\n    执行失败：%s: %s" % (asar, type(e).__name__, e))
            one = EXIT_PARTIAL
        rc = max(rc, _as_check(one) if check else one)
    return rc


def list_switches(table: patch_table.Table) -> None:
    """打印开关清单：每个开关下有哪几个功能。"""
    for sw in table.switches():
        feats = [f for f in table.features if f.switch == sw]
        print("%-16s %2d 个功能  %s"
              % (sw, len(feats), ", ".join(f.id for f in feats)))
    print("\n共 %d 个开关 / %d 个功能 / %d 条 op"
          % (len(table.switches()), len(table.features),
             sum(len(f.ops) for f in table.features)))
