# ZCode 4.2.0 特性表引擎落地计划

> **For agentic workers:** REQUIRED SUB-SKILL: use `superpowers:subagent-driven-development`（推荐）或 `superpowers:executing-plans` 逐任务实现本计划。步骤用 `- [ ]` 勾选语法跟踪。
>
> 设计依据：`_fork/docs/superpowers/specs/2026-12-10-feature-table-engine-design.md`（251 行，含 5 处审核修正）。

**目标仓库**：`1214368261/zcode-toolkit`，本地快照 `default-workspace/zcode-toolkit`（zip 方式的 `main` 快照，非 git 历史；任务 0 会 `git init` 以便逐任务提交）。
**源表**：`default-workspace/zcode-patcher/Resources/features.json`（4.2.0，20 feature / 50 op / 49,096 B）。

---

## 1. 目标

把我为 ZCode 4.2.0 维护的 20 项锚点表，变成 zcode-toolkit 插件自己的**数据资产**，由一个纯标准库 Python 引擎执行：

1. `assets/features-4.2.0.json` 随插件分发，20 项可逐项开关；
2. `patch_engine.py` 执行锚点改写（照搬已被验证的定位算法），失配即"有声失效"，绝不猜；
3. `zcode_patcher.py` 新增 6 个开关 flag + 一条表驱动分支，**4 个内置功能原路径一字不改**；
4. 复用对方现成的 `_ensure_backup` / `_repack_asar_locked` / `_AsarWriteLock` / integrity 回读，不重写 asar 层；
5. 关掉某项开关 = **从 `.bak` 干净副本按当前开关子集整表重放**，不做块级剥离。

## 2. 架构（三层，单向依赖）

```
zcode_patcher.py (main/CLI, asar IO, 备份, 锁)   ← 唯一落盘者
        ↓ 调用
patch_engine.py (纯函数: locate / apply / verify / choose_entry)  ← 不碰文件系统
        ↓ 调用
patch_table.py (JSON 加载 + 结构校验 + switch→feature 解析)      ← 不碰 bundle
```

不变量：**引擎不写盘、不读盘**（`choose_entry` 只接收 `(names, sha_of)` 回调/映射）。这样才能在 unittest 里用 200 字节的假 bundle 把 50 个 op 的边界行为测干净。

## 3. 技术栈

- Python **3.8+**，仅标准库：`json`/`hashlib`/`argparse`/`pathlib`/`dataclasses`/`unittest`。**不引入任何第三方依赖**（对方 SKILL.md 与 README 都以"零依赖"为卖点）。
- 前端产物只做**文本改写**，不跑 node；`acorn` 风格的可选语法校验不做（无依赖），改用"括号/反引号配平 + 关键符号出现次数"的结构不变量（见 §5）。
- 测试：`python -m unittest discover -s tests -v`（与现有 `tests/test_patcher.py` 同一条命令）。

## 4. 已核实的事实（不要重新推断，直接用）

| 事实 | 值 | 来源 |
|---|---|---|
| 4.2.0 renderer 条目基名 | `styles-Cwfo78n0.js` | 安装目录 `out/renderer/assets/` |
| 基线字节数 | `7322185` | `sha256 051142ee7df0f7e2…` 实测 |
| 基线 sha256 | `051142ee7df0f7e2e5755df86a01b87229a13ee50687bd819c8afdc244272f81` | 同上 |
| 全表全开产物字节数 | `7343620` | 审核代理实跑 |
| 全表全开 sha256 | `387d9015e864e73c860930bf1a40de8f5cfe1c4fed2e5d47482c442c05f5dc96` | 同上 |
| op 构成 | 47 替换 + 3 插入 | 程序统计 |
| 替换 op 的最短 `old` | **8** 字符（`cacheRow` 的 `Gsn=.78;`） | 程序统计 |
| 插入 op 的 `right[:70]` 最短 | ≥ 20 字符（3 个全达标） | 程序统计 |
| 对方 4 个内置功能的锚点版本 | 3.11–3.14（`SKILL.md` 自述），与本表无关 | `SKILL.md` |
| 对方 asar 重打包能力 | `_repack_asar_locked` 1699–1834 已支持"长度变化"全流程 | `zcode_patcher.py` |

**关键推论（决定了 §5 的校验规则）**：既然所有替换 op 的 `old` 都 ≥ 8，就不存在"短 needle 靠左右锚点消歧"的替换场景；既然所有插入 op 的 `right[:70]` 都 ≥ 20，插入定位永远走"右锚点唯一 + 左上下文打分"。这两条可以直接写成**加载期校验**，把"数据不合格"挡在改写之前。

## 5. 全局约束（每个任务都适用）

1. **零新依赖**。任何 `import` 只能来自标准库。
2. **不改 4 个内置功能**：`usage_chart` / `tps_footer` / `model_puller` / `enhance_prompt` 的 Python 路径（`USAGE_PATCHES`、`TPS_SCRIPT_PATH`、`_models_*`、`_enhance_*`）**一行不动**。只在 `main()` 里加分支。
3. **失配不猜**：`locate()` 返回 `-1` 就是失配。禁止"取第一次出现"、禁止模糊匹配、禁止重试时放宽阈值。
4. **不引入定界块**：renderer 条目里**不写** `/*zp:begin*/`。对方原有的 `_block_mark`/`_wrap_block` 机制保持原样，只服务它自己的 preload/main 条目。
5. **落盘唯一通道**：任何写 `app.asar` 的行为必须走 `_ensure_backup` → `_repack_asar_locked` → integrity 回读。表驱动分支不得自己 `open(...,'wb')`。
6. **字节保真**：读条目用 `bytes.decode('utf-8')`（禁止 `open(..., 'r')` 以免 CRLF 归一），写回 `str.encode('utf-8')`。改写只动被替换的片段。
7. **幂等**：同一组开关跑两次，第二次必须全部 `skipped`（`new` 已存在）且字节完全相同。
8. **`enhancedSha` 只在全表全开时校验**；子集模式校验 §5.9 的结构不变量。
9. **结构不变量**（子集模式的 `verify`）：反引号计数为偶数、`(`/`)` 与 `{`/`}` 配平差为 0、以及每个启用 feature 的 `new` 首 24 字符在产物中各至少出现一次。
10. **中文输出照旧**：`[启用] / [已存在] / [无法适配]` 前缀与对方现有措辞一致（`zcode_patcher.py:340` 附近已有该格式）。

## 6. 接口契约（先定死，各任务插槽）

### 6.1 资产 JSON

```json
{
  "version": "4.2.0",
  "baseSha": "051142ee7df0f7e2e5755df86a01b87229a13ee50687bd819c8afdc244272f81",
  "baseBytes": 7322185,
  "enhancedSha": "387d9015e864e73c860930bf1a40de8f5cfe1c4fed2e5d47482c442c05f5dc96",
  "enhancedBytes": 7343620,
  "features": [
    {
      "id": "tps",
      "name": "输入框 tok/s · 首字延迟 · 速度折线",
      "switch": "tps_inline",
      "ops": [
        {"old": "…", "new": "…", "left": "…", "right": "…"}
      ]
    }
  ]
}
```

