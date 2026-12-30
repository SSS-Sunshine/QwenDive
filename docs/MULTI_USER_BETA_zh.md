# QwenDive 多人尝鲜内测部署与跨平台安装包分发指南

本指南面向希望在一台 GPU 服务器上同时向多位体验者（例如 10–32 人）开放 QwenDive 尝鲜体验，并下发**免配置安装程序（Windows `.exe` / 便携 `.zip`、macOS `.dmg`、Ubuntu `.deb` / `.tar.gz`）**的管理员与团队。

---

## 一、架构与隔离保障

1. **一人一体验码（热加载，无需重启网关）**：
   - `QWENDIVE_TOKEN` 保持为**管理员主密钥**（不限额、最高 8 路并发、拥有 `/api/admin/*` 管理权限）。
   - 每位体验者持有独立体验码（保存在服务器本地 `invites.json`，由 `QWENDIVE_INVITE_FILE` 指定），支持独立设置**有效期（`0`=永久）、每日调用额度（`0`=不限量）、每分钟频率上限（`0`=不限速）、同时在线设备数与最大并发通道数**，随时单人吊销或设为不限量，改完立即生效。
2. **多租户会话与画面严格隔离**：
   - `/ws/skydive-native` 与 `/ws/skydive-video` 均强制校验 `owner_token_hash`，不同体验者即便使用相同的 `session` 参数也会被自动隔离为独立会话 ID，杜绝跨用户视频帧或窗口上下文串流。
   - 空闲会话超过 `QWENDIVE_SESSION_IDLE_TIMEOUT_S`（默认 1800 秒）自动释放席位。
3. **全局公平并发调度**：
   - 网关连接池扩容至 `128` 连接，并通过全局异步信号量 `QWENDIVE_MAX_INFLIGHT_VLM`（默认 `16`）公平排队调度到 vLLM（结合 `--enable-prefix-caching` 与 FP8 KV Cache，单台双 48GB 4090 可稳定承载 20–32 人并发尝鲜）。
   - 本机零延迟快捷指令（打开应用、系统设置、音量、计算器等）不消耗体验者 VLM 每日额度。

---

## 二、服务端开启多人托管模式

1. 在服务端 `.env` 中加入：

```env
QWENDIVE_MAX_CONCURRENT_SESSIONS=32
QWENDIVE_MAX_INFLIGHT_VLM=16
QWENDIVE_USER_MAX_LANES=4
QWENDIVE_SESSION_IDLE_TIMEOUT_S=1800
QWENDIVE_INVITE_FILE=./invites.json
```

2. 签发、调整不限量、查看或吊销体验码（修改 `invites.json` 后网关自动热加载，无需重启）：

```bash
# 批量生成 10 个 7 天内测体验码（每人 300 次/天、30 次/分、最多 2 台设备、4 路并发）
python -m server.beta_admin batch --prefix beta --count 10 --days 7 --daily-quota 300 --rpm 30 --max-lanes 4

# 单独生成永久不限量体验码（--days 0 --daily-quota 0 --rpm 0）
python -m server.beta_admin create --user alice --days 0 --daily-quota 0 --rpm 0 --max-sessions 4

# 将已有体验码一键调整为永久不限量
python -m server.beta_admin unlimited beta-01 beta-02 beta-03

# 查看当前所有体验码
python -m server.beta_admin list

# 随时回收指定体验者（支持按用户名或体验码精确匹配）
python -m server.beta_admin revoke alice
```

3. 远程 HTTP 管理与在线状态监控（使用管理员 `QWENDIVE_TOKEN`）：

```bash
# 公开健康与当前席位（无个人隐私）
curl -sk https://YOUR_SERVER_HOST:8151/api/health

# 查看当前在线用户与用量快照（需管理员 Bearer）
curl -sk -H "Authorization: Bearer YOUR_MASTER_TOKEN" https://YOUR_SERVER_HOST:8151/api/admin/status

# 体验码预校验接口（客户端激活弹窗调用）
curl -sk -X POST https://YOUR_SERVER_HOST:8151/api/beta/verify \
  -H "Content-Type: application/json" \
  -d '{"token":"qd-beta-xxxx"}'
```

4. **服务端对话遥测、实时痛点检测与后台监控看板（默认关闭，按需开启）**：

   在服务端 `.env` 中开启后，网关会以 `0600` 权限将每位体验者的**语音转写文本、路由轨道（`LOCAL`/`FAST`/`PLAN`/`QA`/`IGNORED`）、前台窗口名、动作执行结果、视觉自检结论与延迟**结构化落盘到本机 SQLite + 按日 JSONL（**绝不落盘原始截图或原始音频**），并实时标注 9 类高频痛点（情绪吐槽、`LOCAL` 捷径误触发、多步原地打转、执行报错、纠偏重说、自检失败、疑似误忽略、ASR 疑似误识、高延迟）：

```env
QWENDIVE_TELEMETRY_ENABLED=1
QWENDIVE_TELEMETRY_DIR=./data/telemetry
```

   - **实时后台 Web 看板**：浏览器打开 `https://YOUR_SERVER_HOST:8151/admin/monitor`，输入管理员 `QWENDIVE_TOKEN` 登录即可实时查看：KPI 总览、痛点分类柱状图、按体验者聚合统计、每 5 秒自动刷新的全量对话流、单会话时间线回放抽屉，以及点击「**🧠 AI 一键挖掘痛点**」自动调用后端大模型生成 P0/P1/P2 根因与代码修复建议报告。
   - **命令行离线挖掘与历史日志回填**：

