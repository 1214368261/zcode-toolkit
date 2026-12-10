#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""特性表的加载与结构校验。

职责边界：只把 JSON 读成不可变对象并证明它自洽，**不接触任何 bundle 字节**。
校验失败一律抛 TableError，由调用方翻译成退出码（写盘 3 / --check 13）。

为什么这些规则是硬性的：引擎的 locate() 依赖两条前提——替换 op 的 old 足够长
（>=8，唯一字面量即可定位）、插入 op 的 right 前 70 字符足够长（>=20，右锚点
唯一）。数据违反前提时引擎只会返回 -1（失配），而"失配"在 20 项里很难被人肉
发现，所以必须在加载期就拦下。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Collection, List, Sequence, Tuple

MIN_OLD_LEN = 8
ANCHOR = 70
MIN_ANCHOR_LEN = 20
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


class TableError(ValueError):
    """表结构不合法。消息里必须点名出错的 feature / op / 字段。"""


@dataclass(frozen=True)
class Op:
    """一条改写指令。

    old    : 要替换的原串；为空表示纯插入。
    new    : 替换后的串；插入模式下即插入内容。
    left   : 左上下文，仅用于多命中消歧打分。
    right  : 右上下文，插入模式下是定位锚点（取前 ANCHOR 字符）。
    """

    old: str
    new: str
    left: str
    right: str


@dataclass(frozen=True)
class Feature:
    """一个可开关的功能项，含一到多条 op。"""

    id: str
    name: str
    switch: str
    ops: Tuple[Op, ...]


@dataclass(frozen=True)
class Table:
    """某个 ZCode 版本对应的一整张表。"""

    version: str
    base_sha: str
    base_bytes: int
    enhanced_sha: str
    enhanced_bytes: int
    features: Tuple[Feature, ...]

    def switches(self) -> Tuple[str, ...]:
        """按表中出现顺序返回去重后的开关名列表。"""
        seen, out = set(), []
        for f in self.features:
            if f.switch not in seen:
                seen.add(f.switch)
                out.append(f.switch)
        return tuple(out)

    def for_switches(self, enabled: Collection[str]) -> List[Feature]:
        """挑出属于已启用开关的 feature；未知开关名静默忽略。"""
        return [f for f in self.features if f.switch in enabled]


def load(path: Path) -> Table:
    """读取并校验资产表。

    Args:
        path: 资产 JSON 路径。

    Returns:
        不可变 Table。

    Raises:
        TableError: 文件缺失、JSON 非法、或任何结构规则不满足。
    """
    p = Path(path)
    if not p.is_file():
        raise TableError("资产表不存在: %s" % p)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise TableError("资产表不是合法 JSON: %s (%s)" % (p, exc))
    t = _build(raw)
    validate(t)
    return t


def _build(raw: dict) -> Table:
    """把原始 JSON 字典转成 Table（不做校验，校验交给 validate）。"""
    feats = []
    for f in raw.get("features", []):
        ops = tuple(
            Op(
                # 真实资产里 resetOrder.ops[0] 的 left/right 是 JSON null：键存在但值
                # 为 null，`o.get(k, "")` 会返回 None 而不是 ""，后续 len(None) 直接炸。
                old=o.get("old") or "",
                new=o.get("new") or "",
                left=o.get("left") or "",
                right=o.get("right") or "",
            )
            for o in f.get("ops", [])
        )
        feats.append(Feature(
            id=f.get("id", ""),
            name=f.get("name", ""),
            switch=f.get("switch", ""),
            ops=ops,
        ))
    return Table(
        version=str(raw.get("version", "")),
        base_sha=str(raw.get("baseSha", "")),
        base_bytes=int(raw.get("baseBytes", 0) or 0),
        enhanced_sha=str(raw.get("enhancedSha", "")),
        enhanced_bytes=int(raw.get("enhancedBytes", 0) or 0),
        features=tuple(feats),
    )


def validate(table: Table) -> None:
    """逐条检查结构规则，把问题汇总成一条 TableError 抛出。

    校验项：版本/哈希/体量、feature 数量、id 唯一与命名、switch 非空、
    ops 非空、op 的替换/插入形态前提、以及 new 非空且不等于 old。

    Args:
        table: 待校验的表。

    Raises:
        TableError: 只要有一条规则不满足，消息里逐条列出全部问题。
    """
    problems: List[str] = []
    if not table.version:
        problems.append("version 为空")
    if not _SHA_RE.match(table.base_sha):
        problems.append("baseSha 不是 64 位小写十六进制: %r" % table.base_sha)
    if not _SHA_RE.match(table.enhanced_sha):
        problems.append("enhancedSha 不是 64 位小写十六进制: %r" % table.enhanced_sha)
    if table.base_bytes <= 0:
        problems.append("baseBytes 必须为正整数")
    if table.enhanced_bytes <= 0:
        problems.append("enhancedBytes 必须为正整数")
    if not table.features:
        problems.append("features 为空")

    seen = set()
    for f in table.features:
        if not f.id:
            problems.append("存在 id 为空的 feature")
            continue
        if not _ID_RE.match(f.id):
            problems.append("feature id 不合规: %r" % f.id)
        if f.id in seen:
            problems.append("feature id 重复: %s" % f.id)
        seen.add(f.id)
        if not f.switch:
            problems.append("%s: switch 为空" % f.id)
        if not f.ops:
            problems.append("%s: ops 为空" % f.id)
        for i, op in enumerate(f.ops):
            tag = "%s.ops[%d]" % (f.id, i)
            if not op.new:
                problems.append("%s: new 为空" % tag)
            if op.old and op.old == op.new:
                problems.append("%s: old 与 new 相同" % tag)
            if op.old:
                if len(op.old) < MIN_OLD_LEN:
                    problems.append(
                        "%s: old 太短 (%d < %d)，无法唯一字面量定位"
                        % (tag, len(op.old), MIN_OLD_LEN))
            else:
                if len(op.right[:ANCHOR]) < MIN_ANCHOR_LEN:
                    problems.append(
                        "%s: right 锚点太短 (%d < %d)，插入无法定位"
                        % (tag, len(op.right[:ANCHOR]), MIN_ANCHOR_LEN))
    if problems:
        raise TableError("资产表校验失败:\n  - " + "\n  - ".join(problems))