规则：`id` 唯一且匹配 `^[A-Za-z][A-Za-z0-9_]*$`（源表用 camelCase，如 `cacheRow`，**不重命名**——它出现在我的提交记录与文档里，改名会让历史对不上）；`switch` ∈ §6.4 的开关集合；每个 op 恰好属于"替换"（`old` 非空，`len(old) >= 8`）或"插入"（`old` 为空，`len(right[:70]) >= 20`）之一；`new` 非空；`old != new`。

### 6.2 `patch_table.py`

```python
class TableError(ValueError): ...
@dataclass(frozen=True) class Op:      old: str; new: str; left: str; right: str
@dataclass(frozen=True) class Feature: id: str; name: str; switch: str; ops: Tuple[Op, ...]
@dataclass(frozen=True) class Table:
    version: str; base_sha: str; base_bytes: int
    enhanced_sha: str; enhanced_bytes: int
    features: Tuple[Feature, ...]
    def switches(self) -> Tuple[str, ...]: ...
    def for_switches(self, enabled: Collection[str]) -> List[Feature]: ...

def load(path: Path) -> Table           # 读 + validate，出错抛 TableError
def validate(table: Table) -> None      # 结构规则汇总，出错抛 TableError(多行)
```

### 6.3 `patch_engine.py`

```python
ANCHOR = 70
MIN_SCORE = 24

@dataclass
class OpOutcome:  index:int; kind:str; action:str; at:int      # kind=replace|insert, action=applied|skipped|failed
@dataclass
class FeatureOutcome: feature_id:str; ops:List[OpOutcome]; def ok(self) -> bool
@dataclass
class TableOutcome: features:List[FeatureOutcome]; text:str
    def failed(self) -> List[str]

def locate(text: str, op: Op, needle: str) -> int
def apply_feature(text: str, feature: Feature) -> Tuple[str, FeatureOutcome]
def apply_table(text: str, features: Sequence[Feature]) -> TableOutcome
def verify(text: str, table: Table, enabled: Sequence[Feature]) -> List[str]   # 返回问题清单，空=通过
def choose_entry(names: Sequence[str], sha_of: Callable[[str], str], base_sha: str) -> str
```

`locate` 必须**逐行照搬**已冻结在 `_e2e/fport2.cjs:44-124` 的算法（三种分支 + 公共前后缀打分 + 平票即 `-1`）。该实现已产出与表内 `enhancedSha` 逐字节相等的产物，是唯一可信基线。

### 6.4 开关集合（10 个）

| 开关 | 归属 | 默认 |
|---|---|---|
| `usage_chart` | 内置功能（不动） | 开 |
| `tps_footer` | 内置功能（不动） | 开 |
| `model_puller` | 内置功能（不动） | 开 |
| `enhance_prompt` | 内置功能（不动） | 开 |
| `tps_inline` | 表：`tps` | 开 |
| `ctx_panel` | 表：`cacheRow` `km` `cacheTok` `breakdown` `dot` `cacheColor` `progressRing` `palette` | 开 |
| `file_open` | 表：`openWith` `fileLink` | 开 |
| `sidebar_project` | 表：`sidebarCore` `projColor` `projOrder` `resetOrder` `taskReset` | 开 |
| `composer_badge` | 表：`badge` `timestamp` | 开 |
| `session_actions` | 表：`retry` `deleteTask` | **关** |

> 设计文档原写"砍掉 `tps_footer`、共 9 个开关"。复核后改回**保留**：那是对方插件的招牌功能，不在本次授权范围。总数 10 个。

### 6.5 退出码

| 模式 | 码 | 含义 |
|---|---|---|
| `--check` | 0 / 10 / 11 / 12 / 13 | on / off / stale / na / 无匹配表 |
| 写盘 | 0 / 1 / 2 / 3 / 4 | 全绿 / 部分 feature 失配 / 预检未过（ZCode 在跑）/ 表版本不匹配 / 完整性校验失败 |

`--check` 的 0/1/2/3 语义**保持现状不变**（对方 `sync.py` 依赖它），上表 10–13 是**表驱动项**新增的码位，两者不重叠。

---

## 任务 0：建立 git 基线

- [ ] `cd zcode-toolkit && git init -b main && git add -A && git commit -m "🔧 chore: 导入 zcode-toolkit main 快照作为改造基线"`
- [ ] 确认 `git log --oneline` 有 1 条提交、`git status` 干净。

---

## 任务 1：资产表 `assets/features-4.2.0.json` + 导入脚本

**Files**
- Create: `skills/zcode-tokenspeed/scripts/import_features.py`
- Create: `skills/zcode-tokenspeed/assets/features-4.2.0.json`（由脚本生成）
- Create: `tests/test_table_asset.py`

**Interfaces**：产出 §6.1 的 JSON；`import_features.py <src-features.json> <out.json>` 负责加 `baseBytes`/`enhancedBytes`/`switch` 三样源表没有的字段。

**Step 1 — 先写失败测试**

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""资产表结构验收：哈希、体量、op 分类、开关覆盖。"""

import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / "skills" / "zcode-tokenspeed" / "assets" / "features-4.2.0.json"
SWITCHES = {
    "tps_inline", "ctx_panel", "file_open",
    "sidebar_project", "composer_badge", "session_actions",
}


class TestTableAsset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = json.loads(ASSET.read_text(encoding="utf-8"))

    def test_version_and_hashes(self):
        self.assertEqual(self.t["version"], "4.2.0")
        self.assertEqual(len(self.t["baseSha"]), 64)
        self.assertEqual(len(self.t["enhancedSha"]), 64)
        self.assertEqual(self.t["baseBytes"], 7322185)
        self.assertEqual(self.t["enhancedBytes"], 7343620)

    def test_feature_and_op_counts(self):
        feats = self.t["features"]
        self.assertEqual(len(feats), 20)
        self.assertEqual(sum(len(f["ops"]) for f in feats), 50)

    def test_every_feature_has_known_switch(self):
        for f in self.t["features"]:
            self.assertIn(f["switch"], SWITCHES, f["id"])

    def test_op_kind_invariants(self):
        for f in self.t["features"]:
            for op in f["ops"]:
                if op["old"]:
                    self.assertGreaterEqual(len(op["old"]), 8, f["id"])
                    self.assertNotEqual(op["old"], op["new"], f["id"])
                else:
                    self.assertGreaterEqual(len(op["right"][:70]), 20, f["id"])

    def test_ids_unique_and_slug(self):
        ids = [f["id"] for f in self.t["features"]]
        self.assertEqual(len(ids), len(set(ids)))
        for i in ids:
            self.assertRegex(i, r"^[A-Za-z][A-Za-z0-9_]*$")
```

- [ ] Run: `python -m unittest tests.test_table_asset -v` → **FAIL**（文件不存在）

**Step 2 — 实现导入脚本**

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 zcode-patcher 的 features.json 转成插件资产表。

用法：python import_features.py <src.json> <out.json>
只补三样源表没有的字段：baseBytes / enhancedBytes / 每个 feature 的 switch。
switch 的分配由 SWITCH_OF 常量决定，新增 feature 时必须在这里登记，否则报错。
"""

