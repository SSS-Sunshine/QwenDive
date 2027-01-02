"""Lightweight ZH / EN internationalization (i18n) store for QwenDive Desktop App.

Persists user selection under `QWENDIVE_LANG=zh|en` in `.env` and broadcasts live
changes to all open PyQt5 windows (Main Console, Beta Activation, Settings Center,
Floating Head-Unit, Update Toast, and System Tray Menu) with zero restart required.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

if __package__:
    from .env_config import DEFAULT_ENV_PATH, load_effective_settings, save_env_file
else:
    from env_config import DEFAULT_ENV_PATH, load_effective_settings, save_env_file

SUPPORTED_LANGS = ("zh", "en")

_CURRENT_LANG: str | None = None
_LISTENERS: list[Callable[[str], None]] = []


def normalize_lang(raw: str | None) -> str:
    s = (raw or "").strip().lower()
    if s.startswith(("zh", "cn")):
        return "zh"
    return "en"


def get_lang(env_path: Path | None = None) -> str:
    global _CURRENT_LANG
    if _CURRENT_LANG in SUPPORTED_LANGS:
        return _CURRENT_LANG
    env_val = os.environ.get("QWENDIVE_LANG", "").strip()
    if not env_val:
        try:
            vals = load_effective_settings(env_path or DEFAULT_ENV_PATH)
            env_val = vals.get("QWENDIVE_LANG", "")
        except Exception:
            env_val = ""
    _CURRENT_LANG = normalize_lang(env_val)
    return _CURRENT_LANG


def set_lang(lang: str, *, persist: bool = True, env_path: Path | None = None) -> str:
    global _CURRENT_LANG
    norm = normalize_lang(lang)
    _CURRENT_LANG = norm
    os.environ["QWENDIVE_LANG"] = norm
    if persist:
        try:
            save_env_file({"QWENDIVE_LANG": norm}, env_path=env_path or DEFAULT_ENV_PATH)
        except Exception:
            pass
    for cb in list(_LISTENERS):
        try:
            cb(norm)
        except Exception:
            pass
    return norm


def toggle_lang(*, persist: bool = True, env_path: Path | None = None) -> str:
    nxt = "en" if get_lang(env_path) == "zh" else "zh"
    return set_lang(nxt, persist=persist, env_path=env_path)


def subscribe_lang(callback: Callable[[str], None]) -> None:
    if callback not in _LISTENERS:
        _LISTENERS.append(callback)


def unsubscribe_lang(callback: Callable[[str], None]) -> None:
    try:
        _LISTENERS.remove(callback)
    except ValueError:
        pass


def reset_lang_cache() -> None:
    """Test helper to clear cached language state."""
    global _CURRENT_LANG
    _CURRENT_LANG = None


STRINGS: dict[str, tuple[str, str]] = {
    # Language toggle button label
    "lang.toggle": ("🌐 EN", "🌐 中文"),
    "lang.toggle_tip": ("Switch interface language to English", "切换界面语言为简体中文"),

    # Main Console Window (First Page!)
    "console.win_title": ("QwenDive (千跃) · 后台控制台", "QwenDive · Control Console"),
    "console.header": ("QwenDive (千跃) · 桌面助手", "QwenDive · Desktop Co-Pilot"),
    "console.badge_standby": ("● 待机中 (已关麦/已关屏)", "● Standby (Mic & Screen Off)"),
    "console.badge_active": ("● 已唤醒 (语音+屏幕在线)", "● Active (Voice & Vision Live)"),
    "console.btn_wake": ("🎙️ 唤醒 QwenDive", "🎙️ Wake QwenDive"),
    "console.btn_sleep": ("💤 休眠关麦", "💤 Sleep (Mute)"),
    "console.btn_tts_off": ("🔇 语音回复:关(默认)", "🔇 Voice Reply: Off"),
    "console.btn_tts_on": ("🔊 语音回复:开", "🔊 Voice Reply: On"),
    "console.btn_draw": ("✏️ 屏幕画笔 ({hk})", "✏️ Draw ({hk})"),
    "console.btn_center": ("🎯 居中", "🎯 Center"),
    "console.btn_settings": ("⚙️ 配置", "⚙️ Settings"),
    "console.btn_settings_tip": ("打开可视化配置中心（无需手动编辑 .env）", "Open Visual Settings Center (.env)"),
    "console.btn_quit": ("✕ 退出", "✕ Quit"),
    "console.sub_info": (
        "自动并发:{active}/{max}路 · {tts} · {mic} · 声纹:{vp} · 记忆:{mem}条",
        "Lanes:{active}/{max} · {tts} · {mic} · VP:{vp} · Mem:{mem}",
    ),
    "console.tts_on": ("语音播报:开", "TTS:On"),
    "console.tts_off": ("静音", "Muted"),
    "console.mic_headset": ("耳机模式", "Headset"),
    "console.mic_speaker": ("防回声", "EchoGuard"),
    "console.init_log": (
        "QwenDive (千跃) 已就绪（默认静音回复 · 默认最大 {max} 路并行对话 · 操作中可随时打断或继续说话）。",
        "QwenDive is ready (Muted reply by default · Up to {max} parallel lanes · Full-duplex barge-in enabled).",
    ),
    "console.mac_placeholder": (
        "唤醒后输入指令，按回车发送。可随时输入“停一下”或“不对，换成右边”。",
        "Wake QwenDive and type a command, then press Enter. Say or type 'stop' anytime.",
    ),
    "console.mac_text_only": ("仅文字输入（关麦）", "Text only (Mute mic)"),
    "console.mic_on_tip": ("麦克风已开 · 点击一键闭麦切换纯文本控制", "Mic ON · Click to mute mic (Text-only mode)"),
    "console.mic_off_tip": ("已闭麦（纯文本控制模式）· 点击重新开麦", "Mic Muted (Text-only mode) · Click to unmute"),
    "console.status_text_only": ("🔇 纯文本控制模式（已闭麦）", "🔇 Text-only mode (Mic muted)"),
    "console.model_tip": ("切换视觉大模型（实时生效，无需重启）", "Switch Vision Model (live, no restart)"),
    "console.model_menu_title": ("选择云端模型：", "Select Model:"),
    "console.cont_tip_off": ("持续模式：关闭（点击开启后不限步数，直到手动停止）", "Continuous Mode: OFF (click for unlimited autonomous steps until stopped)"),
    "console.cont_tip_on": ("持续模式：已开启（不限步数，点击关闭）", "Continuous Mode: ON (unlimited steps — click to turn off)"),
    "console.cont_log_on": ("♾️ 持续模式已开启：不限步数，直到你手动停止。", "♾️ Continuous mode ON: unlimited steps until manually stopped."),
    "console.cont_log_off": ("⏹️ 持续模式已关闭。", "⏹️ Continuous mode OFF."),
    "console.cont_cap_on": ("♾️ 持续模式：开", "♾️ Continuous: ON"),
    "console.cont_cap_off": ("持续模式：关", "Continuous: OFF"),
    "console.mac_guide": ("仅画圈指路", "Annotate only"),
    "console.mac_strict": ("每步确认", "Confirm every step"),
    "console.bar_session": ("桌面实时协作", "Desktop Co-Pilot"),
    "console.bar_standby": ("待机", "Standby"),
    "console.bar_active": ("在线", "Live"),
    "console.bar_admin": ("管理员", "Admin"),
    "console.bar_elevate": ("管理员重启", "Run as Admin"),
    "console.bar_lanes": ("{active}/{max} 并发", "{active}/{max} Lanes"),
    "console.nav_controls": ("快捷操作", "Actions"),
    "console.nav_session": ("会话状态", "Session"),
    "console.btn_clear_ink": ("🧹 清除屏幕标注", "🧹 Clear Drawings"),
    "console.btn_clear_log": ("清空", "Clear"),
    "console.btn_annotate_off": ("⭕ 仅画圈指路", "⭕ Annotate Only"),
    "console.btn_annotate_on": ("🎯 切回实控模式", "🎯 Back to Control"),
    "console.status_pill_standby": ("∞ 休眠待机中 · 已关麦 / 已关屏", "∞ Standby · Mic & Screen Off"),
    "console.status_pill_active": ("● 正在聆听 · 语音与屏幕实时在线", "● Listening · Voice & Vision Live"),
    "console.composer_ph": ("发送指令以唤醒或操控 QwenDive…", "Send a message to wake or control QwenDive…"),
    "console.safety_smart": ("+ 智能确认", "+ Smart Confirm"),
    "console.safety_strict": ("+ 每步确认", "+ Confirm Steps"),
    "console.safety_auto": ("+ 完全访问", "+ Full Access"),
    "console.sidebar_tip": ("展开 / 收起左侧边栏", "Toggle sidebar"),
    "console.win_min": ("最小化", "Minimize"),
    "console.win_max": ("最大化 / 还原", "Maximize / Restore"),
    "console.win_close": ("最小化到系统托盘", "Hide to system tray"),

    # Floating Head-Unit & Approval & Update Banner
    "head.listening": ("聆听中", "Listening"),
    "head.approval_title": ("确认执行？", "Confirm action?"),
    "head.approve": ("批准", "Approve"),
    "head.reject": ("拒绝", "Reject"),
    "upd.win_title": ("QwenDive 更新就绪", "QwenDive Update Ready"),
    "upd.ready_short": ("新版本已就绪", "Update ready"),
    "upd.ready_ver": ("v{ver} 已下载", "v{ver} ready"),
    "upd.banner_ver": ("✨ QwenDive v{ver} 已自动下载完成", "✨ QwenDive v{ver} downloaded & ready"),
    "upd.btn_now": ("⬆️ 立即更新", "⬆️ Update Now"),
    "upd.btn_head": ("⬆️ 点击更新", "⬆️ Update"),
    "upd.btn_launching": ("⏳ 正在启动更新…", "⏳ Launching…"),
    "upd.btn_later": ("稍后", "Later"),
    "upd.tray_act": ("⬆️ 立即更新到 v{ver}（已下载就绪）", "⬆️ Update to v{ver} (Ready)"),
    "upd.launching_log": ("正在后台启动安装包，完成后将自动重启 QwenDive…", "Launching installer in background; QwenDive will restart automatically…"),

    # System Tray Menu
    "tray.tip_standby": ("QwenDive (千跃) · 待机中 (默认不说话 · 左键点击唤醒)", "QwenDive · Standby (Click to Wake)"),
    "tray.tip_active": ("QwenDive (千跃) · 语音操控中 (左键点击休眠关麦)", "QwenDive · Active (Click to Sleep)"),
    "tray.wake": ("🎙️ 唤醒 QwenDive (开启语音与画面)", "🎙️ Wake QwenDive (Start Voice && Vision)"),
    "tray.sleep": ("💤 休眠回托盘 (关闭麦克风与录屏)", "💤 Sleep to Tray (Stop Mic && Screen)"),
    "tray.draw": ("✏️ 屏幕画笔圈选 ({hk})", "✏️ Screen Draw Mode ({hk})"),
    "tray.recenter": ("🎯 悬浮球回顶部居中", "🎯 Recenter Floating Orb"),
    "tray.console": ("📊 打开后台控制台", "📊 Open Control Console"),
    "tray.capture_ui": ("截图和录屏时显示千跃", "Show QwenDive in screenshots and recordings"),
    "tray.capture_warning": (
        "悬浮球、画笔标注、控制台和更新提示可能出现在截图和录屏中，视觉模型也可能看到这些内容。要开启吗？",
        "The orb, annotations, console and update banner may appear in captures and be visible to the vision model. Enable this?",
    ),
    "tray.settings": ("⚙️ 可视化配置中心 (.env)…", "⚙️ Visual Settings Center (.env)…"),
    "tray.feedback": ("本机反馈记录…", "Local Feedback Log…"),
    "tray.tts_off": ("🔇 语音播报：已关闭(默认不说话 · 点此开启)", "🔇 Voice Reply: Off (Click to Enable)"),
    "tray.tts_on": ("🔊 语音播报：已开启 (点此切回静音)", "🔊 Voice Reply: On (Click to Mute)"),
    "tray.duplex_on": ("🎧 耳机模式：已开启(播报时免锁麦)", "🎧 Headset Mode: On (Always Listen)"),
    "tray.duplex_off": ("🎧 耳机模式：已关闭(防扬声器回声)", "🎧 Headset Mode: Off (Speaker Echo Guard)"),
    "tray.lanes": ("🔀 自动并发上限：{n} 路 (自动按需扩容)", "🔀 Max Parallel Lanes: {n} (Auto-Scale)"),
    "tray.listen_smart": ("🧠 触发模式：智能辨别 (点此切换)", "🧠 Listen Mode: Smart Addressee"),
    "tray.listen_wake": ("🔔 触发模式：唤醒词模式 (需喊 QwenDive/千跃)", "🔔 Listen Mode: Wake Word"),
    "tray.listen_always": ("⚡ 触发模式：自由全听 (每句都执行)", "⚡ Listen Mode: Always Execute"),
    "tray.vp": ("🔐 自适应声纹：{status}", "🔐 Adaptive Voiceprint: {status}"),
    "tray.vp_reset": ("🔄 重置自适应声纹", "🔄 Reset Adaptive Voiceprint"),
    "tray.ann_off": ("⭕ 仅画圈指路 (不碰鼠标)", "⭕ Annotate Only (No Mouse)"),
    "tray.ann_on": ("🎯 切回实控电脑", "🎯 Back to Full Control"),
    "tray.intro_on": ("💬 画面介绍弹窗：已开启(点此关闭)", "💬 Screen Intro Cards: On (Click to Hide)"),
    "tray.intro_off": ("💬 画面介绍弹窗：已关闭(不主动弹大框 · 点此开启)", "💬 Screen Intro Cards: Off (Click to Show)"),
    "tray.dev_on": ("🧪 开发者选项(落盘原图原声)：已开启", "🧪 Developer Diagnostics (Media): On"),
    "tray.dev_off": ("🧪 开发者选项(落盘原图原声)：已关闭", "🧪 Developer Diagnostics (Media): Off"),
    "tray.admin_on": ("🛡️ 权限：管理员模式（可控制管理员窗口）", "🛡️ Privilege: Administrator"),
    "tray.admin_relaunch": ("🛡️ 以管理员身份重启（控制管理员/游戏平台窗口）", "🛡️ Restart as Administrator"),
    "tray.quit": ("✕ 退出 QwenDive", "✕ Quit QwenDive"),

    # Beta Onboarding First Page
    "onboard.win_title": ("QwenDive (千跃) · 尝鲜体验激活", "QwenDive · Beta Activation"),
    "onboard.title": ("✨ 欢迎体验 QwenDive (千跃) 内测版", "✨ Welcome to QwenDive Beta"),
    "onboard.sub": (
        "粘贴管理员发给你的专属体验码即可直接开始语音与屏幕协作，无需配置环境。",
        "Paste your beta invite code to start full-duplex voice & screen control — zero setup required.",
    ),
    "onboard.checking": ("正在检测体验服务器连通状态…", "Checking hosted gateway connectivity…"),
    "onboard.code_lbl": ("专属体验码（Invite Code）：", "Beta Invite Code:"),
    "onboard.code_ph": ("例如：qd-beta-xxxxxxxxxxxx", "e.g. qd-beta-xxxxxxxxxxxx"),
    "onboard.tips": (
        "• 默认托盘待机（不录音不录屏），点击「唤醒 QwenDive」即可直接语音或打字操控电脑；按 Esc 或鼠标甩到左上角随时急停。",
        "• Starts in standby (mic & screen off). Click 'Wake QwenDive' for direct voice & keyboard control; press Esc anytime to stop.",
    ),
    "onboard.btn_adv": ("⚙️ 高级配置", "⚙️ Advanced Settings"),
    "onboard.btn_adv_tip": ("自行配置阿里百炼 API Key 或更换服务器地址", "Configure DashScope / OpenAI API Key or custom server"),
    "onboard.btn_cancel": ("稍后再说", "Later"),
    "onboard.btn_start": ("🚀 验证并开始体验", "🚀 Verify && Start"),
    "onboard.err_empty": ("❌ 请先粘贴管理员发给你的体验码。", "❌ Please paste your invite code first."),
    "onboard.verifying": ("⏳ 正在核验体验码，请稍候…", "⏳ Verifying invite code…"),

    # Settings Dialog
    "set.win_title": ("QwenDive (千跃) · 可视化配置中心", "QwenDive · Visual Settings Center"),
    "set.title": ("⚙️ QwenDive 可视化配置中心", "⚙️ QwenDive Visual Settings Center"),
    "set.sub": (
        "配置文件：{path}（保存前自动校验格式，保留原有注释与其他自定义项）",
        "Config file: {path} (validated before save; comments & custom keys preserved)",
    ),
    "set.tab_conn": ("🔌 连接与模型（常用）", "🔌 Connection && Model"),
    "set.tab_adv": ("⚡ 推理与高级参数", "⚡ Reasoning && Advanced"),
    "set.banner_ready_t": ("就绪：选择上方模式并填写参数后，可先点「测试连接」再保存。", "Ready: pick a preset, fill parameters, and click 'Test Connection' or 'Save'."),
    "set.banner_ready_d": ("提示：修改网关/模型配置保存后，若本机网关正在运行请重启网关使其加载新参数。", "Tip: restart the local gateway after changing server/model keys."),
    "set.btn_probe": ("🔍 测试连接", "🔍 Test Connection"),
    "set.btn_reload": ("↺ 重新读取 .env", "↺ Reload .env"),
    "set.btn_reset": ("🧹 恢复默认设置", "🧹 Restore Defaults"),
    "set.btn_cancel": ("关闭", "Close"),
    "set.btn_save": ("💾 校验并保存", "💾 Validate && Save"),
    "set.reset_banner_t": ("已恢复默认参数（尚未写入 .env）", "Defaults restored in form (not saved yet)"),
    "set.reset_banner_d": (
        "已保留当前托管网关地址与体验码（防止误清断连），其余模型/思考/ASR/防断句/并发与诊断项均已恢复推荐默认值；点击「校验并保存」即可生效。",
        "Kept your active remote gateway URL & invite code so you stay connected; all other model, reasoning, ASR, coalescing, lane & diagnostic options are reset. Click 'Validate & Save' to apply.",
    ),
    "set.reset_banner_d_all": (
        "全部配置项已恢复出厂默认值；点击「校验并保存」即可写入 .env。",
        "All fields have been restored to factory defaults; click 'Validate & Save' to write .env.",
    ),
    "set.grp_preset": ("1. 一键选择使用模式（自动填充推荐模板）", "1. Quick Mode Preset"),
    "set.preset_dash": ("☁️ 阿里百炼（零显卡）\nqwen3.8-flash / vl-plus", "☁️ DashScope Cloud (0 GPU)\nqwen3.8-flash / vl-plus"),
    "set.preset_openai": ("🌐 OpenAI 兼容 API\n自定义云端视觉接口", "🌐 OpenAI-Compatible API\nCustom Vision Endpoint"),
    "set.preset_remote": ("🖥️ 远端 GPU 服务器\n自建 vLLM · Qwen4", "🖥️ Remote GPU Server\nSelf-Hosted vLLM · Qwen4"),
    "set.grp_gw": ("2. 客户端与网关连接", "2. Client && Gateway Connection"),
    "set.lbl_server": ("网关地址：", "Gateway URL:"),
    "set.lbl_token": ("共享密钥：", "Access Token:"),
    "set.btn_gen_tok": ("🎲 随机生成", "🎲 Generate"),
    "set.grp_llm": ("3. 视觉大模型后端（本地 vLLM 或云端 API）", "3. Vision Model Backend (Local vLLM or Cloud API)"),
    "set.lbl_vlm_url": ("模型接口 URL：", "Model API URL:"),
    "set.lbl_model": ("模型名称：", "Model Name:"),
    "set.lbl_api_key": ("云端 API Key：", "API Key:"),
    "set.lbl_api_style": ("API 协议方言：", "API Dialect:"),
    "set.grp_think": ("1. 规划思考档位与可靠性", "1. Reasoning Effort && Self-Verify"),
    "set.lbl_effort": ("推理思考档位：", "Reasoning Effort:"),
    "set.lbl_complex": ("auto 升档目标：", "Auto Complex Target:"),
    "set.lbl_think_tok": ("思考输出上限：", "Thinking Token Cap:"),
    "set.chk_sv": ("开启操作后视觉自我验证（点偏或未生效时自动纠偏 1 次）", "Enable post-action visual self-verification (1 auto-retry on miss)"),
    "set.grp_perf": ("2. 并发性能与端侧语音模型目录", "2. Concurrency && Edge Speech Models"),
    "set.lbl_lanes": ("最大并发通道：", "Max Parallel Lanes:"),
    "set.lanes_suffix": (" 路并行", " lanes"),
    "set.chk_cpu_gw": ("0 显存 CPU 网关模式（语音识别与声纹全部留在端侧 CPU，推荐开启）", "0-VRAM CPU Gateway Mode (Edge ASR && Voiceprint on CPU)"),
    "set.lbl_mdir": ("端侧模型目录：", "Edge Models Dir:"),
    "set.btn_browse": ("📂 浏览…", "📂 Browse…"),
    "set.btn_default": ("默认", "Default"),
    "set.grp_asr": ("3. 语音识别引擎（ASR）与换气防断句", "3. Speech Recognition Engine (ASR) && Pause Coalescing"),
    "set.lbl_asr_engine": ("识别引擎：", "ASR Engine:"),
    "set.lbl_asr_url": ("云端 ASR URL：", "Cloud ASR URL:"),
    "set.lbl_asr_model": ("云端 ASR 模型：", "Cloud ASR Model:"),
    "set.lbl_asr_key": ("云端 ASR Key：", "Cloud ASR Key:"),
    "set.asr_key_ph": ("留空自动复用上方云端 API Key（内测用户可单独填百炼/OpenAI Key）", "Optional: blank reuses VLM API Key (beta users can paste DashScope/OpenAI key)"),
    "set.lbl_whisper_model": ("Whisper 模型：", "Whisper Model:"),
    "set.lbl_coalesce": ("换气防断句窗口：", "Clause Coalesce:"),
    "set.coalesce_suffix": (" ms（0=关闭）", " ms (0=Off)"),
    "set.asr_hint": (
        "默认本地 SenseVoice 零延迟离线；切「cloud」可使用百炼 qwen3-asr-flash 或 OpenAI Whisper 显著提升中英混说准确度，断网自动回退本地。",
        "Default offline SenseVoice runs locally on CPU. Switch to 'cloud' (DashScope qwen3-asr-flash / OpenAI Whisper) for top Zh/En code-switching; falls back locally on error.",
    ),
    "set.grp_dev": ("4. 界面弹窗与自动更新", "4. Intro Cards && Auto-Update"),
    "set.chk_dev": ("开启开发者选项（默认开启，允许收集体验诊断信息）", "Enable Developer Mode (default ON for diagnostics)"),
    "set.chk_media": ("落盘原始截图与原始语音到服务端监控（用于定位点错与语音误识，默认开启）", "Upload diagnostic screenshots && audio to server monitor (default ON)"),
    "set.chk_intro": ("允许主动弹出界面介绍大卡片（默认关闭，仅在明确要求「讲解/介绍界面」时弹出）", "Allow unsolicited screen intro cards (default OFF)"),
    "set.chk_upd": ("开启自动检测更新（启动时及每 1 分钟检查新版本并自动后台下载，等待点击更新）", "Enable auto-update checks every 60s (download in background, click to apply)"),
    "set.btn_check_upd": ("🔄 检查更新", "🔄 Check for Updates"),
    "set.btn_install_upd": ("⬆️ 立即安装 v{ver}", "⬆️ Install v{ver}"),
    "set.upd_cur": ("当前版本：v{ver}", "Current version: v{ver}"),
    "set.upd_checking": ("⏳ 正在检查最新版本…", "⏳ Checking for updates…"),
    "set.upd_latest": ("✅ 已是最新版本（v{ver}）", "✅ You are up to date (v{ver})"),
    "set.upd_downloading": ("⬆️ 发现新版本 v{ver}，正在后台下载安装包…", "⬆️ Found v{ver}, downloading installer…"),
    "set.upd_ready": ("✨ 新版本 v{ver} 已下载就绪，点击右侧按钮立即升级！", "✨ v{ver} is downloaded and ready — click to install!"),
    "set.upd_err": ("⚠️ 检查/下载更新失败：{err}", "⚠️ Update check failed: {err}"),
    "approval.prefix": ("⚠️ 资金/敏感确认：", "⚠️ Confirm Action: "),
    "approval.btn_ok": ("确认继续", "Confirm"),
    "approval.btn_cancel": ("取消", "Cancel"),

    # Tray updates and the orb's right-click menu
    "tray.model": ("🧠 模型：{model} → 切换", "🧠 Model: {model} → Switch"),
    "ctx.update": ("⬆️ 立即更新到 v{ver}（已下载就绪）", "⬆️ Update to v{ver} Now (Downloaded)"),
    "ctx.tts_on": ("🔊 关闭语音播报(切回静音)", "🔊 Mute Voice Reply"),
    "ctx.tts_off": ("🔇 开启语音播报(默认静音)", "🔇 Enable Voice Reply (Muted by Default)"),
    "ctx.duplex_on": ("🎧 关闭耳机模式", "🎧 Disable Headset Mode"),
    "ctx.duplex_off": ("🎧 开启耳机模式(边听边问)", "🎧 Enable Headset Mode (Always Listen)"),
    "ctx.lanes": ("🔀 自动并发上限：{n} 路 → 调整(8/6/4/2)", "🔀 Max Parallel Lanes: {n} → Cycle (8/6/4/2)"),
    "ctx.listen_smart": ("🧠 触发：智能辨别 → 切唤醒词", "🧠 Listen: Smart Addressee → Wake Word"),
    "ctx.listen_wake": ("🔔 触发：唤醒词 → 切自由全听", "🔔 Listen: Wake Word → Always Execute"),
    "ctx.listen_always": ("⚡ 触发：自由全听 → 切智能辨别", "⚡ Listen: Always Execute → Smart Addressee"),
    "ctx.vp": ("🔐 自适应声纹({status}) · 点击开关", "🔐 Adaptive Voiceprint ({status}) · Toggle"),
    "ctx.intro_on": ("💬 关闭画面介绍弹窗", "💬 Disable Screen Intro Cards"),
    "ctx.intro_off": ("💬 开启画面介绍弹窗(默认关)", "💬 Enable Screen Intro Cards (Off by Default)"),
    "vp.paused": ("已暂停", "Paused"),
    "vp.locked": ("自适应已锁定({n}样本)", "Locked ({n} samples)"),
    "vp.learning": ("自动学习中({n}/2)", "Learning ({n}/2)"),
    "log.woke": ("已唤醒 QwenDive：端侧 SenseVoice + 2-GPU Qwen4 大脑就绪。", "QwenDive is awake: on-device speech and vision are ready."),
    "log.slept": ("已休眠回右下角托盘：麦克风句柄已关闭，录屏已停止。", "Asleep in the tray: microphone closed and screen capture stopped."),
    "log.duplex_on": ("🎧 已开启耳机模式：播报期间保持正常音量收音，可边听边问触发多路并行！", "🎧 Headset mode on: the microphone stays open during playback."),
    "log.duplex_off": ("🛡️ 已切回扬声器防回声模式（播报期间需提高音量打断）。", "🛡️ Speaker echo guard on: speak louder to interrupt playback."),
    "log.lanes_changed": ("🔀 已调整并发上限 -> {n} 路（默认自动按需扩容）", "🔀 Max parallel lanes set to {n} (scales on demand)."),
    "log.model_changed": ("🧠 已切换视觉模型：{model}", "🧠 Vision model: {model}"),
    "head.lanes_cap": ("⚡ 自动并发上限: {n} 路", "⚡ Max parallel lanes: {n}"),
}


def tr(key: str, **kwargs: Any) -> str:
    pair = STRINGS.get(key)
    if pair is None:
        return key
    lang = get_lang()
    text = pair[1] if lang == "en" else pair[0]
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text
