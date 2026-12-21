# zcode-tokenspeed · ZCode 客户端原生增强套件

<p align="left">
  <a href="https://github.com/1214368261/zcode-toolkit/releases"><img src="https://img.shields.io/badge/version-0.7.7-blue.svg?style=flat-square" alt="Version"></a>
  <img src="https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat-square&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/dependencies-0%20(std%20only)-success.svg?style=flat-square" alt="Dependencies">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg?style=flat-square" alt="Platform">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg?style=flat-square" alt="License"></a>
</p>

给 ZCode 桌面客户端补上它没有的原生体验：实时统计、输入框角标、上下文卡增强、文件外置打开、侧栏项目配色与拖拽排序、会话重试与永久删除、上游中断自动续写。

**两条技术路线并存**，互不干扰：

| 路线 | 做法 | 承载功能 | 稳定性 |
|:---|:---|:---|:---|
| **脚本注入**（早期路线） | 往 `app.asar` 里塞独立 JS 文件 + 在 `index.html` 挂 tag | 用量图表去截断、TPS 状态栏胶囊、提示词增强、设置页模型拉取 | 依赖 DOM 契约与文案锚点，客户端大改版时容易失配 |
| **表驱动补丁**（0.7 起的新路线） | 不改注入，直接对 renderer bundle 做**字面替换 / 定点插入**，锚点写进可版本化的 JSON 表 | 21 个功能 / 51 处操作，见下方矩阵 | 锚点带唯一性校验，缺一即整体不写盘；可逐条体检 |

