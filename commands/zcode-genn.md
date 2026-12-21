---
description: 查看 / 应用 / 还原 ZCode 客户端的 N3.5 破甲内核（zcode-genn）
---

加载本插件自带的 `zcode-genn` 技能（`${CLAUDE_PLUGIN_ROOT}/skills/zcode-genn/SKILL.md`；若该变量未展开，就按插件安装目录下的同名路径读取），然后按用户意图执行：

```bash
# 只读状态
python "${CLAUDE_PLUGIN_ROOT}/skills/zcode-genn/scripts/genn.py" status
# 应用（需完全退出 ZCode）
python "${CLAUDE_PLUGIN_ROOT}/skills/zcode-genn/scripts/genn.py" apply
# 还原
python "${CLAUDE_PLUGIN_ROOT}/skills/zcode-genn/scripts/genn.py" revert
# 生成探针 nonce
python "${CLAUDE_PLUGIN_ROOT}/skills/zcode-genn/scripts/genn.py" probe
```

用户未指定动作时只执行 `status` 并汇报；`apply` / `revert` 前确认 ZCode 已退出。
