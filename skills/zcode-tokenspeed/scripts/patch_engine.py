#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""锚点改写引擎（纯函数，不读写文件）。

算法直接移植自 4.2.0 已验证实现（_e2e/fport2.cjs），产出 sha256 与表内
enhancedSha 逐字节相等，因此不要再"优化"打分或阈值。

三条分支：
  1. 替换 op：old 作字面量，出现 1 次即用；多次则按左右公共前后缀打分，
     最高分 >= MIN_SCORE 且无平票才采纳，否则失配。
  2. 插入 op：right[:70] 作锚点，唯一命中即用；多命中按左上下文公共后缀打分。
  3. 短 needle（< 8）：先右锚点、再左锚点；本表不存在此类 op，仅为兼容。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Sequence, Tuple

from patch_table import Feature, Op, Table

ANCHOR = 70
MIN_SCORE = 24
SHORT_NEEDLE = 8
MIN_ANCHOR = 20


def _occurrences(text: str, needle: str) -> List[int]:
    """返回 needle 在 text 中所有起始下标（允许重叠）。"""
    out: List[int] = []
    if not needle:
        return out
    start = 0
    limit = len(text) - len(needle)
    while start <= limit:
        i = text.find(needle, start)
        if i < 0:
            break
        out.append(i)
        start = i + 1
    return out


def _common_suffix(a: str, b: str) -> int:
    """a 与 b 的公共后缀长度。"""
    i, j, n = len(a) - 1, len(b) - 1, 0
    while i >= 0 and j >= 0 and a[i] == b[j]:
        i -= 1
        j -= 1
        n += 1
    return n


def _common_prefix(a: str, b: str) -> int:
    """a 与 b 的公共前缀长度。"""
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def _score_candidates(hits: Sequence[int],
                      score_of: Callable[[int], int]) -> int:
    """对多命中候选打分；最高分唯一且达标才返回下标，否则 -1。

    Args:
        hits: 候选起始下标。
        score_of: 下标 -> 分数。

    Returns:
        唯一最高分且 >= MIN_SCORE 的下标；平票或全不达标返回 -1。
    """
    best, best_score, tie = -1, -1, False
    for index in hits:
        score = score_of(index)
        if score > best_score:
            best, best_score, tie = index, score, False
        elif score == best_score:
            tie = True
    if tie or best_score < MIN_SCORE:
        return -1
    return best


def _locate_insertion(text: str, op: Op) -> int:
    """用右锚点定位插入点。"""
    key = op.right[:ANCHOR]
    if len(key) < MIN_ANCHOR:
        return -1
    hits = _occurrences(text, key)
    if len(hits) == 1:
        return hits[0]
    if not hits:
        return -1
    return _score_candidates(
        hits,
        lambda i: _common_suffix(text[max(0, i - len(op.left)):i], op.left))


def _locate_by_right_anchor(text: str, needle: str, op: Op) -> int:
    """短 needle：右锚点左侧紧邻内容必须等于 needle。"""
    key = op.right[:ANCHOR]
    if len(key) < MIN_ANCHOR:
        return -1
    cands = []
    for hit in _occurrences(text, key):
        start = hit - len(needle)
        if start >= 0 and text[start:hit] == needle:
            cands.append(start)
    if len(cands) == 1:
        return cands[0]
    if not cands:
        return -1
    return _score_candidates(
        cands,
        lambda i: _common_suffix(text[max(0, i - len(op.left)):i], op.left))


def _locate_by_left_anchor(text: str, needle: str, op: Op) -> int:
    """短 needle：左锚点右侧紧邻内容必须等于 needle。"""
    key = op.left[-ANCHOR:]
    if len(key) < MIN_ANCHOR:
        return -1
    cands = []
    for hit in _occurrences(text, key):
        start = hit + len(key)
        if text[start:start + len(needle)] == needle:
            cands.append(start)
    if len(cands) == 1:
        return cands[0]
    if not cands:
        return -1
    return _score_candidates(
        cands,
        lambda i: _common_prefix(
            text[i + len(needle):i + len(needle) + len(op.right)], op.right))


def locate(text: str, op: Op, needle: str) -> int:
    """定位一条 op 的作用点。

    Args:
        text: 目标 bundle 的完整文本。
        op: 改写指令（提供 left/right 上下文）。
        needle: 用来定位的串；替换模式传 op.old，插入模式传 ""。

    Returns:
        命中的起始下标；失配返回 -1。调用方**不得**把 -1 当"取第一处"。
    """
    if not needle:
        return _locate_insertion(text, op)
    if len(needle) < SHORT_NEEDLE:
        at = _locate_by_right_anchor(text, needle, op)
        if at >= 0:
            return at
        return _locate_by_left_anchor(text, needle, op)
    hits = _occurrences(text, needle)
    if not hits:
        return -1
    if len(hits) == 1:
        return hits[0]
    return _score_candidates(
        hits,
        lambda i: (_common_suffix(text[max(0, i - len(op.left)):i], op.left)
                   + _common_prefix(
                       text[i + len(needle):i + len(needle) + len(op.right)],
                       op.right)))