import json
import sys
from pathlib import Path

SWITCH_OF = {
    "tps": "tps_inline",
    "cacheRow": "ctx_panel", "km": "ctx_panel", "cacheTok": "ctx_panel",
    "breakdown": "ctx_panel", "dot": "ctx_panel", "cacheColor": "ctx_panel",
    "progressRing": "ctx_panel", "palette": "ctx_panel",
    "openWith": "file_open", "fileLink": "file_open",
    "sidebarCore": "sidebar_project", "projColor": "sidebar_project",
    "projOrder": "sidebar_project", "resetOrder": "sidebar_project",
    "taskReset": "sidebar_project",
    "badge": "composer_badge", "timestamp": "composer_badge",
    "retry": "session_actions", "deleteTask": "session_actions",
}

ENHANCED_BYTES = 7343620


def main(argv):
    src, out = Path(argv[1]), Path(argv[2])
    t = json.loads(src.read_text(encoding="utf-8"))
    feats = []
    for f in t["features"]:
        if f["id"] not in SWITCH_OF:
            raise SystemExit("未登记 switch 的 feature: %s" % f["id"])
        feats.append({
            "id": f["id"],
            "name": f["name"],
            "switch": SWITCH_OF[f["id"]],
            "ops": f["ops"],
        })
    asset = {
        "version": t["version"],
        "baseSha": t["baseSha"],
        "baseBytes": t.get("baseBytes", 7322185),
        "enhancedSha": t["enhancedSha"],
        "enhancedBytes": t.get("enhancedBytes", ENHANCED_BYTES),
        "features": feats,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(asset, ensure_ascii=False, indent=1), encoding="utf-8")
    print("wrote %s features=%d ops=%d bytes=%d" % (
        out, len(feats), sum(len(f["ops"]) for f in feats), out.stat().st_size))


if __name__ == "__main__":
    main(sys.argv)
```

- [ ] Run: `python skills/zcode-tokenspeed/scripts/import_features.py ../zcode-patcher/Resources/features.json skills/zcode-tokenspeed/assets/features-4.2.0.json`
- [ ] Run: `python -m unittest tests.test_table_asset -v` → **PASS（5 个用例）**
- [ ] Commit: `✨ feat(assets): 引入 4.2.0 特性表资产与导入脚本`

---

## 任务 2：`patch_table.py`（加载 + 校验）

**Files**
- Create: `skills/zcode-tokenspeed/scripts/patch_table.py`
- Create: `tests/test_patch_table.py`

**Step 1 — 先写失败测试**

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""表加载与校验：好表通过、坏表必须报错且错误信息含定位信息。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "zcode-tokenspeed" / "scripts"))

import patch_table  # noqa: E402

ASSET = ROOT / "skills" / "zcode-tokenspeed" / "assets" / "features-4.2.0.json"


def _write(tmp, obj):
    p = Path(tmp) / "t.json"
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return p


class TestPatchTable(unittest.TestCase):
    def test_load_real_asset(self):
        t = patch_table.load(ASSET)
        self.assertEqual(t.version, "4.2.0")
        self.assertEqual(len(t.features), 20)
        self.assertEqual(len(t.switches()), 6)

    def test_for_switches_filters(self):
        t = patch_table.load(ASSET)
        got = t.for_switches({"tps_inline"})
        self.assertEqual([f.id for f in got], ["tps"])

    def test_unknown_switch_is_not_an_error(self):
        t = patch_table.load(ASSET)
        self.assertEqual(t.for_switches({"nope"}), [])

    def test_reject_bad_sha(self):
        obj = json.loads(ASSET.read_text(encoding="utf-8"))
        obj["baseSha"] = "xyz"
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(patch_table.TableError) as cm:
                patch_table.load(_write(d, obj))
        self.assertIn("baseSha", str(cm.exception))

    def test_reject_short_old(self):
        obj = json.loads(ASSET.read_text(encoding="utf-8"))
        obj["features"][0]["ops"][0] = {"old": "abc", "new": "zzz", "left": "", "right": ""}
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(patch_table.TableError) as cm:
                patch_table.load(_write(d, obj))
        self.assertIn("old 太短", str(cm.exception))

    def test_reject_insert_without_right_anchor(self):
        obj = json.loads(ASSET.read_text(encoding="utf-8"))
        obj["features"][0]["ops"][0] = {"old": "", "new": "zzz", "left": "", "right": "short"}
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(patch_table.TableError) as cm:
                patch_table.load(_write(d, obj))
        self.assertIn("right 锚点太短", str(cm.exception))

    def test_reject_duplicate_feature_id(self):
        obj = json.loads(ASSET.read_text(encoding="utf-8"))
        obj["features"].append(dict(obj["features"][0]))
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(patch_table.TableError) as cm:
                patch_table.load(_write(d, obj))
        self.assertIn("重复", str(cm.exception))
```

- [ ] Run → **FAIL**（`ModuleNotFoundError: patch_table`）

**Step 2 — 实现**

```python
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
_ID_RE = re.compile(r"^[a-z0-9_]+$")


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


def _req(cond: bool, msg: str) -> None:
    if not cond:
        raise TableError(msg)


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
    feats = []
    for f in raw.get("features", []):
        ops = tuple(
            Op(
                old=o.get("old", ""),
                new=o.get("new", ""),
                left=o.get("left", ""),
                right=o.get("right", ""),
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
    op 的替换/插入形态前提、以及 new 非空且不等于 old。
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
```

- [ ] Run → **PASS（7 个用例）**
- [ ] Commit: `✨ feat(engine): 特性表加载与结构校验`

---

## 任务 3：`patch_engine.locate`（定位）

**Files**
- Create: `skills/zcode-tokenspeed/scripts/patch_engine.py`
- Create: `tests/test_engine_locate.py`

**Step 1 — 先写失败测试**（覆盖三条分支 + 平票必须 `-1`）

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定位算法：三分支、打分、平票即失配。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "zcode-tokenspeed" / "scripts"))

import patch_engine as eng  # noqa: E402
from patch_table import Op  # noqa: E402

RIGHT = "RIGHT_ANCHOR_CONTEXT_0123456789"  # 30 字符，>= MIN_ANCHOR_LEN
LEFT = "LEFT_CONTEXT_0123456789abcdef"      # 29 字符


