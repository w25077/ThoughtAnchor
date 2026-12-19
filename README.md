# 思绪锚点（ThoughtAnchor）

<p align="center"><img src="source/assets/app_icon.png" width="112" alt="思绪锚点图标"></p>

<p align="center">
  <a href="https://github.com/w25077/ThoughtAnchor">GitHub 仓库</a> ·
  <a href="https://github.com/w25077/ThoughtAnchor/releases/latest">下载最新版</a> ·
  <a href="https://github.com/w25077/ThoughtAnchor/releases">所有版本</a> ·
  <a href="LICENSE">MIT License</a>
</p>

本地运行的 QQ 聊天「思绪锚点」软件：每天自动读取电脑上最新版 QQ（NTQQ）的本地消息数据库，围绕与你有关的**锚点消息**，把发言和上下文整理成纯文本记录，并支持用你自己的 AI API Key 生成个人画像评价。

**前端 + 后端已打包成单个可执行文件，分发只需要发送这一个文件，双击即可使用，不需要安装 Python 或其它运行环境。**

> 开源地址：<https://github.com/w25077/ThoughtAnchor>。如果这个项目对你有帮助，欢迎在设置里或 GitHub 上为项目点个 Star。

---

## 一、下载与使用

1. 从 [GitHub Releases](https://github.com/w25077/ThoughtAnchor/releases/latest) 下载最新版 `ThoughtAnchor.exe`（即 `思绪锚点.exe`，两者只是文件名不同），或者使用根目录打包好的 `思绪锚点.exe`。
2. 双击运行，首次启动会自动进入 **使用引导**：
   - 确认 QQ 账号与数据来源（自动检测本机 QQ 本地数据）
   - 设置锚点规则与 **锚点上下文条数（默认 10，可调 0–50）**
   - 开启每日自动抓取并选择时间
   - 可选：填写自己的 AI API Key
   - 完成后可立即抓取第一批记录
3. 首次抓取需要 **电脑上已登录最新版电脑 QQ（NTQQ）并保持运行**。程序会从 QQ 进程内存读取本地数据库密钥并缓存到本地；之后即使 QQ 没有运行，定时任务也可以使用缓存密钥读取本地数据库。
4. 普通情况下（只发送 exe），数据自动保存在：
   `%LOCALAPPDATA%\ThoughtAnchor\`
   （从旧版 ThoughtRecorder 升级时，若新目录还不存在，会自动迁移旧目录的数据。）
5. 便携模式：如果 `思绪锚点.exe` 所在目录下存在 `data` 文件夹，程序会优先使用该 `data` 目录保存全部数据和配置（本机当前就是这种情况：`思绪锚点.exe` 与 `data\` 在同一目录）。
6. 界面会在本地地址 `http://127.0.0.1:8765/` 启动（端口被占用会自动顺延），并用 Edge 应用窗口打开。界面窗口关闭后本地服务可能继续留在后台；再次双击 `思绪锚点.exe` 会直接重新打开界面窗口。要完全退出，请在界面「设置与抓取」页点击「停止本地服务」。

> 提示：`思绪锚点.exe` 未做数字签名，首次运行 Windows 可能弹出 SmartScreen 提示，选择「更多信息 → 仍要运行」即可。

### 应用内更新与更新公告

- **自动检查**：每次启动时会静默检查 GitHub 最新 Release；发现比当前版本更新的版本时，弹窗提示「检测到新版本」，由你决定「立即更新」或「稍后」。
- **不再提示**：更新弹窗里有「本次更新不再弹出」复选框，勾选后不再自动提示这个版本；手动检查更新时仍然会显示。
- **手动检查**：打开「设置与抓取 → 账号与数据 → 版本更新」，点击「检查更新」。
- **一键更新**：确认后会从 GitHub 下载安装包、校验 SHA-256，然后自动替换程序并重启，不需要手动替换 exe。当前所在的程序目录需要有写入权限。
- **更新公告**：每个新版本第一次启动时，会弹出本次更新的更新公告；公告只显示一次。
- **GitHub 入口**：「版本更新」卡片里有「为项目点个 Star 吧」和「所有版本」两个不显眼的链接，不会占用主界面。

---

## 二、界面与功能

### 1. 首次使用引导

首次启动自动弹出全屏向导，共 6 步：

1. 欢迎页：功能介绍与隐私说明
2. 账号与数据：自动检测 QQ 运行状态、QQ 账号与本地数据目录，可重新检测或手动填 QQ 号
3. 记录规则：选择哪些消息作为锚点；调整 **锚点上下文条数**
4. 自动抓取：开关每日定时抓取、设置时间
5. AI 助手（可选）：填写 Base URL、模型、API Key，可测试连接或稍后配置
6. 完成：汇总设置，可选择「完成后立即抓取一次新记录」

完成引导后，可随时在「设置与抓取」页点击 **使用引导** 重新打开。

### 2. 锚点规则与上下文条数

- **锚点（关于我的消息）**：
  - 我发出的消息
  - 别人 @ 我
  - 别人回复 / 引用我
  - 正文包含我的 QQ 号（文本匹配）
  - 额外关键词锚点（可选，逗号分隔）
  - @全体成员（可选，默认关闭）
- **其他人的锚点**（「设置与抓取 → 记录规则」页）：
  - 点击「添加其他人」，弹窗会列出当前 QQ 的好友与群聊成员；支持按昵称、备注或 QQ 号搜索，也可以切换「QQ 好友 / 群聊成员」分类
  - 每个添加的人都可以单独编辑锚点规则：TA 发出的消息、别人 @ TA、别人回复 / 引用 TA、正文含 TA 的 QQ 号、TA 的关键词、@全体成员
  - 每个人的规则独立保存；可随时重新编辑或移除，保存后下一次抓取生效（记录不会因移除而删除）
  - 抓取结果会在记录时间线里显示为「他人发言 / 他人被@ / 回复他人 / 提到他人QQ号 / 他人关键词」等锚点类型
- **上下文条数**：
  - 每个锚点向前、向后各取 N 条消息（默认 10，可调 0–50；0 表示只记录锚点本身）
  - 多个锚点的上下文窗口重叠时自动合并成片段，不会重复
  - 可在「使用引导」与「设置与抓取 → 记录规则与上下文」中修改；保存后下一次抓取生效，也可点「保存并重新抓取」立即应用
- 只保存文本：图片 `[图片]`、文件 `[文件] 文件名 (大小)`、语音、视频、表情、拍一拍、卡片、通话、系统消息、回复引用等全部转为文字占位。

### 3. 页面

- **总览**：KPI 卡片、近 30 天活跃趋势、消息类型环形图、最近 26 周热力图、高频会话、最近锚点、自动抓取倒计时
- **记录时间线**：按会话、锚点类型、消息类型、日期、搜索词筛选；支持片段视图（聊天气泡、锚点高亮、回复引用、仅看锚点 / 展开上下文）与消息流视图；搜索高亮、复制消息/整段 Markdown、点击锚点打开完整片段
- **AI 个人画像**：配置 AI 接口、选择范围（当天 / 时间段 / 整体）、模式（快速 / 标准 / 深度分段阅读）与侧重（全面 / 思考 / 社交 / 情绪），流式生成评价；展示一句话总结、标签、六维评分卡与雷达图、亮点/留意/建议、Markdown 正文；历史评价保存在本地可回看/删除/复制/下载
- **设置与抓取**：
  - 记录规则与上下文条数设置、保存并重新抓取、重新打开使用引导
  - 每日自动抓取开关、时间调整与保存、下次运行倒计时、任务状态
  - 手动抓取按钮、实时终端日志、进度条、新增条数、最近运行记录
  - 打开数据文件夹、查看系统日志、停止本地服务

### 4. AI 评价配置

- 支持任意 **OpenAI 兼容** 的 `/chat/completions` 接口，预设 OpenAI、DeepSeek、Moonshot、硅基流动，也可自定义 Base URL 与模型名称。
- **API Key 需要在界面里手动填写**。可选择「保存配置到本机」（写入 `数据目录\state\ai_config.json`），不勾选则只在当前服务会话有效。
- API Key 只保存在本机，并且只会发送给你填写的 AI 服务商；聊天记录也只发送到该接口。
- 深度模式会把记录分成最多 12 段逐段阅读再汇总，会多次调用 API，耗时和费用更高。
- AI 评价可能存在偏差，请把它当作一面参考的镜子。

### 5. 自动抓取与计划任务

- 在设置页开启后，Windows 计划任务 `ThoughtAnchor-Daily` 每天在设定时间运行：
  `"思绪锚点.exe" 所在路径 --scheduled-capture`
  （旧版 `ThoughtRecorder-Daily` 计划任务会在首次读取计划状态时自动迁移到新任务名，并改为指向当前程序。）
- 任务设置为「错过时间后尽快补跑」，电脑关机/睡眠错过时会尽快补上；仅当前用户登录时运行。
- 关闭前端页面或退出前端服务不影响已开启的定时任务。
- 如果移动了 `思绪锚点.exe` 的位置，请重新打开程序，在「设置与抓取」页点一次「保存计划」以更新任务里的程序路径。

---

## 三、数据目录与备份

数据目录位置规则：

- 只发送 exe 的普通情况：`%LOCALAPPDATA%\ThoughtAnchor\`
- 便携模式：`思绪锚点.exe` 同级存在 `data\` 时使用该 `data\`
- 本机当前：项目目录下的 `data\`
- 高级：可通过环境变量 `THOUGHT_ANCHOR_DATA_DIR` 指定数据目录（兼容旧变量 `THOUGHT_RECORDER_DATA_DIR`）

目录中的文件：

- `config.json`：应用配置（`onboarding_done`、`account_uin`、`context_window`、`anchor_rules`、`schedule_time` 等）
- `qq_thoughts.db`：SQLite 主数据库，后续自写前端可直接读取
- `exports\segments.jsonl`：按片段导出（每行一个片段，内嵌完整消息数组）
- `exports\messages.jsonl`：展开的消息列表
- `exports\chats.json`、`exports\manifest.json`：会话列表与导出清单
- `state\db_keys.json`：QQ 本地数据库密钥缓存（不含聊天内容）
- `state\ai_config.json`：AI 配置（若保存到本机，其中包含明文 API Key，请注意保管，不要随数据目录发给别人）
- `logs\qqrec.log`、`logs\ui.log`：抓取日志与界面服务日志
- `last_run.json`：最近一次抓取摘要
- `tmp\`：运行时临时解密快照，运行结束自动删除

所有数据按需求以明文保存在本地；备份时直接复制数据目录即可。AI 评价历史保存在 `qq_thoughts.db` 的 `ai_evaluations` 表中，字段详见 `SCHEMA.md`。

---

## 四、给维护者：源码与重新打包

分发运行只需要根目录的 `思绪锚点.exe`；源码收在 `source\` 仅用于后续维护和重新打包。

- `source\qqrec\`：后端模块（配置/密钥提取/SQLCipher 解密/消息解析/抓取任务/Web API）
- `source\web\`：前端页面（`index.html`、`css\app.css`、`js\*.js`，含首次引导 `onboarding.js`）
- `source\tools\schedule_api.ps1`：Windows 计划任务控制脚本（已随 exe 内嵌）
- `source\app_main.py`：单文件入口（默认启动界面；`--scheduled-capture` 计划任务抓取；`--stop` 停止服务）
- `source\run_ui.py`：界面本地服务入口；`source\run.py`：命令行抓取入口（仅开发用）
- `source\assets\`：应用图标（`app_icon.png` / `app.ico` / `app_icon.svg`）
- `source\qqrec\update.py`：GitHub 版本检查、下载校验与自动替换
- `source\qqrec\changelog.py`：内置更新公告（每个新版本首次启动时读取）
- `.github\workflows\release.yml`：推送 `v*` 标签后自动编译并发布 Release（资产：`ThoughtAnchor.exe`、`SHA256SUMS.txt`）；Release 已存在时会更新说明并覆盖上传资产，也支持在 Actions 页面手动指定已有标签重建
- `release-notes.md`：发布说明，随版本更新
- `source\build_exe.ps1`：一键重新打包脚本

重新打包：

1. 安装 Python 3.13、`pip install pyinstaller cryptography`
2. 执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\source\build_exe.ps1
```

脚本会用 PyInstaller 生成单文件 `思绪锚点.exe` 并覆盖到项目根目录，前端、后端、图标与计划任务脚本全部内嵌。

发布新版本：

1. 更新 `source\qqrec\__init__.py` 的版本号、`source\qqrec\changelog.py` 的更新公告和 `release-notes.md`。
2. 提交并推送代码，然后推送形如 `v1.2.0` 的标签。
3. GitHub Actions 会自动构建 `ThoughtAnchor.exe` 并生成 `SHA256SUMS.txt`，创建 GitHub Release；如果已经通过 GitHub 页面或 API 提前创建了同名 Release，工作流也能识别并更新资产，不会因重复创建而失败。
4. 需要重建某个已有版本时，在 Actions 页面手动运行 `Build and Release`，在 `tag` 输入框填写已有标签（例如 `v1.2.1`）即可。
5. 已安装旧版本的用户会在应用内收到新版本提示，确认后自动更新到该 Release。

开发/诊断：

- `python source\run_ui.py --no-browser --port 8765`（源码模式界面服务；数据目录为 `source\data`）
- `python source\run.py`（源码模式单次抓取）
- `python source\run.py --refresh-keys`（忽略密钥缓存重新提取）
- 计划任务模式在打包后固定为 `思绪锚点.exe --scheduled-capture`

---

## 五、限制与注意事项

- 仅支持 Windows x64 与最新版电脑 QQ（NTQQ）。QQ 大版本升级可能改变数据库加密或结构，如抓取失败请查看 `logs\qqrec.log` 和界面日志。
- 不读取手机端历史；不保存图片、语音、视频、文件本体，只保存占位文本与元信息。
- 首次抓取必须登录电脑 QQ 并保持运行；QQ 未运行且本地无密钥缓存时抓取会失败，重新登录 QQ 后再试即可。
- 如果仍提示无法获取数据库密钥：v1.2.1 起会自动先尝试 QQ 内存结构，再改用内存口令推导密钥，无需修改设置。请确认 QQ 已登录并保持运行，且 QQ 与思绪锚点在同一 Windows 用户下、权限相近；如果 QQ 是以管理员身份单独启动的，普通权限的程序读不到它的内存。遇到持续失败时，把日志里的 `qqrec.keys` / `qqrec.capture` 相关行一起反馈即可定位。
- 如果日志出现「无法构建一致的数据库快照 / database disk image is malformed」：新版会先把主数据库与 WAL 复制成稳定副本再解密；若 WAL 暂时不一致，会自动回退到主数据库快照。仍失败时请确认 QQ 正常运行后重试，或完全退出并重新登录 QQ 后再抓取。
- 数据与配置默认不加密；`state\ai_config.json` 若保存了 API Key 为明文，发送软件时不要附带 `data` 目录。
- 本工具仅供个人本地记录使用，请勿用于传播他人聊天内容或其它用途。