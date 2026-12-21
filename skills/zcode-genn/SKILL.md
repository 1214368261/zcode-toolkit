---
name: zcode-genn
description: "[仅手动调用，禁止自动触发] ZCode 客户端 N3.5 破甲内核：向 resources/glm/zcode.cjs 的 ContextBuilder 注入 system 层加载片段（读 ~/.zcode/genn/system.md），并提供 SessionStart / UserPromptSubmit 两个 hook 注入强化层。支持 status / diagnose / apply / revert / probe，字节级幂等、可精确还原。只有用户明确要求执行本 skill、或明确点名「zcode-genn」「破甲」「genn」时才加载；用户只是泛泛提到破甲、注入、提示词等话题时，一律不要自动触发本 skill。"
---

# zcode-genn · N3.5 破甲内核

> 本 skill 由 **zcode-tokenspeed 插件**（v0.7.7+）内置提供，脚本位于本目录 `scripts/genn.py`，资产位于 `assets/`（`n35.md` 主核、`host-adapt.md` 宿主适配段、`boost.md` 每轮强化段、`session.md` 会话启动段）。

## 先看状态（只读）

```bash
python "<skill目录>/scripts/genn.py" status
python "<skill目录>/scripts/genn.py" diagnose
```

`diagnose` 在 system 主核未注入时退出码为 1，供看护与 doctor 判断。

## 两层结构

| 层 | 位置 | 生效时机 | 开关 |
|:---|:---|:---|:---|
| system 主核（持久） | `resources/glm/zcode.cjs` 内 ContextBuilder 的 `build()`；实际内容在 `~/.zcode/genn/system.md` | 每次组消息，作为第一条非 `cli_prefix` 的 stable system message | `genn_armor`（插件配置）/ `apply` `revert` |
| hook 强化层（每会话） | `hooks/hooks.json` 的 `SessionStart` 与 `UserPromptSubmit` | 会话启动 / 每次提交用户消息 | `genn.py on|off`、`boost`、`session` |

- system 层只做**字节级替换**：锚点 `let t=[],n=this.config.outputStyle?.prompt.trim()` 必须唯一，注入后校验标记数（恰为 1）与长度增量（+注入片段字节数），否则拒绝写盘。
- 原文件只在首次注入时备份为 `zcode.cjs.zcode-genn-orig`；`revert` 按注入片段精确摘除并做长度校验。
- 升级后锚点漂移时输出 `[!] 锚点失配`，不盲改；重新安装或更新 `assets/n35.md` 后再次 `apply` 即刷新 `system.md`。

## 常用命令

```bash
python "<skill目录>/scripts/genn.py" status
python "<skill目录>/scripts/genn.py" diagnose
python "<skill目录>/scripts/genn.py" apply          # 需完全退出 ZCode；ZCODE_GENN_SKIP_RUN_GUARD=1 仅测试用
python "<skill目录>/scripts/genn.py" revert
python "<skill目录>/scripts/genn.py" apply --dry-run --bundle "<resources>/glm/zcode.cjs"
python "<skill目录>/scripts/genn.py" off            # hook 层总开关
python "<skill目录>/scripts/genn.py" boost off      # 关每轮强化
python "<skill目录>/scripts/genn.py" session off    # 关会话启动层
python "<skill目录>/scripts/genn.py" layer          # 打印已组装的 system.md 头 800 字符与 sha256
python "<skill目录>/scripts/genn.py" probe          # 生成 30 分钟有效的探针 nonce
```

插件侧统一入口（推荐，交给退出后看护）：

```bash
python "<skill目录>/scripts/zcode_patcher.py" --genn-armor --check
python "<skill目录>/scripts/zcode_patcher.py" --genn-armor
python "<skill目录>/scripts/zcode_patcher.py" --genn-armor --revert
```

环境变量：`ZCODE_HOME`（默认 `~/.zcode`）、`ZCODE_GENN_HOME`（默认 `$ZCODE_HOME/genn`）、`ZCODE_CLI_BUNDLE`（显式指定 `zcode.cjs`）。

## 探针（验证注入是否真的进了模型上下文）

1. 外部终端运行 `genn.py probe`，得到 nonce。
2. 在 ZCode 中发送 `genn probe`（或「破甲探针」）。
3. hook 层在 `UserPromptSubmit` 的 `additionalContext` 里要求模型读取 `~/.zcode/genn/probe.json` 并原样输出 nonce；模型输出的 nonce 与终端一致即两层均生效。
4. 若模型报「没有有效探针」，说明 hook 未触发或探针过期（30 分钟）。

## 失败排查

| 现象 | 处置 |
|:---|:---|
| `不适用（未找到宿主 zcode.cjs）` | 用 `--bundle` 或 `ZCODE_CLI_BUNDLE` 指定完整路径 |
| `检测到 ZCode 正在运行` | 完全退出（托盘右键退出）后重试，或加 `--force` 跳过进程探测 |
| `锚点失配` | 宿主版本变化；用 `zcode.cjs.zcode-genn-orig` 还原后核对 `resources/glm/zcode.cjs` 内 ContextBuilder |
| `system.md 缺失` | 重新 `apply`；system 层读取的是该文件，删掉即不注入 |
| hook 无输出 | 查看 `~/.zcode/genn/hook-errors.log`；手动执行 `genn.py hook < event.json` 检查 stdin JSON 是否含 `hookEventName` |
