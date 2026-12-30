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

    fun getServerUrl(ctx: Context): String =
        normalizeServerUrl(prefs(ctx).getString(KEY_SERVER, DEFAULT_SERVER_URL) ?: DEFAULT_SERVER_URL)

    fun setServerUrl(ctx: Context, url: String) {
        prefs(ctx).edit().putString(KEY_SERVER, normalizeServerUrl(url)).apply()
    }

    fun getToken(ctx: Context): String = (prefs(ctx).getString(KEY_TOKEN, "") ?: "").trim()

    fun setToken(ctx: Context, token: String) {
        prefs(ctx).edit().putString(KEY_TOKEN, token.trim()).apply()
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
        "grp.conn" to Pair("1. Gateway & Beta Invite Code", "1. 网关地址与体验码"),
        "lbl.server" to Pair("Gateway WebSocket URL", "网关 WebSocket 地址"),
        "lbl.token" to Pair("Invite Code / Access Token", "专属体验码 / 访问密钥"),
        "chk.tls" to Pair("Accept self-signed HTTPS/WSS certificate", "信任自签名 HTTPS/WSS 证书"),
        "chk.tts" to Pair("Voice Reply (Muted by default)", "开启语音播报（默认静音）"),
        "btn.verify" to Pair("🔍 Verify Code", "🔍 验证体验码"),
        "btn.save" to Pair("💾 Save", "💾 保存配置"),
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