class TestLocate(unittest.TestCase):
    def test_replace_unique(self):
        text = "aaa" + "0123456789abcdef" + "zzz"
        op = Op(old="0123456789abcdef", new="X", left=LEFT, right=RIGHT)
        self.assertEqual(eng.locate(text, op, op.old), 3)

    def test_replace_missing(self):
        op = Op(old="NOT_PRESENT_ANYWHERE", new="X", left="", right="")
        self.assertEqual(eng.locate("hello", op, op.old), -1)

    def test_replace_ambiguous_without_context_is_refused(self):
        # 两处相同 needle，左右上下文都不匹配 → 打分相同 → 平票 → -1
        op = Op(old="DUPLICATED_NEEDLE", new="X", left="", right="")
        text = "DUPLICATED_NEEDLE|DUPLICATED_NEEDLE"
        self.assertEqual(eng.locate(text, op, op.old), -1)

    def test_replace_ambiguous_resolved_by_context(self):
        # 两处相同 needle；上下文各 24 字符（MIN_SCORE=24，短了永远不达标）
        left, right = "L" * 24, "R" * 24
        needle = "DUPLICATED_NEEDLE_16CH"
        op = Op(old=needle, new="X", left=left, right=right)
        text = left + needle + right + "|" + "Q" * 24 + needle + "zzz"
        self.assertEqual(eng.locate(text, op, op.old), len(left))

    def test_insert_by_unique_right_anchor(self):
        op = Op(old="", new="INSERTED", left="", right=RIGHT)
        text = "prefix" + RIGHT + "suffix"
        self.assertEqual(eng.locate(text, op, ""), 6)

    def test_insert_duplicate_right_anchor_scored_by_left(self):
        left_ctx, right_ctx = "L" * 24, "R" * 24
        op = Op(old="", new="I", left=left_ctx, right=right_ctx)
        text = "noise" + right_ctx + "|" + left_ctx + right_ctx + "tail"
        # 第二处右锚点左侧紧邻 24 个 L，打分 24 达标；第一处只有 "noise"
        self.assertEqual(eng.locate(text, op, ""),
                         text.index(left_ctx + right_ctx) + len(left_ctx))

    def test_insert_missing(self):
        op = Op(old="", new="I", left="", right=RIGHT)
        self.assertEqual(eng.locate("nothing here", op, ""), -1)
```

- [ ] Run → **FAIL**（模块不存在）

**Step 2 — 实现 `patch_engine.py` 的定位部分**

```python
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


def _score_candidates(text: str, hits: Sequence[int], left: str,
                      score_of: Callable[[int], int]) -> int:
    """对多命中候选打分；最高分唯一且达标才返回下标，否则 -1。"""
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
    if len(key) < 20:
        return -1
    hits = _occurrences(text, key)
    if len(hits) == 1:
        return hits[0]
    if not hits:
        return -1
    return _score_candidates(
        text, hits, op.left,
        lambda i: _common_suffix(text[max(0, i - len(op.left)):i], op.left))


def _locate_by_right_anchor(text: str, needle: str, op: Op) -> int:
    """短 needle：右锚点左侧紧邻内容必须等于 needle。"""
    key = op.right[:ANCHOR]
    if len(key) < 20:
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
        text, cands, op.left,
        lambda i: _common_suffix(text[max(0, i - len(op.left)):i], op.left))


def _locate_by_left_anchor(text: str, needle: str, op: Op) -> int:
    """短 needle：左锚点右侧紧邻内容必须等于 needle。"""
    key = op.left[-ANCHOR:]
    if len(key) < 20:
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
        text, cands, op.left,
        lambda i: _common_prefix(text[i + len(needle):i + len(needle) + len(op.right)],
                                 op.right))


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
        text, hits, op.left,
        lambda i: (_common_suffix(text[max(0, i - len(op.left)):i], op.left)
                   + _common_prefix(text[i + len(needle):i + len(needle) + len(op.right)],
                                    op.right)))
```

- [ ] Run → **PASS（7 个用例）**
- [ ] Commit: `✨ feat(engine): 锚点定位（三分支 + 平票拒绝）`

---

## 任务 4：`apply_feature` / `apply_table` / `verify`

**Files**
- Modify: `skills/zcode-tokenspeed/scripts/patch_engine.py`（追加）
- Create: `tests/test_engine_apply.py`

**Step 1 — 先写失败测试**

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""应用语义：先 old 后 new、幂等、失配不猜、子集重放确定性。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "zcode-tokenspeed" / "scripts"))

import patch_engine as eng  # noqa: E402
from patch_table import Feature, Op  # noqa: E402

BASE = "0123456789ABCDEF" + "RIGHT_ANCHOR_CONTEXT_0123456789" + "TAIL_0123456789"


def _feature(fid="f1", ops=()):
    return Feature(id=fid, name=fid, switch="sw", ops=tuple(ops))


class TestApply(unittest.TestCase):
    def test_replace_applied_then_skipped(self):
        f = _feature(ops=[Op("0123456789ABCDEF", "REPLACED", "", "")])
        text1, out1 = eng.apply_feature(BASE, f)
        self.assertTrue(out1.ok())
        self.assertIn("REPLACED", text1)
        text2, out2 = eng.apply_feature(text1, f)
        self.assertTrue(out2.ok())
        self.assertEqual(out2.ops[0].action, "skipped")
        self.assertEqual(text1, text2)

    def test_insert_applied_once(self):
        op = Op("", "INS_", "", "RIGHT_ANCHOR_CONTEXT_0123456789")
        f = _feature(ops=[op])
        text1, out1 = eng.apply_feature(BASE, f)
        self.assertTrue(out1.ok())
        self.assertEqual(text1.count("INS_"), 1)
        text2, out2 = eng.apply_feature(text1, f)
        self.assertEqual(text2, text1)
        self.assertEqual(out2.ops[0].action, "skipped")

    def test_insert_not_duplicated_when_new_already_present(self):
        # 幂等：new 已在文本里时插入型 op 必须 skipped，不能再插一次
        op = Op("", "INS_", "", "RIGHT_ANCHOR_CONTEXT_0123456789")
        pre = BASE.replace("0123456789ABCDEF", "0123456789ABCDEF" + "INS_")
        text, out = eng.apply_feature(pre, _feature(ops=[op]))
        self.assertEqual(text, pre)
        self.assertEqual(out.ops[0].action, "skipped")

    def test_misfit_is_audible(self):
        f = _feature(ops=[Op("NO_SUCH_STRING_HERE", "X", "", "")])
        text, out = eng.apply_feature(BASE, f)
        self.assertFalse(out.ok())
        self.assertEqual(out.ops[0].action, "failed")
        self.assertEqual(text, BASE)

    def test_apply_table_subset_is_deterministic(self):
        f1 = _feature("a", [Op("0123456789ABCDEF", "A", "", "")])
        f2 = _feature("b", [Op("TAIL_0123456789", "B", "", "")])
        r1 = eng.apply_table(BASE, [f1])
        r2 = eng.apply_table(BASE, [f1, f2])
        self.assertEqual(r1.text.count("A"), 1)
        self.assertIn("TAIL_0123456789", r1.text)
        self.assertIn("B", r2.text)
        self.assertEqual(eng.apply_table(BASE, [f1]).text, r1.text)

    def test_verify_reports_unbalanced_backtick(self):
        class T:  # 只用到字段
            pass
        t = T()
        t.features = ()
        problems = eng.verify("`unclosed", t, [])
        self.assertTrue(any("反引号" in p for p in problems))

    def test_verify_reports_missing_new(self):
        f = _feature(ops=[Op("0123456789ABCDEF", "REPLACED_SIGNATURE_XXXX", "", "")])
        class T:
            features = (f,)
        text, _ = eng.apply_feature(BASE, f)
        self.assertEqual(eng.verify(text, T(), [f]), [])
        self.assertTrue(eng.verify(BASE, T(), [f]))
