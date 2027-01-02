<h1 align="center"><img src="assets/hero.svg" width="100%" alt="QwenDive · 千跃"></h1>

<p align="center">
  <a href="https://github.com/SSS-Sunshine/QwenDive/releases"><img src="https://img.shields.io/github/downloads/SSS-Sunshine/QwenDive/total?style=flat-square&label=%E6%80%BB%E4%B8%8B%E8%BD%BD%E9%87%8F&color=0284C7" height="24" alt="总下载量"></a>
  <a href="https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8"><img src="assets/model-weights.svg" height="24" alt="Hugging Face · Qwen4-35B-A3B-FP8"></a>
  <a href="https://www.bilibili.com/video/BV19vSJz9ERh"><img src="assets/bilibili.svg" height="24" alt="哔哩哔哩测试视频"></a>
  <a href="README.md"><img src="assets/lang-en.svg" height="24" alt="English"></a>
  <img src="assets/lang-zh-active.svg" height="24" alt="简体中文">
  <a href="README_ru.md"><img src="https://img.shields.io/badge/RU-%D0%A0%D1%83%D1%81%D1%81%D0%BA%D0%B8%D0%B9-475569?labelColor=334155" height="24" alt="Русский"></a>
</p>

**千跃是可以随时打断的 Windows 桌面助手。** 按 `Alt+D` 圈出一个按钮，问“这个选项有什么用？”千跃会在旁边显示讲解。执行任务时，你也可以说“停一下，换左边那个”，或追加下一步。

| 优势 | 工作方式 |
| --- | --- |
| 边做边听 | 本地持续识别中英文，支持句中预判、自动按需扩容至最多 8 路并发推理通道（`QWENDIVE_MAX_LANES`）与跨通道共享上下文（`SharedDuplexContext`），一个通道在操控或流式输出时，另几路可同步响应新提问。 |
| Windows 专家级语义接口 | 为未改权重的开源 VLM 提供高层 OS 原语（基于 Windows 内置 WinRT OCR 的 `click_text`、`window_op`、`browser_op`、`system_op` / `ms-settings:*`）、本机应用目录优先检索、按前台场景动态挂载的 Windows 技能卡、`Alt+Tab` 级前台切窗及 UIPI 检测 + 一键 UAC 提权。 |
| 常用操作走本地 | 打开本机软件/常用网站、计算器算式直输、系统设置直达、调音量、滚屏等直接调用 Windows，省去模型往返。 |
| 结合画面、UIA 与 OCR 定位 | Qwen4 同时参考 1080p 画面、Windows UI 自动化控件树与原生 WinRT OCR 词级定心。视频和控制各用一条 WSS 连接，共用 TCP 8151。 |
| 连续键鼠与拖拽 | 支持受限时长键盘/鼠标长按、平滑拖拽和相对位移，具备失焦、超时与急停自动逆序释键保护。 |

**反馈与纠错**　右键悬浮球或托盘，选择「本机反馈记录」。可以标记刚才的问题，查看同类失败和口头纠正，复制不含原始输入的反馈草稿，或关闭记录。详见[使用方法与回归测试](docs/DESKTOP_FEEDBACK_zh.md)。

**数据边界**　默认托盘休眠。唤醒后，麦克风音频留在本机（除非设置 `QWENDIVE_DEV_CAPTURE_MEDIA=1` 向网关提交原始诊断数据），屏幕画面会传到你的网关。需要模型处理的请求还会发送转写文本、窗口和控件信息、声纹分数及近期操作摘要。

[查看讲解卡片](assets/callout_preview.png) · [架构与实测数据](docs/ARCHITECTURE.md) · [多路并发全双工架构](docs/FULL_DUPLEX.md) · [多人尝鲜托管与免安装包指南](docs/MULTI_USER_BETA_zh.md) · [连续键鼠与拖拽协议](docs/INPUT.md) · [MIT 许可](LICENSE)

## 免费试用与开源交流群（下载即用）

