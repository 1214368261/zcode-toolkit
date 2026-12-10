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

import hashlib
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


@dataclass
class OpOutcome:
    """单条 op 的执行结果。action ∈ applied / skipped / failed。"""

    index: int
    kind: str
    action: str
    at: int = -1


@dataclass
class FeatureOutcome:
    """单个 feature 的执行结果。"""

    feature_id: str
    ops: List[OpOutcome] = field(default_factory=list)

    def ok(self) -> bool:
        """是否所有 op 都 applied 或 skipped（无 failed 即通过）。"""
        return all(o.action != "failed" for o in self.ops)


@dataclass
class TableOutcome:
    """整表执行结果。"""

    text: str
    features: List[FeatureOutcome] = field(default_factory=list)

    def failed(self) -> List[str]:
        """返回存在失配 op 的 feature id 列表。"""
        return [f.feature_id for f in self.features if not f.ok()]


def apply_feature(text: str, feature: Feature) -> Tuple[str, FeatureOutcome]:
    """按 FeaturePatcher.ApplyFeature 的语义应用一个 feature。

    每条 op 先按 old 定位：命中则替换（applied）；未命中再看 new 是否已在
    （skipped，表示此前已打过）；两者都没有则记 failed 并**保持该 op 的文本
    不变**。

    插入型 op（old 为空）没有"原串"可判存在，改为**先看 new 是否已在文本里**：
    在则 skipped。这一步不改变干净基线下的产物（实测表内 3 条插入 payload 在
    4.2.0 基线中各出现 0 次），但让"同一开关连跑两次"真正幂等。

    同一 feature 内多条 op 顺序执行，后一条看到的是前一条改过的文本。

    Args:
        text: 当前 bundle 文本。
        feature: 要应用的 feature。

    Returns:
        (新文本, 执行结果)。即使有 failed 也返回已成功部分的文本，由调用方
        决定是否落盘（表驱动分支的规则是：有 failed 就整体不落盘）。
    """
    outcome = FeatureOutcome(feature_id=feature.id)
    for i, op in enumerate(feature.ops):
        kind = "replace" if op.old else "insert"
        if kind == "insert" and op.new in text:
            outcome.ops.append(OpOutcome(i, kind, "skipped", -1))
            continue
        at = locate(text, op, op.old)
        if at >= 0:
            text = text[:at] + op.new + text[at + len(op.old):]
            outcome.ops.append(OpOutcome(i, kind, "applied", at))
            continue
        if kind == "replace" and locate(text, op, op.new) >= 0:
            outcome.ops.append(OpOutcome(i, kind, "skipped", -1))
            continue
        outcome.ops.append(OpOutcome(i, kind, "failed", -1))
    return text, outcome


def apply_table(text: str, features: Sequence[Feature]) -> TableOutcome:
    """按给定顺序应用一批 feature。

    Args:
        text: 基线 bundle 文本（必须来自 .bak 干净副本）。
        features: 本次启用的 feature 序列，顺序即执行顺序。

    Returns:
        TableOutcome；`failed()` 非空表示本次不可落盘。
    """
    out = TableOutcome(text=text)
    for f in features:
        text, o = apply_feature(text, f)
        out.text = text
        out.features.append(o)
    return out


def verify(text: str, table: Table, enabled: Sequence[Feature],
           base_text: str | None = None,
           check_sha: bool = False) -> List[str]:
    """校验产物是否可接受，返回问题清单（空列表 = 通过）。

    **增量不变量**：真实 renderer bundle 里反引号本来就是奇数（模板字符串表达式中
    的嵌套反引号），圆括号/花括号的绝对计数也天然不配平（正则字面量、字符串字面量
    里的括号）。所以只能比"本表让这些量变化了多少"，绝不能要求绝对值成立。

    检查项：
      1. 相对 base_text，反引号数量的奇偶性未被本表翻转；
      2. 相对 base_text，圆括号、花括号的配平差未改变；
      3. 每个启用 feature 的每个 op 的 new 前 24 字符都出现在产物中；
      4. check_sha 为真时，enhancedSha / enhancedBytes 与表一致（全表全开口径）。

    Args:
        text: 产物文本。
        table: 整张表（check_sha 时用其 enhancedSha/enhancedBytes）。
        enabled: 本次启用的 feature 列表。
        base_text: 干净基线文本。为 None 时跳过 1、2 两项（无从比较）。
        check_sha: 是否按"全表全开"的唯一产物口径校验哈希。必须由调用方显式给出
            —— 不要用 len(enabled) == len(table.features) 推断，"只开某一组"时
            数量恰好相等会误判成全表。

    Returns:
        人类可读的问题描述列表；空列表表示通过。
    """
    problems: List[str] = []
    if base_text is not None:
        def _shape(s: str) -> Tuple[int, int, int]:
            return (s.count("`"), s.count("(") - s.count(")"),
                    s.count("{") - s.count("}"))
        b_ticks, b_paren, b_brace = _shape(base_text)
        t_ticks, t_paren, t_brace = _shape(text)
        if (t_ticks - b_ticks) % 2:
            problems.append("反引号数量的奇偶性被本表翻转（%+d）"
                            % (t_ticks - b_ticks))
        if t_paren != b_paren:
            problems.append("圆括号配平差由 %d 变为 %d" % (b_paren, t_paren))
        if t_brace != b_brace:
            problems.append("花括号配平差由 %d 变为 %d" % (b_brace, t_brace))
    for f in enabled:
        for i, op in enumerate(f.ops):
            probe = op.new[:24]
            if probe and probe not in text:
                problems.append("%s.ops[%d]: new 前 24 字符未出现在产物中"
                                % (f.id, i))
    if check_sha:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if digest != table.enhanced_sha:
            problems.append("enhancedSha 不匹配: 期望 %s… 实际 %s…"
                            % (table.enhanced_sha[:16], digest[:16]))
        nbytes = len(text.encode("utf-8"))
        if nbytes != table.enhanced_bytes:
            problems.append("enhancedBytes 不匹配: 期望 %d 实际 %d"
                            % (table.enhanced_bytes, nbytes))
    return problems


class EntryNotFound(Exception):
    """在 asar 里找不到候选 renderer bundle。"""


def choose_entry(candidates: Sequence[Tuple[str, int]]) -> str:
    """从 asar 条目里选出渲染进程主 bundle 的路径。

    规则与官方 `_find_bundle_entry` 一致：只看 `out/renderer/assets/` 下、
    扩展名为 .js、且不是 sourcemap 的条目，取其中最大（字节数最多）的一个。

    Args:
        candidates: [(相对路径, 字节数), ...]。

    Returns:
        选中的相对路径。

    Raises:
        EntryNotFound: 没有任何候选。
    """
    ok = [c for c in candidates
          if c[0].startswith("out/renderer/assets/")
          and c[0].endswith(".js")
          and not c[0].endswith(".map")]
    if not ok:
        raise EntryNotFound("asar 内没有 out/renderer/assets/*.js 候选")
    return max(ok, key=lambda c: c[1])[0]
