package com.qwendive.mobile

import android.content.Context
import android.util.Base64
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.UUID
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/**
 * Shared ring buffer for live log streaming between services and MainActivity.
 */
object SessionLogBus {
    private val lines = ArrayDeque<String>(120)
    private val listeners = HashSet<(String) -> Unit>()

    @Synchronized
    fun post(msg: String) {
        val entry = "[${java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.US).format(java.util.Date())}] $msg"
        if (lines.size >= 120) lines.removeFirst()
        lines.addLast(entry)
        for (l in listeners.toList()) {
            try {
                l(entry)
            } catch (_: Exception) {
            }
        }
    }

    @Synchronized
    fun snapshot(): List<String> = lines.toList()

    @Synchronized
    fun subscribe(listener: (String) -> Unit) {
        listeners.add(listener)
    }

    @Synchronized
    fun unsubscribe(listener: (String) -> Unit) {
        listeners.remove(listener)
    }
}

interface GatewayEventSink {
    fun onConnectionState(connected: Boolean, detail: String)
    fun onStatusCaption(state: String, caption: String)
    fun onAnnotate(
        x1: Float,
        y1: Float,
        x2: Float,
        y2: Float,
        label: String,
        kind: String,
        durationMs: Long,
        colorHex: String = "",
        fill: Boolean = false,
        closed: Boolean = false,
        strokeWidth: Float = 6f,
        points: List<Pair<Float, Float>> = emptyList(),
    )
    fun onCallout(x1: Float, y1: Float, x2: Float, y2: Float, title: String, text: String, circle: Boolean, durationMs: Long)
    fun onSpeakText(text: String, lang: String = "")
    fun onClientControl(op: String) {}
    fun onApprovalRequest(summary: String, category: String = "sensitive") {}
    fun onApprovalClosed() {}
    fun onTakeOverRequest(reason: String) {}
    fun onTakeOverClosed() {}
}

/**
 * Full-duplex WebSocket client speaking the exact QwenDive-Gateway v5.6.5 protocol
 * (`platform=android`, GLM-Phone `take_over` checkpoints, and beta invite verification).
 */
