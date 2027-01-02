package com.qwendive.mobile

import android.content.Context

/**
 * Persistent preferences & English-default bilingual (EN / ZH) string store for QwenDive Mobile.
 */
object AppConfig {
    private const val PREF_NAME = "qwendive_mobile_prefs"
    private const val KEY_SERVER = "server_url"
    private const val KEY_TOKEN = "invite_token"
    private const val KEY_LANG = "lang"
    private const val KEY_TRUST_SELF_SIGNED = "trust_self_signed"
    private const val KEY_TTS_ENABLED = "tts_enabled"
    private const val KEY_MODEL = "selected_model"
    private const val KEY_AVAILABLE_MODELS = "available_models"
    private const val KEY_SAFETY_MODE = "safety_mode"
    private const val KEY_ANNOTATE_ONLY = "annotate_only"

    const val DEFAULT_MODEL = "Muse-Glimmer-1.5-30B-FP8"
    val BUILTIN_MODELS: List<String> = listOf("Muse-Glimmer-1.5-30B-FP8", "Qwen4-35B-A3B-FP8", "SkyCUA-27B")
    const val DEFAULT_SERVER_URL = "wss://YOUR_SERVER_HOST:8151/ws/skydive-native"

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE)

    fun builtInServerUrl(): String {
        val raw = BuildConfig.DEFAULT_SERVER_URL.trim()
        return if (raw.isEmpty()) "" else normalizeServerUrl(raw)
    }

    fun builtInToken(): String = BuildConfig.DEFAULT_TOKEN.trim()

    fun builtInCertSha256(): String = normalizeCertSha256(BuildConfig.DEFAULT_CERT_SHA256)

    fun normalizeCertSha256(raw: String): String {
        val cleaned = raw.trim().lowercase()
            .removePrefix("sha256:")
            .removePrefix("sha-256:")
            .replace(Regex("[\\s:_-]+"), "")
        return if (cleaned.length == 64 && cleaned.all { it in '0'..'9' || it in 'a'..'f' }) cleaned else ""
    }

    fun hasBuiltInServer(): Boolean = builtInServerUrl().isNotEmpty()

    fun hasBuiltInToken(): Boolean = builtInToken().isNotEmpty()

    fun getServerUrl(ctx: Context): String {
        val baked = builtInServerUrl()
        if (baked.isNotEmpty()) return baked
        val saved = (prefs(ctx).getString(KEY_SERVER, "") ?: "").trim()
        if (saved.isEmpty() || saved.equals(DEFAULT_SERVER_URL, ignoreCase = true)) {
            return DEFAULT_SERVER_URL
        }
        return normalizeServerUrl(saved)
    }

    fun isUsingCustomServer(ctx: Context): Boolean {
        val saved = (prefs(ctx).getString(KEY_SERVER, "") ?: "").trim()
        if (saved.isEmpty() || saved.equals(DEFAULT_SERVER_URL, ignoreCase = true)) return false
        val baked = builtInServerUrl()
        return baked.isEmpty() || !normalizeServerUrl(saved).equals(baked, ignoreCase = true)
    }

    fun setServerUrl(ctx: Context, url: String) {
        val trimmed = url.trim()
        val baked = builtInServerUrl()
        if (trimmed.isEmpty() || (baked.isNotEmpty() && normalizeServerUrl(trimmed).equals(baked, ignoreCase = true))) {
            prefs(ctx).edit().remove(KEY_SERVER).apply()
        } else {
            prefs(ctx).edit().putString(KEY_SERVER, normalizeServerUrl(trimmed)).apply()
        }
    }

    fun getToken(ctx: Context): String {
        val saved = (prefs(ctx).getString(KEY_TOKEN, "") ?: "").trim()
        return saved.ifEmpty { builtInToken() }
    }

    fun setToken(ctx: Context, token: String) {
        val trimmed = token.trim()
        if (trimmed.isEmpty() && hasBuiltInToken()) {
            prefs(ctx).edit().remove(KEY_TOKEN).apply()
        } else {
            prefs(ctx).edit().putString(KEY_TOKEN, trimmed).apply()
        }
    }

    fun getLang(ctx: Context): String {
        val raw = (prefs(ctx).getString(KEY_LANG, "en") ?: "en").trim().lowercase()
        return if (raw.startsWith("zh")) "zh" else "en"
    }

    fun toggleLang(ctx: Context): String {
        val next = if (getLang(ctx) == "en") "zh" else "en"
        prefs(ctx).edit().putString(KEY_LANG, next).apply()
        return next
    }

    fun isTrustSelfSigned(ctx: Context): Boolean = prefs(ctx).getBoolean(KEY_TRUST_SELF_SIGNED, true)

    fun setTrustSelfSigned(ctx: Context, enabled: Boolean) {
        prefs(ctx).edit().putBoolean(KEY_TRUST_SELF_SIGNED, enabled).apply()
    }

    fun isTtsEnabled(ctx: Context): Boolean = prefs(ctx).getBoolean(KEY_TTS_ENABLED, false)

    fun setTtsEnabled(ctx: Context, enabled: Boolean) {
        prefs(ctx).edit().putBoolean(KEY_TTS_ENABLED, enabled).apply()
    }

    fun getSelectedModel(ctx: Context): String {
        return (prefs(ctx).getString(KEY_MODEL, DEFAULT_MODEL) ?: DEFAULT_MODEL).trim().ifEmpty { DEFAULT_MODEL }
    }

    fun setSelectedModel(ctx: Context, model: String) {
        val m = model.trim().ifEmpty { DEFAULT_MODEL }
        prefs(ctx).edit().putString(KEY_MODEL, m).apply()
    }

    fun getAvailableModels(ctx: Context): List<String> {
        val raw = (prefs(ctx).getString(KEY_AVAILABLE_MODELS, "") ?: "").trim()
        if (raw.isEmpty()) return BUILTIN_MODELS
        val parsed = raw.split("|").map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        return if (parsed.isNotEmpty()) parsed else BUILTIN_MODELS
    }

    fun setAvailableModels(ctx: Context, models: List<String>) {
        val cleaned = models.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (cleaned.isNotEmpty()) {
            prefs(ctx).edit().putString(KEY_AVAILABLE_MODELS, cleaned.joinToString("|")).apply()
        }
    }

    fun getSafetyMode(ctx: Context): String = "auto"

    fun isAnnotateOnly(ctx: Context): Boolean = false

    fun normalizeServerUrl(raw: String): String {
        val s = raw.trim()
        if (s.isEmpty()) return DEFAULT_SERVER_URL
        return if ((s.startsWith("ws://", true) || s.startsWith("wss://", true)) &&
            !s.substringAfter("://").contains("/")
        ) {
            "$s/ws/skydive-native"
        } else {
            s
        }
    }

    fun buildHttpApiUrl(wsUrl: String, path: String): String {
        val norm = normalizeServerUrl(wsUrl)
        val httpScheme = if (norm.startsWith("wss://", true)) "https://" else "http://"
        val hostPart = norm.substringAfter("://").substringBefore("/")
        return "$httpScheme$hostPart$path"
    }
}

