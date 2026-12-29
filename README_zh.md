<h1 align="center"><img src="assets/hero.svg" width="100%" alt="QwenDive · 千跃"></h1>

<p align="center">
  <a href="https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8"><img src="assets/model-weights.svg" height="24" alt="Hugging Face · Qwen4-35B-A3B-FP8"></a>
  <a href="https://www.bilibili.com/video/BV19vSJz9ERh"><img src="assets/bilibili.svg" height="24" alt="哔哩哔哩测试视频"></a>
  <a href="README.md"><img src="assets/lang-en.svg" height="24" alt="English"></a>
  <img src="assets/lang-zh-active.svg" height="24" alt="简体中文">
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

**数据边界**　默认托盘休眠。唤醒后，麦克风音频留在本机，屏幕画面会传到你的网关。需要模型处理的请求还会发送转写文本、窗口和控件信息、声纹分数及近期操作摘要。

[查看讲解卡片](assets/callout_preview.png) · [架构与实测数据](docs/ARCHITECTURE.md) · [多路并发全双工架构](docs/FULL_DUPLEX.md) · [连续键鼠与拖拽协议](docs/INPUT.md) · [MIT 许可](LICENSE)

## [v0.3.1](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.3.1) 最新更新

- **长程与「另存为」复杂任务全链路可靠性修复（响应 Issue #7）**：
  - **标准系统对话框 UIA 优先定位**：`client/uia_inspector.py` 新增 `TreeItem`（`50024`，如左侧栏「桌面」）与 `SplitBtn`（`50031`），并在文件列表过长时优先保留对话框核心按钮与输入框；`click_text` 与 `desktop_policy` 统一支持 Win32 加速键归一化（`保存(S)` ↔ `保存(&S)` ↔ `保存`），且 OCR 未命中时改为可恢复重试而非直接中止整轮任务。
  - **高危状态切换后强制再观察**：`bind_actions` 在 `Ctrl+S` / `Ctrl+Shift+S` / `Alt+F4` / `Delete` / `window_op(close)` 后强制截断批次并要求刷新画面，配合全新 `[WIN_SKILL:EDITOR]` 与 `[WIN_SKILL:FILE_DIALOG]` 技能卡，避免记事本恢复旧标签页时静默覆盖已有文件。
  - **确定性文件落盘核验 + 保存框路径展开**：新增只读 `system_op(check_file)` 并在保存类任务 `done=True` 时自动核验真实磁盘落盘（未落盘直接拦截纠偏）；保存框内输入的 `%USERPROFILE%` / `%DESKTOP%` / `~/Desktop` 自动展开为真实桌面绝对路径。
  - **可配置推理思考档位**：通过 `.env` 支持 `QWENDIVE_REASONING_EFFORT=none|auto|low|medium|high`、`QWENDIVE_COMPLEX_REASONING_EFFORT` 与 `QWENDIVE_THINKING_MAX_TOKENS`（`auto` 模式下简单指令保持极速，复杂保存/纠偏步自动升档）。
  - **真机回归验证**：在默认极速 `none` 模式下完成 Issue #7 同款 Windows 11 记事本另存为桌面端到端实测（首动作 `2.40s`、零旧文件覆盖、UIA 直击 `保存(S)`、真实文件核验落盘）。
- **三端生态拓展（PR #4 & PR #9）**：合并 macOS Apple Silicon 本地模型一体模式（`--local` 拉起本机 `llama.cpp` + 网关，见 [`macos/qt/README_zh.md`](macos/qt/README_zh.md)）以及 Ubuntu X11 桌面客户端适配（`client/linux_x11.py`、AT-SPI2、`bwrap` 子任务隔离与 `client/start_qwendive_ubuntu.sh`）。**全仓 207 项自动化测试通过。**

> 历史版本：[v0.3.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.3.0)（零显卡阿里百炼/OpenAI 云端 API、自适应目标框红圈与动作后视觉自检） · [v0.2.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.2.0)（自动 8 路全双工与 Windows 专家级语义接口）。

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
