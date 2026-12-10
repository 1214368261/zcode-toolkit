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