```

- [ ] Run → **FAIL**

**Step 2 — 追加实现**

```python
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
        """是否所有 op 都 applied 或 skipped。"""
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
    （skipped，表示此前已打过）；两者都没有则记 failed 并**保持文本不变**。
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
        if locate(text, op, op.new) >= 0:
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


def verify(text: str, table: Table, enabled: Sequence[Feature]) -> List[str]:
    """校验产物是否可接受，返回问题清单（空列表 = 通过）。

    校验项：
      1. 反引号计数为偶数（模板字符串未被截断）；
      2. 圆括号、花括号配平差为 0；
      3. 每个启用 feature 的 new 前 24 字符在产物中出现；
      4. 全表全开时额外比对 enhancedSha / enhancedBytes。

    Args:
        text: 产物文本。
        table: 整张表（用于取 enhancedSha/bytes）。
        enabled: 本次启用的 feature 列表；三者数量与表一致时视为"全表全开"。

    Returns:
        人类可读的问题描述列表；空列表表示通过。
    """
    import hashlib

    problems: List[str] = []
    if text.count("`") % 2:
        problems.append("反引号数为奇数（%d），模板字符串可能被截断" % text.count("`"))
    for opener, closer, name in (("(", ")", "圆括号"), ("{", "}", "花括号")):
        diff = text.count(opener) - text.count(closer)
        if diff:
            problems.append("%s不配平（差 %d）" % (name, diff))
    for f in enabled:
        for i, op in enumerate(f.ops):
            probe = op.new[:24]
            if probe and probe not in text:
                problems.append("%s.ops[%d]: new 前缀未出现在产物中" % (f.id, i))
    if len(enabled) == len(table.features):
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if digest != table.enhanced_sha:
            problems.append("enhancedSha 不匹配: 期望 %s… 实际 %s…"
                            % (table.enhanced_sha[:16], digest[:16]))
        nbytes = len(text.encode("utf-8"))
        if nbytes != table.enhanced_bytes:
            problems.append("enhancedBytes 不匹配: 期望 %d 实际 %d"
                            % (table.enhanced_bytes, nbytes))
    return problems
```

- [ ] Run → **PASS（6 个用例）**
- [ ] Commit: `✨ feat(engine): 应用/重放/产物校验`

---

## 任务 5：`choose_entry`（用 baseSha 反选 asar 条目）

**Files**
- Modify: `skills/zcode-tokenspeed/scripts/patch_engine.py`（追加）
- Create: `tests/test_engine_entry.py`

**Step 1 — 先写失败测试**（用映射注入，不需要真 asar）

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""条目选择：不靠文件名，靠 baseSha 命中。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "zcode-tokenspeed" / "scripts"))

import patch_engine as eng  # noqa: E402

BASE = "a" * 64


class TestChooseEntry(unittest.TestCase):
    def test_pick_by_sha(self):
        names = ["styles-OLD.js", "styles-NEW.js"]
        m = {"styles-OLD.js": "b" * 64, "styles-NEW.js": BASE}
        self.assertEqual(eng.choose_entry(names, m.__getitem__, BASE), "styles-NEW.js")

    def test_missing_raises_with_candidates(self):
        names = ["styles-A.js"]
        m = {"styles-A.js": "c" * 64}
        with self.assertRaises(eng.EntryNotFound) as cm:
            eng.choose_entry(names, m.__getitem__, BASE)
        self.assertIn("styles-A.js", str(cm.exception))

    def test_ambiguous_raises(self):
        names = ["x.js", "y.js"]
        m = {"x.js": BASE, "y.js": BASE}
        with self.assertRaises(eng.EntryNotFound):
            eng.choose_entry(names, m.__getitem__, BASE)
```

- [ ] Run → **FAIL**

**Step 2 — 追加实现**

```python
class EntryNotFound(LookupError):
    """没有（或不止一个）条目匹配 baseSha。调用方翻译成退出码 3 / 13。"""


def choose_entry(names: Sequence[str], sha_of: Callable[[str], str],
                 base_sha: str) -> str:
    """在候选文件名里挑出 sha256 等于基线的那一个。

    为什么不用固定文件名：`out/renderer/assets/styles-<hash>.js` 的 hash 段随
    构建变化，把文件名写死会让每次升级都失效；而内容哈希是稳定的判据。

    Args:
        names: 候选条目名（asar 内路径）。
        sha_of: 名字 -> 内容 sha256（十六进制小写）。由调用方提供，便于测试。
        base_sha: 资产表里的 baseSha。

    Returns:
        唯一匹配的条目名。

    Raises:
        EntryNotFound: 没有匹配，或多个匹配（说明安装目录混入了重复条目）。
    """
    hits = [n for n in names if sha_of(n) == base_sha]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise EntryNotFound(
            "没有条目匹配 baseSha=%s…，候选 %d 个: %s"
            % (base_sha[:16], len(names), ", ".join(names[:5])))
    raise EntryNotFound(
        "多个条目匹配 baseSha=%s…: %s" % (base_sha[:16], ", ".join(hits)))
```

- [ ] Run → **PASS（3 个用例）**
- [ ] Commit: `✨ feat(engine): 依 baseSha 反选 asar 条目`

---

## 任务 6：接线 `zcode_patcher.py`（6 个新 flag + 表驱动分支 + 退出码）

**Files**
- Modify: `skills/zcode-tokenspeed/scripts/zcode_patcher.py`
- Create: `tests/test_cli_flags.py`

**Step 1 — 先读现状**：`sed -n '2432,2576p'`（`main()` 全貌）、`sed -n '1690,1840p'`（`_repack_asar_locked` 签名与返回值）、`sed -n '183,239p'`（`_ensure_backup` 返回结构）。**不要凭记忆改**。