```bash
# 回填历史网关 stdout 日志（幂等去重）并立即生成一份 AI 痛点挖掘报告
python -m server.pain_miner \
  --telemetry-dir ./data/telemetry \
  --import-log /path/to/gateway.log \
  --hours 24
```

---

## 三、Windows 一键 `.exe` 安装包与便携 `.zip`（现已完整支持）

无需体验者安装 Python、Conda、pip 或 FFmpeg，`scripts/build_beta_client.py` 会自动拉取官方隔离版 Python 3.11 运行时、精简客户端依赖、端侧 ONNX 语音模型（SenseVoice-int8 / Silero VAD / CAM++）、`ffmpeg.exe`，编译原生无黑窗 GUI 启动器 **`QwenDive.exe`** 与 **`QwenDive配置中心.exe`**，并调用 Inno Setup 6 输出单文件 Windows 安装向导 **`QwenDive-Beta-Setup-Win64.exe`**（无需管理员 UAC 权限，自动建桌面图标、开始菜单与系统卸载项，升级时自动保留已激活体验码）：

### 方式 A：发同一份通用安装包 + 每人私信一个专属体验码（推荐）

```powershell
# 如本机尚未安装 Inno Setup 6，一行免管理员安装：
winget install --id JRSoftware.InnoSetup --scope user --silent

# 同时构建单文件 Setup .exe 安装包 + 绿色免安装 .zip（也可传 --format exe 或 --format zip）
python scripts/build_beta_client.py `
  --server wss://YOUR_SERVER_HOST:8151/ws/skydive-native `
  --max-lanes 4 `
  --format both `
  --pip-index-url https://pypi.tuna.tsinghua.edu.cn/simple
```

产物输出在 `dist/`（已被 `.gitignore` 忽略）：
- **`dist/QwenDive-Beta-Setup-Win64.exe`**：体验者双击 → 一路 Next → 自动创建桌面「QwenDive 体验版」图标 → 首次启动弹出深色体验码激活窗 → 粘贴体验码点「验证并开始体验」→ 自动常驻右下角托盘。
- **`dist/QwenDive-Beta-Win64.zip`**：绿色便携版，解压到任意目录（支持中文与空格路径）后双击 **`QwenDive.exe`** 即可使用。

### 方式 B：为 VIP 体验者生成预埋专属码的「零输入」专属安装包

```powershell
python scripts/build_beta_client.py `
  --server wss://YOUR_SERVER_HOST:8151/ws/skydive-native `
  --invite-code qd-beta-alice-xxxx `
  --label alice `
  --format exe `
  --max-lanes 4
```

生成 `dist/QwenDive-Beta-Setup-Win64-alice.exe`，对方安装完成启动即连，无需输入任何体验码。

---

## 四、跨平台构建：macOS `.dmg` 与 Ubuntu `.deb` / `.tar.gz`

项目已复用 PR #11（Ubuntu X11）与 PR #13/#14（macOS 原生 Swift + Qt）的跨平台底座，三端共享同一套体验码激活弹窗与 `~/.qwendive/.env` 只读安装目录隔离机制：

| 平台 | 构建脚本 | 输出产物 | 体验者安装方式 |
| :--- | :--- | :--- | :--- |
| **Windows x64** | `scripts/build_beta_client.py` | `QwenDive-Beta-Setup-Win64.exe` + `.zip` | 双击 `.exe` 下一步安装（免管理员） |
| **macOS Apple Silicon (14+)** | `scripts/build_beta_macos.sh` | `QwenDive-Beta-macOS-arm64.dmg` | 打开 `.dmg` 将 `QwenDive.app` 拖入「应用程序」 |
| **Ubuntu x64 (X11)** | `scripts/build_beta_ubuntu.sh` | `qwendive-beta_*_amd64.deb` + `.tar.gz` | `sudo apt install ./qwendive-beta_*.deb` 或解压执行 `./install.sh` |

### 本地构建命令

```bash
# macOS (Apple Silicon / macOS 14+)
bash scripts/build_beta_macos.sh --server wss://YOUR_SERVER_HOST:8151/ws/skydive-native --max-lanes 4

# Ubuntu x64 (X11)
bash scripts/build_beta_ubuntu.sh --server wss://YOUR_SERVER_HOST:8151/ws/skydive-native --max-lanes 4
```

### 没 Mac/Linux 本机？用 GitHub Actions 一键三端云构建

仓库已提供可直接启用的三端构建工作流模板 [`scripts/ci/build-beta-installers.yml`](../scripts/ci/build-beta-installers.yml)：
1. 将其复制到仓库的 `.github/workflows/build-beta-installers.yml`（在 GitHub 网页端直接新建粘贴，或运行 `gh auth refresh -s workflow` 后推送）；
2. 打开 GitHub 仓库 → **Actions** → **Build Cross-Platform Beta Installers (Win / macOS / Ubuntu)**；
3. 点击 **Run workflow**，在弹窗里填入你的公网 `server_url`（运行时注入，绝不写入 Git 仓库）；
4. 约 4–6 分钟后即可在 Artifacts 一键下载 **Windows `.exe`、macOS Apple Silicon `.dmg`、Ubuntu `.deb` / `.tar.gz`** 全部三端安装包。