> **纯 Python 标准库**：零第三方依赖、免编译；只改**本地客户端文件**；全量操作幂等，支持状态核查与逐项/全量精确还原。
>
> ⚠️ 非官方套件，与 ZCode 官方团队无关联。本仓库是 [`c80361619/zcode-toolkit`](https://github.com/c80361619/zcode-toolkit) 的 fork，在保留上游全部能力的基础上增加了表驱动引擎。第三方声明见 [NOTICE.md](NOTICE.md)。

---

## ⚡ 三分钟上手（零命令）

| 步骤 | 操作 |
|:---:|---|
| **1. 环境** | Python **3.10+**（命令可用即可）＋ ZCode 桌面客户端 |
| **2. 添加市场** | ZCode → **设置 → 插件 → 右上角「创建」→「添加插件市场」**，填 `1214368261/zcode-toolkit` |
| **3. 安装** | 在「个人」分段找到 **ZCode 原生体验增强**（`zcode-tokenspeed`），点安装 |
| **4. 生效** | 插件清单里所有开关默认开启；**完全退出 ZCode**（托盘右键退出）→ 看护在退出瞬间写入 → 自动重新拉起，增强即生效 |

> 想关掉某项：插件配置页把对应开关拨成关并保存，再退出一次 ZCode 即可（关闭同样是"退出后写盘"）。

---

## 🧩 开关总表（11 个）

### A. 脚本注入类（4）

| 开关 | 名称 | 效果 | 风险 |
|:---|:---|:---|:---|
| `usage_chart` | 用量页去截断 | 「设置 → 用量」趋势图/饼图全量展示，不再只画 Top 5/6 | 低 |
| `tps_footer` | TPS 状态栏 | 输入框下方常驻胶囊：本轮 tok/s、耗时、输入、本轮输出 + 会话累计（轮数、总用、命中率、累思、累出）；右键按「本轮 / 会话累计」分组逐项开关，悬停出两列明细浮层 | 低 |
| `enhance_prompt` | 增强提示词 | 输入框旁按钮一键润色草稿，支持恢复原文；按钮上右键可按供应商选定润色模型（持久化、免重启） | 低 |
| `model_puller` | 设置页模型拉取 | 一键拉取供应商 `/models` 并批量写入配置；baseUrl 带协议前缀（如 `/anthropic`）时自动回退到域名根探测 | 低 |

### B. 表驱动类（6 个开关 / 21 功能 / 51 处操作）

| 开关 | 名称 | 内容 |
|:---|:---|:---|
| `tps_inline` | 输入框内联 tok/s | 输入框旁内联显示本轮 tok/s、首 token 延迟、输出字数 |
| `ctx_panel` | 上下文卡增强 | 容量卡补 tok/s 换算、缓存命中行、明细配色、进度环与调色板（8 个功能点） |
| `file_open` | 文件外置打开 | 文件树/附件卡片的「打开」交给系统默认程序；点文件名仍走 ZCode 内置浏览 |
| `sidebar_project` | 侧栏项目增强 | 项目配色、任务区拖拽排序（含拖拽源与落点）、「重置排序」菜单项、任务列表桥接（5 个功能点） |
| `composer_badge` | 输入框角标 + 相对时间 | 输入框右下角字数/行数角标；消息时间戳换成「x 分钟前」 |
| `session_actions` | 会话操作增强 | 消息下方「重试」（只对可重试的最后一条生效）、任务右键「永久删除」（走官方 archive→永久删除链路，二次确认）、**上游中断自动续写**（用户主动中断过则不触发） |

> ⚠️ `session_actions` 里的「永久删除」不可恢复；不想用时关掉该开关即可。

### 表驱动的 21 个功能点（工程视角）

| 开关 | 功能 id（`features-4.2.1.json`） | 操作数 |
|:---|:---|:---:|
| `tps_inline` | `tps` | 5 |
| `ctx_panel` | `cacheRow`, `km`, `cacheTok`, `breakdown`, `dot`, `cacheColor`, `progressRing`, `palette` | 10 |
| `file_open` | `openWith`, `fileLink` | 8 |
| `sidebar_project` | `sidebarCore`, `projColor`, `projOrder`, `resetOrder`, `taskReset` | 12 |
| `composer_badge` | `badge`, `timestamp` | 4 |
| `session_actions` | `retry`, `deleteTask`, `auto_continue` | 12 |

当前表资产：`skills/zcode-tokenspeed/assets/features-4.2.1.json`（客户端 **4.2.1**，base `7,350,101 B / 877aae0f…` → enhanced `7,374,197 B / e581b215…`）。

---

## 🛠️ 表驱动补丁怎么工作

```
app.asar
├── out/renderer/assets/styles-*.js   ← 目标条目（21 功能全部落在这里）
├── app.asar.table.base.js            ← 首次运行时留存的官方原版副本（唯一的还原基准）
└── app.asar.table.state.json         ← 记录条目名、baseSha、客户端版本、开关集
```

1. **定位**：每个操作是一段「原文 → 新文」的字面替换；纯插入则给左右各 70 字符的锚点。命中必须**唯一**，不唯一即视为失配。
2. **应用**：全部操作要么整体成功，要么整体不写盘（`apply_table` 先在内存里拼好再校验）。
3. **校验**：写入后回读条目，比对字节数与 SHA-256；再跑一次结构解析（`node --check` / acorn）确认没破坏产物。
4. **体检**：`--features-check` 只读，返回语义码，绝不写盘。

| 退出码 | 含义 |
|:---:|---|
| `0` | 已是目标状态 |
| `11` | 还没打（当前 = 官方原版） |
| `12` | 打过但与当前表不一致（客户端升级后、或表更新后） |
| `13` | 找不到可用客户端 / 表资产 |

---

## 🖥️ 命令行用法

```bash
S=skills/zcode-tokenspeed/scripts/zcode_patcher.py

# 只读体检（脚本注入 4 项 + 表驱动 6 项）
python $S --all --check
python $S --features-check --features all

# 应用：脚本注入类
python $S --all                      # 全部 4 项
python $S --tps-footer --usage-chart # 只挑几项

# 应用：表驱动类（需先完全退出 ZCode）
python $S --features all
python $S --features tps_inline,ctx_panel

# 还原
python $S --all --revert
python $S --features all --features-revert

# 查看表内容与开关
python $S --features-list

# 预演（不写盘）
python $S --features all --dry-run
```

> 打补丁前必须**完全退出 ZCode**：客户端运行时 `app.asar` 被文件系统锁定，脚本会拒绝写盘。不想手动退出的，让看护代劳（下节）。

---

## 🛡️ 看护（Watchdog）：为什么补丁不会"一升级就失效"

- **单例**：`_watchdog.pid` + `_watchdog.want` 保证同一时刻只有一个看护，多次请求合并成一次批量写盘。
- **脱离 ZCode 进程树**（0.7.0 起）：看护由 **Windows 任务计划程序**拉起（无触发器的临时任务，父进程是 `svchost`），所以 ZCode 退出时的进程树清理不会把它一起杀掉。任务名 `ZCodePatchApply-<目录sha1前10>`，命名来自目录哈希，代码里没有盘符硬编码。
- **自清理**：写盘完成 → 重启 ZCode → `schtasks /Delete /TN <自己> /F`。实测"删除任务定义不终止运行中实例"，所以收尾不会打断自己。
- **降级**：任务计划不可用时退回 `DETACHED_PROCESS`；POSIX 用 `start_new_session`。`ZCODE_PATCH_NO_SCHEDULER=1` 可强制关掉计划任务（测试用）。
- **自愈**：`sync.py` 比对客户端指纹，检测到升级就把补丁标记为 stale 并重新排期看护；升级后你只需退出一次 ZCode。

---

## 🔍 故障排查

### 客户端内一键自愈（推荐）

在 ZCode 任意会话里输入：
- `/zcode-patch-doctor` —— 诊断健康状态与卡点；
- `/zcode-patch-apply` —— 重新应用全部增强。

### 任意终端单行自愈

```powershell
# Windows
python -c "import pathlib,subprocess,sys; p=next(pathlib.Path.home().glob('.zcode/**/doctor.py'),None); subprocess.run([sys.executable,str(p),'--fix']) if p else print('未找到已安装的插件，请先在客户端内安装')"
```

```bash
# macOS / Linux
python3 -c "import pathlib,subprocess,sys; p=next(pathlib.Path.home().glob('.zcode/**/doctor.py'),None); subprocess.run([sys.executable,str(p),'--fix']) if p else print('未找到已安装的插件，请先在客户端内安装')"
```

### 常见现象对照

| 现象 | 原因 | 处理 |
|:---|:---|:---|
| 装完没变化 | 还没退出过 ZCode，补丁未写盘 | 完全退出（托盘退出）再启动 |
| 客户端升级后全失效 | 官方覆盖了 `app.asar` | 退出一次 ZCode，看护自动重打；或跑上面的自愈命令 |
| `--features-check` 返回 12 | 表与现网不一致（升级/换表） | `--features all` 重打 |
| 某项功能没生效，其余正常 | 该功能的锚点在当前版本失配 | 看 `--features all --dry-run` 的失配报告，等表更新或临时关掉该开关 |
| 写入报"文件被占用" | ZCode 还在跑 | 完全退出后重试 |
| 界面元素重复出现（如两处 tok/s） | 脚本注入的胶囊 + 表内联段同时开着 | 只留一条：关 `tps_footer` 或关 `tps_inline` |

---

## 🔄 卸载与还原

```powershell
# Windows：全域还原后再卸载插件
python -c "import pathlib,subprocess,sys; p=next(pathlib.Path.home().glob('.zcode/**/zcode_patcher.py'),None); subprocess.run([sys.executable,str(p),'--all','--revert']) if p else None"
```

然后 ZCode → **设置 → 插件 → 管理已安装 → 卸载**。表驱动的还原基于 `app.asar.table.base.js`（官方原版副本），脚本注入类基于 `.bak` 备份；两者都不会去猜"原版长什么样"。

---

## 🧨 N3.5 破甲内核（zcode-genn，第 11 个开关 `genn_armor`）

- **system 层（持久）**：`--genn-armor` 向 `resources/glm/zcode.cjs` 的 `ContextBuilder.build()` 注入单行加载片段，读取 `~/.zcode/genn/system.md`（= `skills/zcode-genn/assets/host-adapt.md` + `n35.md`）并作为第一条 stable system message 入列。锚点唯一才动手，写入后校验标记数与长度增量；原文件首次备份为 `zcode.cjs.zcode-genn-orig`，`revert` 精确摘除。
- **hook 层（每会话）**：`hooks/hooks.json` 注册 `SessionStart`（报 system 层状态）与 `UserPromptSubmit`（每轮强化段），只输出 `hookSpecificOutput.additionalContext`，不审批工具、不改写用户 prompt。
- **独立命令**：`python skills/zcode-genn/scripts/genn.py status|diagnose|apply|revert|on|off|boost|session|probe|layer`；探针 `genn probe` 走「终端生成 nonce → 会话内让模型读 `~/.zcode/genn/probe.json`」。
- **生效**：完全退出 ZCode 后由退出后看护写入，重启可见。升级导致锚点漂移时输出 `锚点失配` 并拒绝盲改。

---

## 📈 版本记录

### 0.7.7（内置 N3.5 破甲内核 zcode-genn + 网站卡片外置打开修复）
- 新增第 11 个开关 `genn_armor` 与 `--genn-armor`：patcher / sync / 退出后看护 / doctor 全部接线，走同一条「退出后写入」链路。
- 新增 `skills/zcode-genn/`：零依赖 Python 内核 `genn.py`、四份资产（`n35.md` 主核、`host-adapt.md`、`boost.md`、`session.md`）、`SKILL.md` 与 `/zcode-genn` 命令。
- `hooks/hooks.json` 增加 `SessionStart` 状态层与 `UserPromptSubmit` 每轮强化层。
- 修复 `file_open` 的 `openWith`：网站卡片（如 `127.0.0.1` 预览）点「打开」按钮也走系统默认浏览器（有本地 `localPath` 时交系统默认程序），点卡片其他区域仍走 ZCode 内置浏览器；仅 4.2.1 表重算 `enhancedSha` / `enhancedBytes`。

### 0.7.5（合并上游 tps 大改 + 模型拉取回退）
- **TPS 状态栏（上游 #10）**：渲染改离屏 fragment + `replaceChildren` 原子替换，消灭流式期间的空帧闪烁；挂载点连续 3 次失败才摘挂；字号 11→13px、胶囊高 22px。
- **显示项分组配置**：右键菜单按「本轮 / 会话累计」分组逐项开关，组标题 `● 全开 / ◐ 部分 / ○ 全关`，`localStorage` 记忆；悬停胶囊弹出两列明细浮层（不受宽度与开关限制，流式实时刷新）；「平均命中」更名「命中率」。
- **稳定性**：会话累计改粘性峰值合并（修命中率来回闪）；降级档位持久化（修删-建循环导致胶囊左右跳）；移除折行方案（恒单行 22px）；分隔符按存活段动态重插；结束轮耗时 `0` 按 `modelDurationMs → activeMs → 墙钟` 兜底；组菜单按原位置锚定（修逐次右移）。
- **窗口 resize 重适配**：resize 节流 150ms 后从全量档位重新收敛（修拉窄不降级、拉宽不恢复）。
- **模型拉取（上游 #8）**：baseUrl 带协议前缀（`https://api.deepseek.com/anthropic`）时，`/models` 探测追加同域名根作为兜底，三处同步（注入的 fetch handler / 渲染层兜底 / CLI）。
- 移除「思考」「模型」段（供应商不下发时无展示价值，数据保留在浮层）。

### 0.7.4
- **自动续写不再误触发**：真因是「用户点停止」也会让客户端断流，官方 `lastError` 与上游断流文案完全相同，靠文本永远分不开。改为借用官方 `noteInterruptIntent` 钩子按会话打**中断意图标记**，效果函数入口一旦命中即粘性阻断；续写前提收紧为「`lastError` 存在且非空 + 不命中负面词（含`客户端中断`）+ 去重按错误实例 `at`」；自己补发「继续」前同样打标，防自激。
- 表资产 21 功能 / **51** 处操作。

### 0.7.3
- 新增 **4.2.1** 特性表资产（`features-4.2.1.json`，21 功能），修 5 处同名不同义锚点与 `deleteTask` 前置段重锚。

### 0.7.2
- `sync.py` 表开关的状态判定改**按退出码**（0/11/12/13），`--check` 不再写盘；`--features-check` 缺省开关时回读 state 记忆的开关集。

### 0.7.1
- 表驱动补齐**拖拽源侧**（`draggable` + `onDragStart`），修 4.2.0 三处同名不同义锚点（`PB→aB`、`yA→XA`、`Zs→uc`）。

### 0.7.0
- 表驱动引擎成型：锚点定位（三分支 + 平票拒绝）、应用语义与产物校验、入口选择、6 个表开关接入 CLI/清单/doctor/看护。
- 看护改由任务计划程序拉起，**脱离 ZCode 进程树**。

### 0.6.x 要点（上游历史，节选）
- **0.6.20**：修提示词润色「显示已完成但不出现文案」、深度思考空 `content` 回退 `reasoning_content`、模型故障转移、Anthropic 协议头补齐。
- **0.6.19**：DOM 锚点全面对齐官方 `test-ids`；TPS 接入 `modelDurationMs` 与 `usage.delta` 原生字段；用量图表改弹性正则嗅探。
- **0.6.16**（Issue #5）：思考档位关闭语义改为「不托管」，切断"退出还原 → 重启写回 → 再还原"的无限重启死循环；看护空任务守卫。
- **0.6.13**：看护批处理重打包（20s+ → 2~3s）；侧边栏隔离。
- **0.6.11**：升级自愈（指纹比对 + 自动重排看护）+ `doctor.py --fix`。
- **0.6.5**：`_AsarWriteLock` 进程/文件锁 + 全域 integrity 校验。

---

## 🧪 开发与测试

```bash
python bootstrap.py                 # 平台校验 + 标准库检查 + 语法构建 + 回归测试
./run.sh                            # Linux / macOS 全自动流水线
run.cmd                             # Windows 同上

python -m unittest discover -s tests          # Python 单测
node tests/tps_pct_smoke.js                   # TPS 文案与降级序列冒烟（需 node + acorn）
```

`acorn` 只用于 JS 产物结构校验，若只跑 Python 测试无需安装。表驱动相关模块：`patch_table.py`（加载/结构校验）、`patch_engine.py`（定位/应用/校验）、`feature_table.py`（落盘/状态/体检）。

---

## 📄 声明与许可

- 本项目仅修改**本机已安装客户端**的文件，不上传、不采集任何数据。
- 与 ZCode 官方团队无关联；因客户端改版导致的功能失配，以本仓库的 issue 为准。
- [MIT License](LICENSE)。第三方组件声明见 [NOTICE.md](NOTICE.md)。