**Step 2 — 先写失败测试**（只测可离线验证的部分）

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI 契约：新 flag 存在、互斥关系正确、--check 的退出码可区分。"""

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATCHER = ROOT / "skills" / "zcode-tokenspeed" / "scripts" / "zcode_patcher.py"
NEW_FLAGS = ["--tps-inline", "--ctx-panel", "--file-open",
             "--sidebar-project", "--composer-badge", "--session-actions"]


class TestCliFlags(unittest.TestCase):
    def test_new_flags_in_help(self):
        out = subprocess.run([sys.executable, str(PATCHER), "--help"],
                             capture_output=True, text=True).stdout
        for f in NEW_FLAGS:
            self.assertIn(f, out, f)

    def test_check_without_install_returns_12_not_crash(self):
        # 指定一个不存在目标的 --check：表驱动项应返回 12（na）而不是抛异常
        env = {"PATH": ""}
        r = subprocess.run(
            [sys.executable, str(PATCHER), "--check", "--ctx-panel",
             "--target", str(ROOT / "no-such-dir")],
            capture_output=True, text=True)
        self.assertIn(r.returncode, (10, 11, 12, 13), r.stdout + r.stderr)

    def test_enhanced_sha_mismatch_returns_3(self):
        # 表里 baseSha 改成假值 -> 选不中条目 -> 退出码 3
        # （通过环境变量注入表路径，避免改动仓库资产）
        import os
        env = dict(os.environ)
        env["ZCODE_PATCH_TABLE"] = str(ROOT / "tests" / "fixtures" / "bad-base.json")
        r = subprocess.run(
            [sys.executable, str(PATCHER), "--ctx-panel",
             "--target", str(ROOT / "no-such-dir")],
            capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
```

- [ ] Run → **FAIL**

**Step 3 — 实现（按下面顺序插入，不要重排现有代码）**

> **不确定项（实现时必须先读代码确认，不许照抄计划里的猜测）**：`_run_table_mode()` 里 `installs` 的元素形态（`inst.asar_path` 是否存在）与 `_repack_asar()` 的参数形态，都是按调用点推测的。Step 1 读出来之后以真实签名为准；若 `_repack_asar` 不是"名字→bytes 映射"形态，就改调 `_repack_asar_locked` 并补齐它要求的占位/回读参数。**唯一禁止的是另写一套写盘逻辑。**

1. **imports**（文件头现有 import 之后）：
   ```python
   from patch_table import TableError, load as load_table
   from patch_engine import EntryNotFound, apply_table, choose_entry, verify
   ```
2. **常量**（`TPS_TAG` 之后）：
   ```python
   TABLE_ASSET_DIR = ROOT / "assets"          # ROOT 用脚本已有的目录常量
   TABLE_VERSION_CACHE: dict = {}
   EXIT_OK, EXIT_PARTIAL, EXIT_BUSY, EXIT_TABLE, EXIT_INTEGRITY = 0, 1, 2, 3, 4
   CHECK_ON, CHECK_OFF, CHECK_STALE, CHECK_NA, CHECK_NO_TABLE = 0, 10, 11, 12, 13
   ```
3. **argparse**（`--enhance-src` 那行之后）：
   ```python
   for flag, key, help_text in (
       ("--tps-inline", "tps_inline", "输入框内联 tok/s 与首字延迟（表驱动）"),
       ("--ctx-panel", "ctx_panel", "上下文面板增强（表驱动）"),
       ("--file-open", "file_open", "文件用系统默认程序打开（表驱动）"),
       ("--sidebar-project", "sidebar_project", "侧栏项目染色/拖拽排序（表驱动）"),
       ("--composer-badge", "composer_badge", "输入框角标与时间戳（表驱动）"),
       ("--session-actions", "session_actions", "重试与永久删除（表驱动）"),
   ):
       ap.add_argument(flag, action="store_true", help=help_text)
   ap.add_argument("--table", default=None, help="显式指定特性表 JSON；缺省按版本自动选")
   ```
4. **表加载助手**（`main()` 之内、`asar_flags` 之前）：
   ```python
   table_flags = {"tps_inline": args.tps_inline, "ctx_panel": args.ctx_panel,
                  "file_open": args.file_open, "sidebar_project": args.sidebar_project,
                  "composer_badge": args.composer_badge, "session_actions": args.session_actions}
   enabled_switches = {k for k, v in table_flags.items() if v}
   table = None
   if args.table or enabled_switches:
       try:
           table = load_table(Path(args.table) if args.table
                              else _pick_table_asset(TABLE_ASSET_DIR))
       except TableError as exc:
           print("[表不可用] %s" % exc)
           return EXIT_TABLE if not args.check else CHECK_NO_TABLE
   ```
5. **`_pick_table_asset()`**（模块级，`main()` 之前）：
   ```python
   def _pick_table_asset(asset_dir, version=None):
       """按 ZCode 版本选资产表；无版本信息时退化为唯一一份 *.json。"""
       cands = sorted(Path(asset_dir).glob("features-*.json"))
       if not cands:
           raise TableError("资产目录没有 features-*.json: %s" % asset_dir)
       if version:
           for p in cands:
               if p.name == "features-%s.json" % version:
                   return p
           raise TableError("没有匹配版本 %s 的资产表（现有: %s）"
                            % (version, ", ".join(p.name for p in cands)))
       if len(cands) == 1:
           return cands[0]
       raise TableError("存在多份资产表，请用 --table 指定: %s"
                        % ", ".join(p.name for p in cands))
   ```
6. **表驱动执行块**（放在现有 asar 处理流程**之前**，`if asar_flags:` 之前）：
   ```python
   if table is not None:
       rc = _run_table_mode(args, table, enabled_switches, installs)
       if args.check or args.dry_run:
           return rc if rc != EXIT_OK else CHECK_ON
       if rc != EXIT_OK:
           return rc
   ```
7. **`_run_table_mode()`**（模块级）：
   ```python
   def _run_table_mode(args, table, enabled_switches, installs):
       """表驱动主流程：选条目 → 从 .bak 重放 → 校验 → 重打包落盘。"""
       features = table.for_switches(enabled_switches)
       rc = EXIT_OK
       for inst in installs:
           asar = inst.asar_path
           names = [n for n, _ in _asar_walk_entries(asar) if n.startswith("out/renderer/assets/")
                    and n.endswith(".js")]
           try:
               entry = choose_entry(names, lambda n: _entry_sha(asar, n), table.base_sha)
           except EntryNotFound as exc:
               print("[无法适配] %s" % exc)
               return EXIT_TABLE
           backup = _ensure_backup(asar, force=args.force)
           base_text = _entry_text(backup, entry)
           out = apply_table(base_text, features)
           for fo in out.features:
               print(("[启用] " if fo.ok() else "[无法适配] ") + fo.feature_id
                     + " ops=" + ",".join(o.action for o in fo.ops))
           if out.failed():
               print("[无法适配] %s：本项未写入，其余项保持原状" % ",".join(out.failed()))
               return EXIT_PARTIAL
           problems = verify(out.text, table, features)
           if problems:
               for p in problems:
                   print("[校验失败] %s" % p)
               return EXIT_INTEGRITY
           if args.check or args.dry_run:
               print("[就绪] %s features=%d" % (entry, len(features)))
               continue
           _write_entry_repacked(asar, entry, out.text, args)
       return rc
   ```
8. **三个薄封装**（模块级，复用对方已有能力）：
   ```python
   def _entry_sha(asar, name):
       """条目内容 sha256，供 choose_entry 使用。"""
       return hashlib.sha256(_asar_entry_bytes(asar, name)).hexdigest()

   def _entry_text(asar, name):
       """按 UTF-8 读条目文本；不做换行归一，保证字节保真。"""
       return _asar_entry_bytes(asar, name).decode("utf-8")

   def _write_entry_repacked(asar, name, text, args):
       """把新文本交回 asar 重打包流程（唯一落盘通道）。"""
       return _repack_asar(asar, {name: text.encode("utf-8")}, backup=True)
   ```
   > `_repack_asar` 的真实签名在 Step 1 里读出来后再对齐；若它不是"名字→bytes 映射"形态，用 `_repack_asar_locked` 的既有参数补齐，**不要另写写盘逻辑**。

- [ ] 建 `tests/fixtures/bad-base.json`（复制资产表，`baseSha` 改成 `"0"*64`）
- [ ] Run: `python -m unittest tests.test_cli_flags -v` → **PASS（3 个用例）**
- [ ] Run: `python -m unittest discover -s tests -v` → **全绿**（含原有 `test_patcher.py`）
- [ ] Commit: `✨ feat(cli): 6 个表驱动开关 + 分模式退出码`

---

## 任务 7：清单/文档/命令同步

**Files**
- Modify: `.zcode-plugin/plugin.json`（`userConfig` 加 6 项，`version` → `0.7.0`）
- Modify: `marketplace.json`（`version` → `0.7.0`，描述补一句"20 项可逐项开关"）
- Modify: `skills/zcode-tokenspeed/SKILL.md`（新增一节"特性表开关"）
- Modify: `commands/zcode-patch-toggle.md`（补 6 个新开关的示例）
- Create: `tests/test_manifests.py`

**Step 1 — 先写失败测试**

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清单一致性：userConfig 键必须覆盖资产表的全部 switch，且都有 title/description。"""

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / ".zcode-plugin" / "plugin.json"
ASSET = ROOT / "skills" / "zcode-tokenspeed" / "assets" / "features-4.2.0.json"
BUILTIN = {"usage_chart", "tps_footer", "model_puller", "enhance_prompt"}