class GatewayClient(
    private val context: Context,
    private val sink: GatewayEventSink,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    @Volatile
    private var ws: WebSocket? = null
    @Volatile
    private var wsReady: Boolean = false
    @Volatile
    private var shouldRun = false
    @Volatile
    private var activeExecJob: Job? = null
    private val pendingOutbound = ArrayDeque<() -> Unit>()

    private fun buildHttpClient(): OkHttpClient {
        val b = OkHttpClient.Builder()
            .pingInterval(20, TimeUnit.SECONDS)
            .connectTimeout(8, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.MILLISECONDS)
        if (AppConfig.isTrustSelfSigned(context)) {
            val expectedPin = AppConfig.builtInCertSha256()
            val trustManager = object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) = Unit
                override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                    if (expectedPin.isNotEmpty()) {
                        val leaf = chain?.firstOrNull()
                            ?: throw CertificateException("Server presented no TLS certificate")
                        val digest = MessageDigest.getInstance("SHA-256").digest(leaf.encoded)
                            .joinToString("") { "%02x".format(it) }
                        if (!MessageDigest.isEqual(digest.toByteArray(), expectedPin.toByteArray())) {
                            throw CertificateException("Server TLS certificate SHA-256 pin mismatch")
                        }
                    }
                }
                override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
            }
            val sslCtx = SSLContext.getInstance("TLS")
            sslCtx.init(null, arrayOf<TrustManager>(trustManager), SecureRandom())
            b.sslSocketFactory(sslCtx.socketFactory, trustManager)
            b.hostnameVerifier { _, _ -> true }
        }
        return b.build()
    }

    fun connect() {
        shouldRun = true
        openSocket()
    }

    fun disconnect() {
        shouldRun = false
        wsReady = false
        synchronized(pendingOutbound) { pendingOutbound.clear() }
        activeExecJob?.cancel()
        try {
            ws?.close(1000, "sleep")
        } catch (_: Exception) {
        }
        ws = null
        sink.onConnectionState(false, "Disconnected")
    }

    private fun openSocket() {
        if (!shouldRun) return
        wsReady = false
        val base = AppConfig.getServerUrl(context)
        val token = AppConfig.getToken(context)
        val sep = if (base.contains("?")) "&" else "?"
        val encTok = URLEncoder.encode(token, "UTF-8")
        val encVer = URLEncoder.encode(BuildConfig.VERSION_NAME, "UTF-8")
        val fullUrl = "$base${sep}token=$encTok&client_version=$encVer&version=$encVer&platform=android"

        val client = buildHttpClient()
        val req = Request.Builder()
            .url(fullUrl)
            .header("Authorization", "Bearer $token")
            .build()

        SessionLogBus.post(
            if (AppConfig.hasBuiltInServer()) "Connecting to QwenDive Cloud Gateway…" else "Connecting to Gateway…"
        )
        ws = client.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                wsReady = true
                SessionLogBus.post("Connected to QwenDive Gateway (Android mode)")
                sink.onConnectionState(true, "Connected")
                sendConfig()
                val queued = synchronized(pendingOutbound) {
                    val copy = pendingOutbound.toList()
                    pendingOutbound.clear()
                    copy
                }
                for (fn in queued) {
                    fn()
                }
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                handleMessage(text)
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                wsReady = false
                val msg = sanitizeNetworkError(t)
                SessionLogBus.post("WS disconnected: $msg")
                sink.onConnectionState(false, msg)
                if (shouldRun) {
                    scope.launch {
                        delay(2500L)
                        if (shouldRun) openSocket()
                    }
                }
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                wsReady = false
                sink.onConnectionState(false, reason.ifEmpty { "Closed ($code)" })
            }
        })
    }

    fun sendJson(obj: JSONObject) {
        try {
            ws?.send(obj.toString())
        } catch (e: Exception) {
            Log.w(TAG, "sendJson error: ${e.message}")
        }
    }

    fun sendConfig() {
        sendJson(
            JSONObject().apply {
                put("type", "config")
                put("client_version", BuildConfig.VERSION_NAME)
                put("client_platform", "android")
                put("safety_mode", "auto")
                put("listen_mode", "smart")
                put("annotate_only", false)
                put("show_screen_intro", false)
                put("tts_engine", "client_sapi")
                put("voice_reply_enabled", AppConfig.isTtsEnabled(context))
                put("language", AppConfig.getLang(context))
                put("max_lanes", 4)
                put("model", AppConfig.getSelectedModel(context))
            }
        )
    }

    fun sendApprovalDecision(approved: Boolean) {
        sendJson(JSONObject().apply {
            put("type", "approval_decision")
            put("approved", approved)
        })
    }

    fun sendTakeOverDone(resumed: Boolean) {
        sendJson(JSONObject().apply {
            put("type", "take_over_done")
            put("resumed", resumed)
        })
    }

    fun sendPartialTranscript(text: String) {
        if (text.isBlank()) return
        sendJson(JSONObject().apply {
            put("type", "local_transcript_partial")
            put("text", text.trim())
        })
    }

    private fun runWhenConnected(task: () -> Unit) {
        if (wsReady && ws != null) {
            task()
        } else {
            synchronized(pendingOutbound) {
                if (pendingOutbound.size >= 4) pendingOutbound.removeFirst()
                pendingOutbound.addLast(task)
            }
        }
    }

    fun sendVoiceTranscript(text: String, rmsPeak: Float) {
        val clean = text.trim()
        if (clean.isEmpty()) return
        runWhenConnected {
            scope.launch {
                val a11y = QwenDiveAccessibilityService.instance
                val ctx = a11y?.buildWindowContext(includeInstalledApps = true, queryHint = clean)
                    ?: JSONObject().put("client_os", "android")
                val frame = a11y?.captureScreenJpegBase64().orEmpty()
                if (frame.isNotEmpty()) {
                    sendJson(JSONObject().apply {
                        put("type", "frame")
                        put("image_b64", frame)
                        put("win_ctx", ctx)
                    })
                }
                sendJson(JSONObject().apply {
                    put("type", "local_transcript")
                    put("utt_id", UUID.randomUUID().toString().take(8))
                    put("text", clean)
                    put("rms_peak", rmsPeak.toDouble())
                    put("voiceprint_zone", "owner")
                    put("win_ctx", ctx)
                })
                SessionLogBus.post("🎤 $clean")
            }
        }
    }

    fun sendAudioUtterance(ulawBytes: ByteArray, rmsPeak: Float) {
        if (ulawBytes.size < VoiceController.MIN_UTTERANCE_BYTES) return
        runWhenConnected {
            scope.launch {
                val a11y = QwenDiveAccessibilityService.instance
                val ctx = a11y?.buildWindowContext(includeInstalledApps = true)
                    ?: JSONObject().put("client_os", "android")
                val frame = a11y?.captureScreenJpegBase64().orEmpty()
                if (frame.isNotEmpty()) {
                    sendJson(JSONObject().apply {
                        put("type", "frame")
                        put("image_b64", frame)
                        put("win_ctx", ctx)
                    })
                }
                val b64 = Base64.encodeToString(ulawBytes, Base64.NO_WRAP)
                sendJson(JSONObject().apply {
                    put("type", "audio_utterance")
                    put("utt_id", UUID.randomUUID().toString().take(8))
                    put("encoding", "ulaw_16k")
                    put("sample_rate", VoiceController.SAMPLE_RATE)
                    put("audio_b64", b64)
                    put("rms_peak", rmsPeak.toDouble())
                    put("win_ctx", ctx)
                })
            }
        }
    }

    fun sendTypedCommand(text: String) {
        val clean = text.trim()
        if (clean.isEmpty()) return
        runWhenConnected {
            scope.launch {
                val a11y = QwenDiveAccessibilityService.instance
                val ctx = a11y?.buildWindowContext(includeInstalledApps = true, queryHint = clean)
                    ?: JSONObject().put("client_os", "android")
                val frame = a11y?.captureScreenJpegBase64().orEmpty()
                if (frame.isNotEmpty()) {
                    sendJson(JSONObject().apply {
                        put("type", "frame")
                        put("image_b64", frame)
                        put("win_ctx", ctx)
                    })
                }
                sendJson(JSONObject().apply {
                    put("type", "text_input")
                    put("utt_id", UUID.randomUUID().toString().take(8))
                    put("text", clean)
                    put("win_ctx", ctx)
                })
                SessionLogBus.post("⌨️ $clean")
            }
        }
    }

    fun sendManualBargeIn() {
        QwenDiveAccessibilityService.instance?.cancelCurrentBatch()
        activeExecJob?.cancel()
        sendJson(JSONObject().put("type", "manual_barge_in"))
        SessionLogBus.post("⏹️ Stop / barge-in sent")
    }

    private fun handleMessage(raw: String) {
        val data = try {
            JSONObject(raw)
        } catch (_: Exception) {
            return
        }
        when (data.optString("type", "")) {
            "capture_now" -> {
                scope.launch {
                    val a11y = QwenDiveAccessibilityService.instance
                    if (a11y == null) {
                        SessionLogBus.post("⚠️ Accessibility Service not enabled — cannot capture screen")
                        return@launch
                    }
                    val b64 = a11y.captureScreenJpegBase64()
                    val ctx = a11y.buildWindowContext(includeInstalledApps = false)
                    sendJson(JSONObject().apply {
                        put("type", "frame")
                        put("image_b64", b64)
                        put("win_ctx", ctx)
                    })
                }
            }

            "exec_batch", "execute_batch" -> {
                val reqId = data.optString("req_id", "")
                val actions = data.optJSONArray("actions") ?: JSONArray()
                activeExecJob?.cancel()
                activeExecJob = scope.launch {
                    val a11y = QwenDiveAccessibilityService.instance
                    val res = if (a11y != null) {
                        try {
                            a11y.executeBatch(actions)
                        } catch (e: Exception) {
                            JSONObject().apply {
                                put("ok", false)
                                put("error", "Android exec error: ${e.message ?: e.javaClass.simpleName}")
                            }
                        }
                    } else {
                        // Even before Accessibility Service is toggled on, pure `open_app` / `wait` actions can still
                        // launch apps via PackageManager so first-time users aren't hard-blocked on "open settings"!
                        var canRunWithoutA11y = actions.length() > 0
                        for (idx in 0 until actions.length()) {
                            val actName = actions.optJSONObject(idx)?.optString("act", "")?.trim()?.lowercase().orEmpty()
                            if (actName !in setOf("open_app", "focus_window", "wait")) {
                                canRunWithoutA11y = false
                                break
                            }
                        }
                        if (canRunWithoutA11y) {
                            var okAll = true
                            var errMsg = ""
                            val dets = ArrayList<String>()
                            var cands: List<String> = emptyList()
                            var hints: List<String> = emptyList()
                            for (idx in 0 until actions.length()) {
                                val aObj = actions.optJSONObject(idx) ?: continue
                                val actName = aObj.optString("act", "").trim().lowercase()
                                if (actName == "wait") {
                                    delay(aObj.optInt("ms", 500).coerceIn(100, 4000).toLong())
                                } else {
                                    val out = AppCatalog.launch(context, aObj.optString("app", "").trim())
                                    dets.add(out.detail)
                                    if (!out.ok) {
                                        okAll = false
                                        errMsg = out.detail
                                        cands = out.candidates
                                        hints = out.installedHints
                                        break
                                    }
                                }
                            }
                            JSONObject().apply {
                                put("ok", okAll)
                                put("detail", dets.joinToString("; "))
                                if (errMsg.isNotEmpty()) put("error", errMsg)
                                if (cands.isNotEmpty()) put("candidates", JSONArray(cands))
                                if (hints.isNotEmpty()) put("installed_hints", JSONArray(hints))
                            }
                        } else {
                            JSONObject().apply {
                                put("ok", false)
                                put("error", "Accessibility Service is disabled on phone")
                            }
                        }
                    }
                    res.put("type", "exec_result")
                    res.put("req_id", reqId)
                    sendJson(res)
                }
            }

            "ready" -> {
                val lbl = data.optString("user_label", "")
                val mdl = data.optString("vlm_model", "")
                val avail = data.optJSONArray("available_models")
                if (avail != null && avail.length() > 0) {
                    val list = (0 until avail.length()).mapNotNull { i -> avail.optString(i, "").trim().takeIf { it.isNotEmpty() } }
                    AppConfig.setAvailableModels(context, list)
                }
                val extra = if (mdl.isNotEmpty()) " · $mdl" else ""
                if (lbl.isNotEmpty()) SessionLogBus.post("✅ $lbl$extra · Gateway ready")
            }

            "model_changed" -> {
                val mdl = data.optString("model", "")
                val avail = data.optJSONArray("available_models")
                if (avail != null && avail.length() > 0) {
                    val list = (0 until avail.length()).mapNotNull { i -> avail.optString(i, "").trim().takeIf { it.isNotEmpty() } }
                    AppConfig.setAvailableModels(context, list)
                }
                if (mdl.isNotEmpty()) {
                    AppConfig.setSelectedModel(context, mdl)
                    SessionLogBus.post("🧠 Model switched: $mdl")
                }
            }

            "continuous_mode" -> {
                val on = data.optBoolean("on", false)
                SessionLogBus.post(if (on) "♾️ Continuous mode ON" else "⏹️ Continuous mode OFF")
            }

            "steering_ack" -> {
                val txt = data.optString("text", "")
                if (txt.isNotEmpty()) {
                    sink.onStatusCaption("acting", "↪ $txt")
                    SessionLogBus.post("↪ Steering: $txt")
                }
            }

            "ignored" -> {
                val r = data.optString("reason", "")
                if (r.isNotEmpty()) SessionLogBus.post("· Ignored ($r)")
            }

            "transcript_final" -> {
                val txt = data.optString("text", "").trim()
                if (txt.isNotEmpty()) {
                    SessionLogBus.post("🎤 $txt")
                    sink.onStatusCaption("listening", "🎤 $txt")
                }
            }

            "cancel_batch", "barge_in" -> {
                QwenDiveAccessibilityService.instance?.cancelCurrentBatch()
                activeExecJob?.cancel()
            }

            "state" -> {
                val st = data.optString("state", "listening")
                val cap = data.optString("caption", "")
                sink.onStatusCaption(st, cap)
                if (cap.isNotEmpty()) SessionLogBus.post("[$st] $cap")
            }

            "annotate" -> {
                val bboxArr = data.optJSONArray("bbox")
                val cx = data.optDouble("x", 500.0)
                val cy = data.optDouble("y", 500.0)
                val x1 = when {
                    data.has("x1") && !data.isNull("x1") -> data.optDouble("x1", cx - 55.0).toFloat()
                    bboxArr != null && bboxArr.length() == 4 -> bboxArr.optDouble(0, cx - 55.0).toFloat()
                    else -> (cx - 55.0).toFloat()
                }
                val y1 = when {
                    data.has("y1") && !data.isNull("y1") -> data.optDouble("y1", cy - 40.0).toFloat()
                    bboxArr != null && bboxArr.length() == 4 -> bboxArr.optDouble(1, cy - 40.0).toFloat()
                    else -> (cy - 40.0).toFloat()
                }
                val x2 = when {
                    data.has("x2") && !data.isNull("x2") -> data.optDouble("x2", cx + 55.0).toFloat()
                    bboxArr != null && bboxArr.length() == 4 -> bboxArr.optDouble(2, cx + 55.0).toFloat()
                    else -> (cx + 55.0).toFloat()
                }
                val y2 = when {
                    data.has("y2") && !data.isNull("y2") -> data.optDouble("y2", cy + 40.0).toFloat()
                    bboxArr != null && bboxArr.length() == 4 -> bboxArr.optDouble(3, cy + 40.0).toFloat()
                    else -> (cy + 40.0).toFloat()
                }
                val kind = data.optString("shape", "").ifEmpty { data.optString("kind", "circle") }.ifEmpty { "circle" }
                val pts = ArrayList<Pair<Float, Float>>()
                val rawPts = data.optJSONArray("points")
                if (rawPts != null) {
                    for (i in 0 until rawPts.length().coerceAtMost(64)) {
                        val p = rawPts.optJSONArray(i) ?: continue
                        if (p.length() >= 2) pts.add(Pair(p.optDouble(0).toFloat(), p.optDouble(1).toFloat()))
                    }
                }
                sink.onAnnotate(
                    x1, y1, x2, y2,
                    data.optString("label", ""),
                    kind,
                    data.optLong("duration_ms", 10_000L),
                    data.optString("color", ""),
                    data.optBoolean("fill", false),
                    data.optBoolean("closed", false),
                    data.optDouble("stroke_width", 6.0).toFloat(),
                    pts,
                )
            }

            "callout", "callout_stream" -> {
                val x1 = data.optDouble("x1", 200.0).toFloat()
                val y1 = data.optDouble("y1", 250.0).toFloat()
                val x2 = data.optDouble("x2", 800.0).toFloat()
                val y2 = data.optDouble("y2", 450.0).toFloat()
                sink.onCallout(
                    x1, y1, x2, y2,
                    data.optString("title", "QwenDive"),
                    data.optString("text", ""),
                    data.optBoolean("circle", true),
                    data.optLong("duration_ms", 10_000L),
                )
            }

            "speak_text" -> {
                val t = data.optString("text", "")
                val lg = data.optString("lang", "")
                if (t.isNotEmpty()) sink.onSpeakText(t, lg)
            }

            "approval_request" -> {
                val sum = data.optString("summary", "Sensitive action")
                val cat = data.optString("category", "sensitive")
                SessionLogBus.post("⚠️ Approval required: $sum")
                sink.onApprovalRequest(sum, cat)
            }

            "approval_closed" -> {
                sink.onApprovalClosed()
            }

            "take_over_request" -> {
                val reason = data.optString("reason", "Please complete this step manually, then tap Resume.")
                SessionLogBus.post("✋ Take over: $reason")
                sink.onTakeOverRequest(reason)
            }

            "take_over_closed" -> {
                sink.onTakeOverClosed()
            }

            "client_control" -> {
                val op = data.optString("op", "").trim().lowercase()
                if (op.isNotEmpty()) {
                    SessionLogBus.post("🎛️ client_control: $op")
                    sink.onClientControl(op)
                }
            }

            "quota_exceeded" -> {
                val m = data.optString("message", "Quota reached")
                SessionLogBus.post("⚠️ $m")
                sink.onStatusCaption("listening", m)
            }
        }
    }

    private fun sanitizeNetworkError(t: Throwable): String {
        val raw = t.message ?: t.javaClass.simpleName
        // Never expose raw internal gateway IP/port in user-facing alerts or logs
        if (raw.contains(Regex("""\d{1,3}(?:\.\d{1,3}){3}""")) ||
            t is java.net.ConnectException ||
            t is java.net.UnknownHostException ||
            t is java.net.SocketTimeoutException
        ) {
            return I18n.tr(context, "msg.net_err")
        }
        return raw
    }

    /** Verify invite code / token against `POST /api/beta/verify`. */
    suspend fun verifyInviteCode(wsUrl: String, token: String): Pair<Boolean, String> {
        val cleanTok = token.trim()
        if (cleanTok.isEmpty()) return Pair(false, I18n.tr(context, "msg.enter_token"))
        val url = AppConfig.buildHttpApiUrl(wsUrl, "/api/beta/verify")
        val body = JSONObject().put("token", cleanTok).toString()
            .toRequestBody("application/json; charset=utf-8".toMediaType())
        val req = Request.Builder()
            .url(url)
            .header("Authorization", "Bearer $cleanTok")
            .header("User-Agent", "QwenDive-Android/${BuildConfig.VERSION_NAME}")
            .post(body)
            .build()
        return try {
            val client = buildHttpClient()
            client.newCall(req).execute().use { resp ->
                val raw = resp.body?.string().orEmpty()
                val json = try { JSONObject(raw) } catch (_: Exception) { JSONObject() }
                val ok = resp.isSuccessful && json.optBoolean("ok", true)
                val msg = json.optString("message", if (ok) "Verified!" else "HTTP ${resp.code}")
                Pair(ok, msg)
            }
        } catch (e: Exception) {
            Pair(false, sanitizeNetworkError(e))
        }
    }

    companion object {
        private const val TAG = "QwenDiveWS"
    }
}
