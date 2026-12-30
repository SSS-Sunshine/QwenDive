# QwenDive 多人尝鲜内测部署与免安装客户端分发指南

本指南面向希望在一台 GPU 服务器上同时向多位体验者（例如 10–32 人）开放 QwenDive 尝鲜体验，并下发「解压双击即用」免安装 Windows 客户端的管理员与团队。

---

## 一、架构与隔离保障

1. **一人一体验码（热加载，无需重启网关）**：
   - `QWENDIVE_TOKEN` 保持为**管理员主密钥**（不限额、最高 8 路并发、拥有 `/api/admin/*` 管理权限）。
   - 每位体验者持有独立体验码（保存在服务器本地 `invites.json`，由 `QWENDIVE_INVITE_FILE` 指定），支持独立设置**有效期（天）、每日调用额度、每分钟频率上限（RPM）、同时在线设备数与最大并发通道数**，随时单人吊销，改完立即生效。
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

2. 签发、查看或吊销体验码（修改 `invites.json` 后网关自动热加载，无需重启）：

```bash
# 批量生成 10 个 7 天内测体验码（每人 300 次/天、30 次/分、最多 2 台设备、4 路并发）
python -m server.beta_admin batch --prefix beta --count 10 --days 7 --daily-quota 300 --rpm 30 --max-lanes 4

# 单独为某位体验者生成体验码
python -m server.beta_admin create --user alice --days 14 --daily-quota 500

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

---

## 三、构建免安装 Windows 绿色体验包

无需体验者安装 Python、Conda、pip 或 FFmpeg，`scripts/build_beta_client.py` 会自动拉取官方嵌入式 Python 3.11 运行时、精简客户端依赖、端侧 ONNX 语音模型（SenseVoice-int8 / Silero VAD / CAM++）与 `ffmpeg.exe`，打包为单个绿色 ZIP（产物默认输出到 `dist/`，已被 `.gitignore` 忽略）：

### 方式 A：发同一份通用包 + 每人私信一个专属体验码（推荐）

```powershell
python scripts/build_beta_client.py `
  --server wss://YOUR_SERVER_HOST:8151/ws/skydive-native `
  --max-lanes 4 `
  --pip-index-url https://pypi.tuna.tsinghua.edu.cn/simple
```

生成 `dist/QwenDive-Beta-Win64.zip`。体验者解压后双击 **`启动QwenDive体验版.bat`**：
- 首次启动自动弹出「**✨ 欢迎体验 QwenDive 内测版**」激活窗口；
- 粘贴管理员发给他的专属体验码 → 实时核验服务器与额度 → 自动保存 `.env` 并直接进入右下角托盘待机；
- 后续随时双击 **`修改配置或更换体验码.bat`** 即可可视化更换体验码或切换为自己的阿里百炼 API Key。

### 方式 B：为 VIP 体验者生成预埋专属码的「零输入」一键包

```powershell
python scripts/build_beta_client.py `
  --server wss://YOUR_SERVER_HOST:8151/ws/skydive-native `
  --invite-code qd-beta-alice-xxxx `
  --label alice `
  --max-lanes 4
```

生成 `dist/QwenDive-Beta-Win64-alice.zip`，对方解压后双击即连，连体验码都不用输入。
