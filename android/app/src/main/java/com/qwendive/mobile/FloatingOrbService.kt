package com.qwendive.mobile

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.PixelFormat
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.text.InputType
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView

/**
 * Foreground overlay service providing QwenDive's compact dark floating status pill and overlay canvas.
 */
class FloatingOrbService : Service(), GatewayEventSink {

    private lateinit var wm: WindowManager
    private lateinit var canvasView: OverlayCanvasView
    private lateinit var pillRoot: LinearLayout
    private lateinit var lblStatus: TextView
    private lateinit var btnCta: CtaActionButton
    private lateinit var quickInputRow: LinearLayout
    private lateinit var edQuickCmd: EditText
    private lateinit var approvalRow: LinearLayout
    private lateinit var lblApprovalText: TextView
    private lateinit var btnApproveOk: Button
    private lateinit var btnApproveCancel: Button
    private var approvalIsTakeOver: Boolean = false

    private lateinit var gateway: GatewayClient
    private lateinit var voice: VoiceController
    private val mainHandler = Handler(Looper.getMainLooper())
    private var micActive = false
    private var pillParams: WindowManager.LayoutParams? = null

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
        wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        startForegroundNotification()
        attachOverlayCanvas()
        attachFloatingPill()

        gateway = GatewayClient(this, this)
        voice = VoiceController(
            context = this,
            onAudioUtterance = { ulawBytes, rms ->
                updateCaption("⏳ …")
                gateway.sendAudioUtterance(ulawBytes, rms)
            },
            onStatus = { st -> updateCaption(st) },
            onMicStopped = {
                mainHandler.post {
                    micActive = false
                    btnCta.mode = "start"
                }
            },
        )
        gateway.connect()
        if (voice.hasMicPermission()) {
            startMicListening()
            SessionLogBus.post("QwenDive active — listening")
        } else {
            micActive = false
            btnCta.mode = "start"
            updateCaption(I18n.tr(this, "pill.standby"))
            SessionLogBus.post("QwenDive active — tap ⌨ or grant Mic")
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_SEND_TEXT -> {
                val cmd = intent.getStringExtra(EXTRA_TEXT).orEmpty()
                if (cmd.isNotBlank()) gateway.sendTypedCommand(cmd)
            }
            ACTION_SYNC_CONFIG -> {
                val curLang = AppConfig.getLang(this)
                voice.setLanguage(curLang)
                gateway.sendConfig()
                mainHandler.post {
                    edQuickCmd.hint = I18n.tr(this, "hint.quick_cmd")
                    btnApproveOk.text = I18n.tr(this, if (approvalIsTakeOver) "takeover.resume" else "approval.confirm")
                    btnApproveCancel.text = I18n.tr(this, "approval.cancel")
                    updateCaption(I18n.tr(this, if (micActive) "pill.listening" else "pill.paused"))
                }
            }
            ACTION_STOP_SERVICE -> stopSelf()
        }
        return START_STICKY
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        voice.release()
        gateway.disconnect()
        try { wm.removeView(pillRoot) } catch (_: Exception) {}
        try { wm.removeView(canvasView) } catch (_: Exception) {}
        SessionLogBus.post("QwenDive sleeping")
        super.onDestroy()
    }

    private fun startForegroundNotification() {
        val channelId = "qwendive_mobile_copilot"
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val ch = NotificationChannel(channelId, "QwenDive", NotificationManager.IMPORTANCE_LOW)
        nm.createNotificationChannel(ch)
        val notif: Notification = Notification.Builder(this, channelId)
            .setContentTitle("QwenDive")
            .setContentText("Listening")
            .setSmallIcon(R.drawable.ic_qwendive_orb)
            .setLargeIcon(BitmapFactory.decodeResource(resources, R.drawable.ic_qwendive_logo))
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            val hasMic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED
            val fgsType = if (hasMic) {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            } else {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
            }
            try {
                startForeground(1081, notif, fgsType)
            } catch (_: SecurityException) {
                startForeground(1081, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
            }
        } else {
            startForeground(1081, notif)
        }
    }

    private fun attachOverlayCanvas() {
        canvasView = OverlayCanvasView(this)
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        )
        wm.addView(canvasView, lp)
    }

    private fun attachFloatingPill() {
        pillRoot = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundResource(R.drawable.bg_pill_dark)
            setPadding(dp(12), dp(7), dp(10), dp(7))
        }

        // Top compact row: Status + Keyboard toggle + Scaled-down circular CTA (Play/Stop) + Close
        val topRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        lblStatus = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "✦ ${I18n.tr(this@FloatingOrbService, "pill.listening")}"
            setTextColor(Color.parseColor("#ECECEC"))
            textSize = UiTokens.SIZE_UI
            maxLines = 1
            setPadding(dp(2), 0, dp(8), 0)
        }
        topRow.addView(lblStatus, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))

        val btnTypeToggle = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "⌨"
            textSize = UiTokens.SIZE_BODY
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            setTextColor(Color.parseColor("#ECECEC"))
            minimumHeight = 0
            minHeight = 0
            minimumWidth = 0
            minWidth = 0
            setPadding(0, 0, 0, 0)
            setOnClickListener {
                val show = quickInputRow.visibility != View.VISIBLE
                quickInputRow.visibility = if (show) View.VISIBLE else View.GONE
                setPillFocusable(show)
            }
        }
        topRow.addView(btnTypeToggle, LinearLayout.LayoutParams(dp(34), dp(30)).apply { marginEnd = dp(6) })

        btnCta = CtaActionButton(this).apply {
            mode = "stop"
            setOnClickListener {
                if (micActive) {
                    pauseMicListening(bargeIn = true)
                } else {
                    startMicListening()
                }
            }
        }
        topRow.addView(btnCta, LinearLayout.LayoutParams(dp(30), dp(30)).apply { marginEnd = dp(6) })

        val btnClose = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "✕"
            textSize = UiTokens.SIZE_CAPTION
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            setTextColor(Color.parseColor("#B4B4BE"))
            minimumHeight = 0
            minHeight = 0
            minimumWidth = 0
            minWidth = 0
            setPadding(0, 0, 0, 0)
            setOnClickListener {
                stopSelf()
            }
        }
        topRow.addView(btnClose, LinearLayout.LayoutParams(dp(30), dp(30)))
        pillRoot.addView(topRow)

        // Optional quick text command row (hidden by default)
        quickInputRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            setPadding(0, dp(8), 0, 0)
        }
        edQuickCmd = EditText(this).apply {
            typeface = UiTokens.FONT_FAMILY
            hint = I18n.tr(this@FloatingOrbService, "hint.quick_cmd")
            setTextColor(Color.parseColor("#F5F5F5"))
            setHintTextColor(Color.parseColor("#8E8E93"))
            setBackgroundResource(R.drawable.bg_input_dark)
            setPadding(dp(10), dp(6), dp(10), dp(6))
            textSize = UiTokens.SIZE_BODY
            inputType = InputType.TYPE_CLASS_TEXT
            isSingleLine = true
            maxLines = 1
            imeOptions = EditorInfo.IME_ACTION_SEND
            setOnEditorActionListener { _, actionId, event ->
                val isEnter = event != null && event.keyCode == KeyEvent.KEYCODE_ENTER && event.action == KeyEvent.ACTION_DOWN
                if (actionId == EditorInfo.IME_ACTION_SEND || actionId == EditorInfo.IME_ACTION_DONE || isEnter) {
                    val txt = text.toString().trim()
                    if (txt.isNotEmpty()) {
                        setText("")
                        quickInputRow.visibility = View.GONE
                        setPillFocusable(false)
                        gateway.sendTypedCommand(txt)
                    }
                    true
                } else {
                    false
                }
            }
        }
        val btnSend = CtaActionButton(this).apply {
            mode = "send"
            setOnClickListener {
                val txt = edQuickCmd.text.toString().trim()
                if (txt.isNotEmpty()) {
                    edQuickCmd.setText("")
                    quickInputRow.visibility = View.GONE
                    setPillFocusable(false)
                    gateway.sendTypedCommand(txt)
                }
            }
        }
        quickInputRow.addView(edQuickCmd, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = dp(8) })
        quickInputRow.addView(btnSend, LinearLayout.LayoutParams(dp(32), dp(32)))
        pillRoot.addView(quickInputRow)

        // Secondary Confirmation / Take-Over inline row (ONLY visible during financial/wallet/sensitive checkpoints!)
        approvalRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            setPadding(0, dp(7), 0, dp(1))
        }
        lblApprovalText = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#FDE68A"))
            paint.isFakeBoldText = true
            maxLines = 2
            setPadding(dp(2), 0, dp(6), 0)
        }
        btnApproveOk = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            isAllCaps = false
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.WHITE)
            paint.isFakeBoldText = true
            setBackgroundColor(Color.parseColor("#10B981"))
            minimumHeight = 0
            minHeight = 0
            minimumWidth = 0
            minWidth = 0
            setPadding(dp(10), dp(4), dp(10), dp(4))
            setOnClickListener {
                approvalRow.visibility = View.GONE
                if (approvalIsTakeOver) {
                    gateway.sendTakeOverDone(true)
                } else {
                    gateway.sendApprovalDecision(true)
                }
            }
        }
        btnApproveCancel = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            isAllCaps = false
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#F4F4F5"))
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            minimumHeight = 0
            minHeight = 0
            minimumWidth = 0
            minWidth = 0
            setPadding(dp(9), dp(4), dp(9), dp(4))
            setOnClickListener {
                approvalRow.visibility = View.GONE
                if (approvalIsTakeOver) {
                    gateway.sendTakeOverDone(false)
                } else {
                    gateway.sendApprovalDecision(false)
                }
            }
        }
        approvalRow.addView(lblApprovalText, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        approvalRow.addView(btnApproveOk, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { marginEnd = dp(6) })
        approvalRow.addView(btnApproveCancel, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        pillRoot.addView(approvalRow)

        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            y = (68 * resources.displayMetrics.density).toInt()
            width = (resources.displayMetrics.widthPixels * 0.90f).toInt().coerceAtMost(980)
        }
        pillParams = lp
        installDragHandler(lblStatus, lp)
        wm.addView(pillRoot, lp)
    }

    private fun installDragHandler(handle: View, lp: WindowManager.LayoutParams) {
        var startY = 0
        var touchY = 0f
        handle.setOnTouchListener { _, ev ->
            when (ev.action) {
                MotionEvent.ACTION_DOWN -> {
                    startY = lp.y
                    touchY = ev.rawY
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    lp.y = (startY + (ev.rawY - touchY).toInt()).coerceAtLeast(40)
                    try { wm.updateViewLayout(pillRoot, lp) } catch (_: Exception) {}
                    true
                }
                else -> false
            }
        }
    }

    private fun setPillFocusable(focusable: Boolean) {
        val lp = pillParams ?: return
        lp.flags = if (focusable) {
            lp.flags and WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE.inv()
        } else {
            lp.flags or WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
        }
        try { wm.updateViewLayout(pillRoot, lp) } catch (_: Exception) {}
    }

    private fun startMicListening() {
        if (!voice.hasMicPermission()) {
            micActive = false
            btnCta.mode = "start"
            updateCaption("⚠️ Grant Mic permission in App")
            SessionLogBus.post("⚠️ RECORD_AUDIO not granted — opening app settings")
            try {
                val itn = Intent(this, MainActivity::class.java).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                }
                startActivity(itn)
            } catch (_: Exception) {
            }
            return
        }
        micActive = true
        btnCta.mode = "stop"
        updateCaption(I18n.tr(this, "pill.listening"))
        voice.startListening(keepContinuous = true)
    }

    private fun pauseMicListening(bargeIn: Boolean) {
        if (bargeIn) {
            gateway.sendManualBargeIn()
            canvasView.clearAll()
        }
        micActive = false
        btnCta.mode = "start"
        voice.stopListening()
        updateCaption(I18n.tr(this, "pill.paused"))
    }

    private fun updateCaption(text: String) {
        mainHandler.post {
            lblStatus.text = "✦ ${text.take(36)}"
        }
    }

    fun setVisibleForScreenshot(visible: Boolean) {
        mainHandler.post {
            val v = if (visible) View.VISIBLE else View.INVISIBLE
            pillRoot.visibility = v
            canvasView.visibility = v
        }
    }

    override fun onConnectionState(connected: Boolean, detail: String) {
        val label = if (connected) {
            I18n.tr(this, if (micActive) "pill.listening" else "pill.standby")
        } else {
            "Offline: $detail"
        }
        updateCaption(label)
    }

    override fun onStatusCaption(state: String, caption: String) {
        updateCaption(caption.ifEmpty { state })
    }

    override fun onAnnotate(
        x1: Float,
        y1: Float,
        x2: Float,
        y2: Float,
        label: String,
        kind: String,
        durationMs: Long,
        colorHex: String,
        fill: Boolean,
        closed: Boolean,
        strokeWidth: Float,
        points: List<Pair<Float, Float>>,
    ) {
        canvasView.showAnnotate(x1, y1, x2, y2, label, kind, durationMs, colorHex, fill, closed, strokeWidth, points)
    }

    override fun onCallout(x1: Float, y1: Float, x2: Float, y2: Float, title: String, text: String, circle: Boolean, durationMs: Long) {
        canvasView.showCallout(x1, y1, x2, y2, title, text, circle, durationMs)
    }

    override fun onSpeakText(text: String, lang: String) {
        voice.speakIfEnabled(text, langOverride = lang)
    }

    override fun onApprovalRequest(summary: String, category: String) {
        mainHandler.post {
            approvalIsTakeOver = false
            lblApprovalText.text = "${I18n.tr(this, "approval.prefix")}${summary.take(40)}"
            btnApproveOk.text = I18n.tr(this, "approval.confirm")
            btnApproveCancel.text = I18n.tr(this, "approval.cancel")
            approvalRow.visibility = View.VISIBLE
            updateCaption(summary.take(36))
        }
    }

    override fun onApprovalClosed() {
        mainHandler.post {
            if (!approvalIsTakeOver) {
                approvalRow.visibility = View.GONE
            }
        }
    }

    override fun onTakeOverRequest(reason: String) {
        mainHandler.post {
            approvalIsTakeOver = true
            lblApprovalText.text = "✋ ${reason.take(46)}"
            btnApproveOk.text = I18n.tr(this, "takeover.resume")
            btnApproveCancel.text = I18n.tr(this, "approval.cancel")
            approvalRow.visibility = View.VISIBLE
            updateCaption(reason.take(36))
        }
    }

    override fun onTakeOverClosed() {
        mainHandler.post {
            if (approvalIsTakeOver) {
                approvalRow.visibility = View.GONE
                approvalIsTakeOver = false
            }
        }
    }

    override fun onClientControl(op: String) {
        mainHandler.post {
            when (op) {
                "mute_mic" -> {
                    micActive = false
                    btnCta.mode = "start"
                    voice.stopListening()
                    updateCaption("🔇 Text-only")
                }
                "unmute_mic" -> {
                    startMicListening()
                }
                "tts_on" -> {
                    AppConfig.setTtsEnabled(this, true)
                    gateway.sendConfig()
                    updateCaption("🔊 Voice reply ON")
                }
                "tts_off" -> {
                    AppConfig.setTtsEnabled(this, false)
                    voice.stopSpeaking()
                    gateway.sendConfig()
                    updateCaption("🔇 Voice reply OFF")
                }
                "sleep" -> {
                    pauseMicListening(bargeIn = false)
                }
            }
        }
    }

    companion object {
        const val ACTION_SEND_TEXT = "com.qwendive.mobile.SEND_TEXT"
        const val ACTION_SYNC_CONFIG = "com.qwendive.mobile.SYNC_CONFIG"
        const val ACTION_STOP_SERVICE = "com.qwendive.mobile.STOP"
        const val EXTRA_TEXT = "text"

        @Volatile
        var instance: FloatingOrbService? = null
            private set

        val isRunning: Boolean
            get() = instance != null

        fun setOverlayVisibilityForCapture(visible: Boolean) {
            instance?.setVisibleForScreenshot(visible)
        }
    }
}
