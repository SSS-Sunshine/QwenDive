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
    private const val KEY_SAFETY_MODE = "safety_mode"
    private const val KEY_ANNOTATE_ONLY = "annotate_only"

    const val DEFAULT_SERVER_URL = "wss://YOUR_SERVER_HOST:8151/ws/skydive-native"

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE)

    fun builtInServerUrl(): String {
        val raw = BuildConfig.DEFAULT_SERVER_URL.trim()
        return if (raw.isEmpty()) "" else normalizeServerUrl(raw)
    }

    fun builtInToken(): String = BuildConfig.DEFAULT_TOKEN.trim()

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

    fun getSafetyMode(ctx: Context): String = prefs(ctx).getString(KEY_SAFETY_MODE, "smart") ?: "smart"

    fun setSafetyMode(ctx: Context, mode: String) {
        val norm = if (mode in setOf("smart", "strict", "auto")) mode else "smart"
        prefs(ctx).edit().putString(KEY_SAFETY_MODE, norm).apply()
    }

    fun cycleSafetyMode(ctx: Context): String {
        val next = when (getSafetyMode(ctx)) {
            "smart" -> "strict"
            "strict" -> "auto"
            else -> "smart"
        }
        setSafetyMode(ctx, next)
        return next
    }

    fun isAnnotateOnly(ctx: Context): Boolean = prefs(ctx).getBoolean(KEY_ANNOTATE_ONLY, false)

    fun setAnnotateOnly(ctx: Context, enabled: Boolean) {
        prefs(ctx).edit().putBoolean(KEY_ANNOTATE_ONLY, enabled).apply()
    }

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
        "title" to Pair("QwenDive · No-Root", "QwenDive · 免 Root"),
        "bar.brand" to Pair("QwenDive", "QwenDive"),
        "subtitle" to Pair(
            "No-Root Mobile Co-Pilot · GLM-Phone Workflow",
            "免 Root 安卓语音操控 · GLM-Phone 闭环工作流"
        ),
        "bar.standby" to Pair("Standby", "待机"),
        "bar.live" to Pair("Live", "在线"),
        "bar.setup" to Pair("Setup", "配置"),
        "status.standby" to Pair("∞ Standby · Floating Orb Off", "∞ 休眠待机中 · 悬浮球已关闭"),
        "status.live" to Pair("● Listening · Floating Orb Active", "● 在线运行 · 悬浮球已就绪"),
        "safety.smart" to Pair("+ Smart Confirm", "+ 智能确认"),
        "safety.strict" to Pair("+ Confirm Steps", "+ 每步确认"),
        "safety.auto" to Pair("+ Full Access", "+ 完全访问"),
        "guide.on" to Pair("⭕ Guide: On", "⭕ 仅标注: 开"),
        "guide.off" to Pair("⭕ Guide", "⭕ 仅标注"),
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
        "btn.verify" to Pair("🔍 Verify Code", "🔍 验证体验码"),
        "btn.save" to Pair("💾 Save", "💾 保存配置"),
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
        "grp.perms" to Pair("2. No-Root Permissions (3 Steps)", "2. 免 Root 权限准备（3 步）"),
        "perm.a11y" to Pair("Accessibility Service (Screen & Touch)", "无障碍服务（免 Root 截屏与触控）"),
        "perm.overlay" to Pair("Display Over Other Apps (Floating Orb)", "悬浮窗权限（悬浮球与红圈标记）"),
        "perm.mic" to Pair("Microphone Permission (Voice Input)", "麦克风权限（语音指令输入）"),
        "perm.ok" to Pair("Enabled", "已开启"),
        "perm.missing" to Pair("Grant", "去开启"),
        "btn.wake" to Pair("🎙️ Wake QwenDive (Show Orb)", "🎙️ 唤醒 QwenDive（显示悬浮球）"),
        "btn.sleep" to Pair("💤 Sleep (Stop Orb & Mic)", "💤 休眠关闭（隐藏悬浮球）"),
        "lbl.quick_cmd" to Pair("Quick Command (Text)", "快捷文字指令"),
        "hint.quick_cmd" to Pair("e.g. Open Settings and check Wi-Fi", "例如：打开设置查看无线网络"),
        "btn.send" to Pair("Send", "发送"),
        "pill.listening" to Pair("Listening…", "聆听中…"),
        "pill.standby" to Pair("Ready", "就绪"),
        "pill.stop" to Pair("Stop", "急停"),
        "pill.approve" to Pair("Approve", "批准"),
        "pill.reject" to Pair("Reject", "拒绝"),
        "pill.takeover" to Pair("Manual Takeover", "请手动接管"),
        "pill.resume" to Pair("✅ Resume", "✅ 完成了，继续"),
        "pill.cancel" to Pair("Cancel", "取消"),
        "log.title" to Pair("Live Activity Log", "实时运行日志"),
    )

    fun tr(ctx: Context, key: String): String = trLang(AppConfig.getLang(ctx), key)

    fun trLang(lang: String, key: String): String {
        val pair = strings[key] ?: return key
        return if (lang == "zh") pair.second else pair.first
    }
}