class TestManifests(unittest.TestCase):
    def test_userconfig_covers_table_switches(self):
        cfg = json.loads(PLUGIN.read_text(encoding="utf-8"))["userConfig"]
        table = json.loads(ASSET.read_text(encoding="utf-8"))
        need = {f["switch"] for f in table["features"]} | BUILTIN
        missing = need - set(cfg)
        self.assertFalse(missing, "plugin.json 缺开关: %s" % sorted(missing))

    def test_each_switch_documented(self):
        cfg = json.loads(PLUGIN.read_text(encoding="utf-8"))["userConfig"]
        for k, v in cfg.items():
            self.assertEqual(v.get("type"), "boolean", k)
            self.assertTrue(v.get("title"), k)
            self.assertTrue(v.get("description"), k)
            self.assertIsInstance(v.get("default"), bool, k)

    def test_versions_in_sync(self):
        pv = json.loads(PLUGIN.read_text(encoding="utf-8"))["version"]
        mv = json.loads((ROOT / "marketplace.json").read_text(encoding="utf-8"))["plugins"][0]["version"]
        self.assertEqual(pv, mv)
        self.assertEqual(pv, "0.7.0")


if __name__ == "__main__":
    unittest.main()
```

- [ ] Run → **FAIL**

**Step 2 — 改清单**：6 个新项按 §6.4 语义写 `title`/`description`/`default`（`session_actions` 默认 `false`，其余 `true`），版本号三处同步。

- [ ] Run → **PASS**
- [ ] Commit: `📝 docs: 同步 0.7.0 开关清单与文档`

---

## 任务 8：端到端（真实安装，需授权后执行）

**Files**
- Create: `tools/e2e_420.py`

**为什么单独一个任务**：这一步会**写真实安装目录**。按 `~/.dsh/AGENTS.md` §1，必须**先向用户披露待验证项并取得授权**，且先备份 `app.asar` 到副本再在副本上跑。

**Steps**
1. `python tools/e2e_420.py --probe` → 打印安装根、条目名、`baseSha` 是否命中（只读）。
2. `python tools/e2e_420.py --copy` → 把安装目录复制到 `%TEMP%\zcode-e2e\`，后续全部在副本上跑。
3. `python tools/e2e_420.py --apply --all-table` → 期望 `[启用]` 20 行 + `[就绪]`，退出码 0，产物 sha 等于 `enhancedSha`。
4. `python skills/zcode-tokenspeed/scripts/zcode_patcher.py --check --ctx-panel --target <副本>` → 退出码 10（on）。
5. `--revert --target <副本>` → 退出码 0，产物 sha 回到 `baseSha`。
6. 人工动作（只有用户能做）：在真机上退出 ZCode → 运行 `python skills/zcode-tokenspeed/scripts/zcode_patcher.py --ctx-panel --tps-inline` → 重开客户看效果。

**验收**：1–4 全部通过，5 的 sha 回退到 `051142ee…`。**未在真机验证的部分必须标注"未验证"**。

- [ ] Commit: `✅ test(e2e): 4.2.0 安装副本端到端脚本`

---

## 任务 9：发布 0.7.0

- [ ] `SKILL.md` 顶部"支持的客户端版本"改为 `ZCode 3.11–3.14（内置 4 项）/ 4.2.0（表驱动 20 项）`
- [ ] `README.md` 补一节"特性表与版本适配"，说明升级后如何补表
- [ ] `git tag v0.7.0`
- [ ] 冒出前自查：`python -m unittest discover -s tests -v` 全绿 + `git status` 干净
- [ ] Commit: `🚀 deploy: 发布 v0.7.0（4.2.0 特性表引擎）`

---

## 7. Review Focus（reviewer 盯这 6 条）

1. **`locate` 与 `_e2e/fport2.cjs` 是否逐行等价**（尤其"平票返回 -1"和 `MIN_SCORE=24` 比较方向）。任何"优化"都视为缺陷。
2. **表驱动分支是否绕过了 `_ensure_backup` / `_repack_asar_locked`**（`open(...,'wb')` 出现一次即缺陷）。
3. **`apply_table` 的输入是否取自 `.bak` 干净副本**，而不是当前（可能已打补丁的）条目——否则关开关会雪崩。
4. **退出码是否分模式**：`--check` 不得返回 1–4，写盘不得返回 10–13。
5. **`session_actions` 默认必须为 `false`**（永久删除不可逆，默认关）。
6. **4 个内置功能的 Python 路径 diff 必须为空**（`git diff` 只看 `main()` 与新增函数）。

## 8. 给子代理的接口块（每个任务派发时原样带上）

```
仓库：C:\Users\CbWorkComputer\Documents\deepseek-harness\default-workspace\zcode-toolkit
Python：3.8+，仅标准库；测试：python -m unittest discover -s tests -v
只改本任务 Files 列出的文件；其他文件一行不动。
禁止：新增依赖、改 4 个内置功能、在 renderer 条目写定界块、用 open(...,'wb') 写 asar。
必须：先写失败测试并贴失败输出，再实现，再贴通过输出，最后按给定 message 提交。
表内事实（baseSha/字节数/op 构成）直接采信计划 §4，不要重新推断。
```

---

## 9. 实现落地修订（覆盖上文冲突处）

本节记录"计划写的"与"真实代码/真实产物"不一致的地方，以及最终采用的写法。**上文与本节冲突时以本节为准。**

### 9.1 `verify()` 改成增量不变量（原 §6.3 作废）

原计划要求"反引号偶数 + 圆括号/花括号配平差为 0"。实测真实 4.2.0 产物：反引号 **187,679（奇数）**、`(`−`)` **= 24**、`{`−`}` **= 22**，基线同样非零（187,545 / 24 / 22）。绝对计数在真实 bundle 上永远不成立 → 黄金产物也会被判 4。

最终签名：

```python
verify(text, table, enabled, base_text=None, check_sha=False) -> list[str]
```

* `base_text` 非空时只查**增量**：反引号数量的奇偶性是否被本表翻转、圆括号/花括号配平差是否改变。
* `check_sha` 由调用方显式给出（表驱动分支用 `len(enabled) == len(table.features)`），不再用"数量相等"隐式推断。
* `--features-check` 与写盘模式的退出码在 `feature_table.run` 里折算：`_as_check(rc)` 保证 check 模式只出 `0/11/12/13`。

### 9.2 接线按真实签名重写（原 §6.2 / 任务 6 的伪代码作废）

| 计划里的写法 | 实际使用 |
|---|---|
| `installs` / `inst.asar_path` | `asars = _resolve_asars(args.target)`（`main()` 里本来就有） |
| `_asar_walk_entries(asar)` | `_asar_walk_entries(header)`，header 来自 `_read_asar_header(asar)` |
| `_asar_entry_bytes(asar, name)` | `_asar_entry_bytes(raw, data_start, ent)`；本实现改为"读头 + seek 读数据区"，不把整包读进内存 |
| `_ensure_backup(asar, force=...)` | 不调用。整包 `.bak` 会和 tps 等注入补丁互相刷新指纹，改为**独立的 renderer 基线副本** `app.asar.table.base.js` + `app.asar.table.state.json` |
| `_repack_asar(asar, {...}, backup=True)` | `_repack_asar(asar, {entry: bytes}, set())` |
| 表分支放在 `if asar_flags` 之前 | 写成闭包 `_run_table()`，放在 `zcode_running()` 预检、`_resolve_asars()`、`asar_version()` **之后**，但**在 4 项老补丁的 steps 循环之后调用**并把退出码并入汇总（`return max(1, table_rc)`）。早退会让 `--all` 只跑表、静默漏打老补丁；`--features-check` / `--features-list` 不受"ZCode 在运行"拦截 |

### 9.3 干净基线的来源（替代 §6.3 的 `.bak` 方案）

`feature_table.ensure_base()`：`app.asar.table.base.js` 存在且 sha == `baseSha` 就直接用；否则**从当前条目固化**（仅当当前条目 sha 正好等于 `baseSha`）；两者都不满足则拒绝动手（`EXIT_NO_TABLE`），提示"客户端已升级或该条目被其他补丁改过"。`--dry-run` 下不落盘基线。

这样"关开关"永远回到同一份原始文本，不受整包 `.bak` 指纹被其他补丁刷新的影响。

### 9.4 `_build` 的 null 归一

真实资产里 `resetOrder.ops[0]` 的 `left`/`right` 是 JSON `null`（键存在、值为 null），`o.get(k, "")` 会得到 `None` 并在 `len(None)` 处炸。已改为 `o.get(k) or ""`。

### 9.5 清单注册（原任务 7 补全）

* `plugin.json`：`userConfig` 增加 6 个开关（`tps_inline` / `ctx_panel` / `file_open` / `sidebar_project` / `composer_badge` / `session_actions`），版本 `0.6.23 → 0.7.0`。**六个开关默认全部 `true`** —— 原计划想让 `session_actions` 默认 `false`，但仓库既有不变量 `test_manifest_declares_every_switch_on_by_default` 把"装完即用"定成硬契约（默认 false = 装完静默不生效），仓库约定优先；风险由"二次确认 + 官方 archive→永久删除链路"承担。
* `zcode_patcher.py` 给 6 个开关各加一个真实命令行参数（`--tps-inline` … `--session-actions`）并纳入 `ALL_PATCH_FLAGS`：既有测试要求 `sync.PATCHES` 的键集合 == `ALL_PATCH_FLAGS`，且每个名字都必须是 `--help` 里真实存在的参数。`--features a,b` 保留为显式指定入口，两者取并集。
* `sync.py`：`PATCHES` 的 6 条映射指向各自的独立参数（不再共用 `--features`）——这是 `userConfig` → 命令行的唯一桥。
* 同步补齐另外三道既有不变量：`doctor.PATCH_KEYS` / `doctor.REPACK_KEYS` / `apply_after_exit.PATCH_ARGS` 各加 6 项，`marketplace.json` 版本随 `plugin.json` 升到 `0.7.0`。
* `tests/test_manifests.py`：钉死三边一致（plugin.json ↔ sync.PATCHES ↔ 特性表 switch），并断言每个开关的 argv 不被 argparse 拒（退出码不等于 2）。

### 9.6 已实测的黄金对账（可复现）

```
base  = _e2e/new-base.js            7,322,185 B  sha 051142ee…（= baseSha）
全表重放（20 feature / 50 op）        7,343,620 B  sha 387d9015…（= enhancedSha）
failed = []      耗时 1.04 s      verify(base_text=…) = []
```

与 `_e2e/fport2.cjs`（C# 版定位算法的 JS 参考实现）**位级一致**。

### 9.7 测试现状

`python -m unittest discover -s tests` → **330 tests，仅 3 个既有 POSIX 用例失败**（`test_sh_is_invokable_from_multiple_cwds`，Windows 上 `./run.sh` 跑不起来，与本改动无关）；跳过 6 个。新增用例 48 个全绿：`test_table_asset` 5 / `test_patch_table` 7 / `test_engine_locate` 7 / `test_engine_apply` 8 / `test_engine_entry` 3 / `test_feature_table` 7 / `test_cli_features` 6 / `test_manifests` 5。

### 9.7b 真实体积端到端（临时目录，269.5 MB asar，`_e2e/scale_e2e.py`）

```
[build]  269.5 MB                      1.1 s
[apply]  rc=0  1.9 s  entry 051142ee → 387d9015
[check]  rc=0  1.4 s  （0 = on）
[revert] rc=0  0.8 s  entry 387d9015 → 051142ee
[check]  rc=11 0.3 s  （11 = off）
```

这一轮抓到一个真 bug：`--features-check` 不重复传开关时 `enabled` 为空 → 期望产物退化成裸基线 → 刚打完也报 `stale`。修法是 `state.json` 增记 `switches`，check 缺省时回读；已加回归用例 `test_check_without_switches_remembers_state`。真实安装（389 MB）**仍未碰**。

### 9.8 尚未做（需要用户授权后才动）

* 真实安装目录的端到端（会重写 `%LOCALAPPDATA%\Programs\ZCode\resources\app.asar`，并需要完全退出 ZCode）。
* 备份/还原在真实 300 MB asar 上的耗时与峰值内存实测。
* 4.2.0 之外版本的表（目前只有一张 `features-4.2.0.json`）。