想零配置直接体验 **QwenDive (千跃)**？前往 [**GitHub Releases (最新版)**](https://github.com/SSS-Sunshine/QwenDive/releases/latest) 下载对应系统安装包（免装 Python、内置端侧语音识别模型、FFmpeg、8 线程极速安装与每分钟自动更新检测），首次打开粘贴下方任意一个**公开定期体验码**即可直连官方托管的 `Qwen4-35B-A3B` 体验服（也可以点击弹窗左下角「⚙️ 高级配置」切换为你自己的阿里百炼 API Key 或本地服务器）。

- **Windows 10/11 (x64)**：下载 `QwenDive-Beta-Setup-v*-Win64.exe` 双击一路下一步安装（8 线程极速安装，免管理员权限，后续自动更新）。
- **Ubuntu (x64, X11)**：下载 `qwendive-beta_0.5.0_amd64.deb` 执行 `sudo apt install ./qwendive-beta_0.5.0_amd64.deb`。
- **macOS 14+ (Apple Silicon)**：详见 Releases 页面与 [macOS 客户端说明](macos/qt/README_zh.md)（支持通过 `scripts/build_beta_macos.sh` 构建独立 `.dmg`）。

### 🎫 公开定期体验码（本批有效期至 `2027-01-13`，有效期内不限量）

> 定期轮换更新，每码支持 4 台设备同时在线、3 路并发；若某个码当前在线已满，任换下方另一个即可：
>
> | 编号 | 公开体验码（复制粘贴到激活窗即可） | 有效期 | 额度 |
> | :--- | :--- | :---: | :---: |
> | `pub-01` | `qd-pub-bJJ3zRBIxBOXnNEP` | `2027-01-13` | 有效期内不限量 |
> | `pub-02` | `qd-pub-At-V8pXlY9vmaZre` | `2027-01-13` | 有效期内不限量 |
> | `pub-03` | `qd-pub-x_ZrSBxvtRUll4FR` | `2027-01-13` | 有效期内不限量 |
> | `pub-04` | `qd-pub-ZHlwkoC7_Sf-z65Y` | `2027-01-13` | 有效期内不限量 |
> | `pub-05` | `qd-pub-QQkUKOs_2Ucskeqk` | `2027-01-13` | 有效期内不限量 |

### ✉️ 续期申请与开源交流群

- **到期继续使用 / 申请个人专属体验码 / 合作反馈**：欢迎发送邮件至 **[yangguang.sun@outlook.com](mailto:yangguang.sun@outlook.com)**（建议标题注明 `[QwenDive 试用申请]`）；
- **开源试用交流 QQ 群：`1135886453`**（扫码或搜群号加入，群内也会定期更新体验码与新版动态）：

<p align="center"><img src="assets/qq-group-qr.jpg" width="240" alt="QwenDive 开源试用交流 QQ 群 1135886453"></p>

## [v0.5.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.5.0) 最新更新

- **多人托管网关与体验码准入系统**：新增 `server/access_control.py` 与 `server/beta_admin.py`（热加载 `invites.json`、单人独立体验码、有效期/每日额度/每分钟限流/并发设备与并行车道限制、支持「永久不限量」一键切换与秒级吊销）；升级 `server/gateway.py`（`v5.4.0`）支持最高 **32 并发会话**、**16 并发 VLM 公平调度信号量**、128 连接池、空闲超时自动回收（`4408`）、跨用户会话 ID 防冲突与视频通道归属强校验，以及 `/api/beta/verify`、`/api/admin/*` 管理接口。
- **零配置跨平台安装包与首次体验码引导**：新增 `client/beta_onboarding.py` 深色首次激活弹窗、只读安装目录自动回落 `~/.qwendive/.env`；新增单文件 Windows 安装向导 `QwenDive-Beta-Setup-Win64.exe`（免 UAC + 原生无黑窗 `QwenDive.exe` / `QwenDive配置中心.exe` + 系统卸载项）、Ubuntu `.deb` / `.tar.gz` 打包脚本 `scripts/build_beta_ubuntu.sh`、Apple Silicon macOS 独立 `.dmg` 打包脚本 `scripts/build_beta_macos.sh` 与三端云构建工作流模板 `scripts/ci/build-beta-installers.yml`。详见 [多人尝鲜托管与跨平台安装包指南](docs/MULTI_USER_BETA_zh.md)。

> 历史版本：[v0.4.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.4.0)（PyQt5 可视化配置中心、可插拔 ASR/VAD、服务端神经 TTS 与 macOS MLX/16:10 精度升级） · [v0.3.1](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.3.1)（另存为与长程可靠性加固、macOS 本地一体模式与 Ubuntu X11 客户端） · [v0.3.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.3.0)（零显卡云端 API、自适应红圈与视觉自检） · [v0.2.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.2.0)（8 路全双工与 Windows 语义接口）。

## 实测表现

项目测试中，Windows 笔记本 CPU 语音识别耗时 **80–240 ms**。双 48 GB RTX 4090 运行 Qwen4 时，预热后的 1080p 单步规划耗时 **550–1,100 ms**。两项均为分阶段耗时，端到端延迟还受网络和任务影响。

## 快速开始

两台机器分别克隆仓库，进入项目根目录，使用 Python 3.10–3.12。

```bash
git clone https://github.com/SSS-Sunshine/QwenDive.git
cd QwenDive
```

### Linux 服务端

单独安装支持 Qwen4 的 vLLM。启动脚本默认从 [Hugging Face](https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8) 加载权重，也可通过 `MODEL_PATH` 指定本地目录。

```bash
cp .env.example .env
# 在 .env 中为 QWENDIVE_TOKEN 设置强随机密钥
pip install -r requirements-server.txt
./server/scripts/serve_qwen4_vlm.sh 0,1 8145 2 32768
# 在另一个终端的项目根目录启动网关
./server/scripts/start_gateway.sh 8151 0.0.0.0
```

### Windows 10 / 11 · PowerShell

```powershell
Copy-Item .env.example .env
# 编辑 .env，替换 YOUR_SERVER_HOST 并填入相同的 QWENDIVE_TOKEN
pip install -r requirements-client.txt
winget install Gyan.FFmpeg
python scripts/download_models.py
.\client\start_qwendive.bat
```

单击托盘图标唤醒或休眠，右键调整监听与审批设置；**不想手改 `.env`**？直接双击 `.\client\open_settings.bat`（或在托盘右键 / 控制台点「⚙️ 可视化配置中心」），可视化选择阿里百炼/远端服务器预设、一键测试连接并自动校验写回 `.env`。`Esc` 清除标注或急停，鼠标移至屏幕左上角也可急停。

在 Windows 上录制演示时，右键托盘图标或悬浮球，勾选 **截图和录屏时显示千跃**。开启后，视觉模型也可能看到悬浮球、画笔标注、控制台和更新提示。此选项默认关闭，重启后保留选择。

### 零显卡快速上手 · 直连阿里百炼 / 云端 API（Windows 单机）

没有本地 GPU 服务器？在 `.env` 里直接配置阿里百炼（DashScope，如 `qwen3.8-flash`）或任意 OpenAI 兼容视觉 API，单机 30 秒即可跑通：

```powershell
copy .env.example .env
# 在 .env 中设置：
#   QWENDIVE_SERVER=ws://127.0.0.1:8151/ws/skydive-native
#   QWENDIVE_VLLM_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
#   QWENDIVE_VLLM_MODEL=qwen3.8-flash
#   QWENDIVE_API_KEY=sk-你的百炼APIKey
pip install -r requirements-client.txt -r requirements-server.txt
python scripts/download_models.py
.\server\scripts\start_gateway_win.bat   # 启动本机 0 显存网关
.\client\start_qwendive.bat              # 启动右下角托盘客户端
```

### 可插拔端侧 ASR / VAD 后端（`.env` 切换，零代码改动）

Windows 客户端语音前端不再写死 SenseVoice-Small int8 + Silero VAD，已抽象为可插拔后端层（issue #8），全程 `.env` 切换：

| `QWENDIVE_ASR_BACKEND` | 引擎 | 硬件 | 说明 |
|---|---|---|---|
| `sherpa`（默认） | SenseVoice-Small int8（sherpa-onnx） | CPU、零显存 | 单句 ~40-140 ms、纯离线；`TECH_HOMOPHONE_MAP` 同音字兜底降级为该后端私货 |
| `faster-whisper` | faster-whisper `large-v3`（默认） | CPU int8 或 GPU fp16 | `QWENDIVE_WHISPER_MODEL_DIR` 指本地快照，否则首次自动下载权重 |
| `qwen3-asr` | Qwen3-ASR-0.6B / 1.7B | GPU（bf16） | 中英混说与技术词最强；需隔离环境 `pip install -U qwen-asr` + 权重（HF/ModelScope，命令见 `scripts/download_models.py` 输出） |
| `cloud` | OpenAI 兼容 `/audio/transcriptions`（含 DashScope） | 无 | 复用 `QWENDIVE_API_KEY`，零显卡直接上高准确率 |
| `funasr` / `firered` | Fun-ASR-Nano / FireRedASR2 | — | 预留位：代码骨架 + 文档，权重未内置 |

```powershell
# 例：本地 GPU 跑 Qwen3-ASR
# .env:
#   QWENDIVE_ASR_BACKEND=qwen3-asr
#   QWENDIVE_QWEN3_ASR_MODEL_DIR=client/models/Qwen3-ASR-1.7B
#   QWENDIVE_QWEN3_ASR_DEVICE=cuda:0
python scripts/asr_backend_smoke.py --backend qwen3-asr --audio 某条样本.wav   # 用前先冒烟
```

VAD 同样解耦：`QWENDIVE_VAD_BACKEND=silero`（默认，280 ms 级低延迟，`QWENDIVE_VAD_THRESHOLD` / `QWENDIVE_VAD_MIN_SILENCE` 可调）或 `energy`（零依赖 RMS 兜底）。自适应声纹锁与 AED 门控对全部 ASR 后端通用。

### macOS 14+ · Apple Silicon（实验性）

```bash
cp .env.example .env
# 编辑 .env，替换 YOUR_SERVER_HOST 并填入相同的 QWENDIVE_TOKEN
pip install -r requirements-macos.txt
python scripts/download_models.py
bash macos/qt/build.sh --native-only
python -m client.qwendive_app
```

界面和语音流程与 Windows 版相同。首次使用先勾选「仅画圈指路」，再唤醒。权限、差异和打包方法见 [macOS 说明](macos/qt/README_zh.md)。

## 致谢

Qwen · vLLM · XGrammar · sherpa-onnx · SenseVoice · Silero VAD · 3D-Speaker · OpenAI Skydive · MiniSkydive · OpenSkydive · FlashCUA · Agent S2 · StructAgent

## Star History

<a href="https://star-history.com/#SSS-Sunshine/QwenDive&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date" />
   <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date" />
 </picture>
</a>