object I18n {
    private val strings: Map<String, Pair<String, String>> = mapOf(
        // key to Pair(English, Chinese)
        "lang.toggle" to Pair("🌐 中文", "🌐 EN"),
        "title" to Pair("QwenDive", "QwenDive"),
        "bar.brand" to Pair("QwenDive", "QwenDive"),
        "subtitle" to Pair(
            "Voice & Screen Co-Pilot",
            "语音与屏幕助手"
        ),
        "bar.standby" to Pair("Standby", "待机"),
        "bar.live" to Pair("Live", "在线"),
        "bar.setup" to Pair("Setup", "配置"),
        "status.standby" to Pair("Standby", "休眠待机中"),
        "status.live" to Pair("● Listening", "● 聆听中"),
        "grp.conn" to Pair("1. Beta Trial & Connection", "1. 体验码与连接状态"),
        "hosted.ready" to Pair("☁ Hosted Beta Gateway · Auto-configured", "☁ 官方托管网关 · 已自动配置（免填地址）"),
        "hosted.custom" to Pair("⚙ Using custom self-hosted gateway", "⚙ 当前使用自定义自建网关"),
        "token.prefilled" to Pair("Trial code pre-filled — ready to use (editable)", "体验码已自动填好，可直接开用（也可替换为个人码）"),
        "adv.show" to Pair("▸ Advanced: Custom Server", "▸ 高级：自建服务器地址"),
        "adv.hide" to Pair("▾ Advanced: Custom Server", "▾ 高级：自建服务器地址"),
        "lbl.server" to Pair("Custom Gateway WebSocket URL (optional)", "自定义网关 WebSocket 地址（可选）"),
        "lbl.token" to Pair("Invite Code / Access Token", "专属体验码 / 访问密钥"),
        "chk.tls" to Pair("Accept self-signed HTTPS/WSS certificate", "信任自签名 HTTPS/WSS 证书"),
        "chk.tts" to Pair("Voice Reply (Muted by default)", "开启语音播报（默认静音）"),
        "lbl.model" to Pair("Vision Model (Default: Muse-Glimmer-1.5-30B-FP8)", "视觉大模型（默认 Muse-Glimmer-1.5-30B-FP8）"),
        "perm.banner" to Pair("⚙ Tap to enable system toggles (%d/3)", "⚙ 点此开启系统开关（%d/3）"),
        "btn.verify" to Pair("🔍 Verify Code", "🔍 验证体验码"),
        "btn.save" to Pair("💾 Save", "💾 保存配置"),
        "btn.check_upd" to Pair("🔄 Check for Updates", "🔄 检查更新"),
        "upd.checking" to Pair("⏳ Checking for updates…", "⏳ 正在检查更新…"),
        "upd.latest" to Pair("✅ Up to date (v%s)", "✅ 已是最新版本（v%s）"),
        "msg.saved" to Pair("✅ Saved", "✅ 已保存"),
        "msg.saved_log" to Pair("Settings saved", "配置已保存"),
        "msg.verifying" to Pair("⏳ Verifying…", "⏳ 正在验证…"),
        "msg.ready" to Pair("▸ Ready.", "▸ 就绪。"),
        "msg.net_err" to Pair("Cannot reach QwenDive Gateway — please check network.", "无法连接官方网关，请检查网络连接。"),
        "msg.enter_token" to Pair("Please enter your invite code first.", "请先输入体验码。"),
        "upd.found" to Pair("New version v%s available", "发现新版本 v%s"),
        "upd.log_found" to Pair("⬆️ New version v%s detected, downloading…", "⬆️ 检测到新版本 v%s，正在后台自动下载…"),
        "upd.log_ready" to Pair("✅ v%s downloaded and ready to install", "✅ 新版本 v%s 已下载完成，点击立即安装"),
        "upd.downloading" to Pair("Downloading v%s… %d%%", "正在后台下载 v%s… %d%%"),
        "upd.ready" to Pair("v%s downloaded · Ready to install", "v%s 已下载就绪 · 点击立即安装"),
        "upd.failed" to Pair("Download failed · Tap to retry", "下载失败 · 点击重试"),
        "upd.btn_install" to Pair("Install", "立即更新"),
        "upd.btn_downloading" to Pair("Downloading", "下载中"),
        "upd.btn_retry" to Pair("Retry", "重试"),
        "upd.perm_hint" to Pair(
            "Please allow 'Install unknown apps' for QwenDive, then return to install.",
            "请开启 QwenDive 的「安装未知应用」权限，返回后将自动继续安装。"
        ),
        "grp.perms" to Pair("2. System Toggles (Android Required)", "2. 系统开关（安卓必需）"),
        "perm.a11y" to Pair("Accessibility (Screen & Touch)", "无障碍服务（截屏与触控）"),
        "perm.overlay" to Pair("Floating Window (Orb)", "悬浮窗（悬浮球显示）"),
        "perm.mic" to Pair("Microphone (Voice)", "麦克风（语音输入）"),
        "perm.ok" to Pair("On", "已开启"),
        "perm.missing" to Pair("Enable", "去开启"),
        "btn.wake" to Pair("🎙️ Wake QwenDive (Show Orb)", "🎙️ 唤醒 QwenDive（显示悬浮球）"),
        "btn.sleep" to Pair("💤 Sleep (Stop Orb & Mic)", "💤 休眠关闭（隐藏悬浮球）"),
        "lbl.quick_cmd" to Pair("Quick Command (Text)", "快捷文字指令"),
        "hint.quick_cmd" to Pair("e.g. Open Settings and check Wi-Fi", "例如：打开设置查看无线网络"),
        "btn.send" to Pair("Send", "发送"),
        "pill.listening" to Pair("Listening…", "聆听中…"),
        "pill.standby" to Pair("Ready", "就绪"),
        "pill.paused" to Pair("Paused", "已暂停"),
        "pill.stop" to Pair("Stop", "急停"),
        "log.title" to Pair("Live Activity Log", "实时运行日志"),
        "a11y.guide_title" to Pair("Enable Accessibility for QwenDive", "仅需开启 QwenDive 无障碍"),
        "a11y.guide_body" to Pair(
            "In System Settings → Downloaded / Installed apps, scroll to \"QwenDive\" and turn it ON.\n\nOther services shown by your phone (such as Wallet, keyboards, or VPNs) are unrelated and do NOT need to be enabled.",
            "请在系统设置 →「已下载的应用」列表中找到「QwenDive」并开启。\n\n列表里显示的其他应用（如小米钱包、输入法、VPN 等）都是手机自带或已装的其他软件，与 QwenDive 无关，无需开启。"
        ),
        "a11y.guide_ok" to Pair("Open Settings", "去设置找到 QwenDive"),
        "a11y.guide_cancel" to Pair("Cancel", "取消"),
        "approval.confirm" to Pair("Confirm", "确认继续"),
        "approval.cancel" to Pair("Cancel", "取消"),
        "approval.prefix" to Pair("⚠️ Confirm: ", "⚠️ 资金/敏感确认："),
        "takeover.resume" to Pair("Resume", "我好了，继续"),
    )

    fun tr(ctx: Context, key: String): String = trLang(AppConfig.getLang(ctx), key)

    fun trLang(lang: String, key: String): String {
        val pair = strings[key] ?: return key
        return if (lang == "zh") pair.second else pair.first
    }
}
