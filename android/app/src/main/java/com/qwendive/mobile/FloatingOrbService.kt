package com.qwendive.mobile

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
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
import androidx.core.app.NotificationCompat

/**
 * Foreground overlay service providing QwenDive's signature floating orb, compact dark status pill,
 * red-circle/callout overlay canvas, Approval bar, and GLM-Phone Manual Takeover Resume bar.
 */
class FloatingOrbService : Service(), GatewayEventSink {

    private lateinit var wm: WindowManager
    private lateinit var canvasView: OverlayCanvasView
    private lateinit var pillRoot: LinearLayout
    private lateinit var lblStatus: TextView
    private lateinit var btnMic: Button
    private lateinit var btnStop: Button
    private lateinit var approvalRow: LinearLayout
    private lateinit var lblApproval: TextView
    private lateinit var takeoverRow: LinearLayout
    private lateinit var lblTakeover: TextView
    private lateinit var quickInputRow: LinearLayout
    private lateinit var edQuickCmd: EditText

    private lateinit var gateway: GatewayClient
    private lateinit var voice: VoiceController
    private val mainHandler = Handler(Looper.getMainLooper())
    private var micActive = false
    private var pillParams: WindowManager.LayoutParams? = null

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
            onPartial = { txt ->
                updateCaption("🎤 $txt")
                gateway.sendPartialTranscript(txt)
            },
            onFinal = { txt, rms ->
                updateCaption("🎤 $txt")
                gateway.sendVoiceTranscript(txt, rms)
            },
            onStopIntent = {
                gateway.sendManualBargeIn()
                updateCaption("⏹️ Stopped")
            },
            onStatus = { st -> updateCaption(st) },
        )
        gateway.connect()
        SessionLogBus.post("Floating Orb active — tap Mic or type a command")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_SEND_TEXT -> {
                val cmd = intent.getStringExtra(EXTRA_TEXT).orEmpty()
                if (cmd.isNotBlank()) gateway.sendTypedCommand(cmd)
            }
            ACTION_SYNC_CONFIG -> gateway.sendConfig()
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
        SessionLogBus.post("QwenDive Mobile sleeping")
        super.onDestroy()
    }

    private fun startForegroundNotification() {
        val channelId = "qwendive_mobile_copilot"
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val ch = NotificationChannel(channelId, "QwenDive Co-Pilot", NotificationManager.IMPORTANCE_LOW)
        nm.createNotificationChannel(ch)
        val notif: Notification = NotificationCompat.Builder(this, channelId)
            .setContentTitle("QwenDive Mobile")
            .setContentText("No-Root Co-Pilot Active")
            .setSmallIcon(R.drawable.ic_qwendive_orb)
            .setLargeIcon(BitmapFactory.decodeResource(resources, R.drawable.ic_qwendive_logo))
            .setOngoing(true)
            .build()
        startForeground(1081, notif)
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
            setPadding(24, 16, 24, 16)
        }

        // Top compact row: Status + Mic + Type toggle + Stop
        val topRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        lblStatus = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "● ${I18n.tr(this@FloatingOrbService, "pill.standby")}"
            setTextColor(Color.parseColor("#ECECEC"))
            textSize = UiTokens.SIZE_UI
            maxLines = 1
            setPadding(4, 0, 14, 0)
        }
        topRow.addView(lblStatus, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))

        btnMic = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "🎤"
            textSize = UiTokens.SIZE_UI
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            setTextColor(Color.parseColor("#ECECEC"))
            setPadding(0, 0, 0, 0)
            setOnClickListener { toggleMic() }
        }
        topRow.addView(btnMic, LinearLayout.LayoutParams(96, 84).apply { marginEnd = 8 })

        val btnTypeToggle = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "⌨"
            textSize = UiTokens.SIZE_BODY
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            setTextColor(Color.parseColor("#ECECEC"))
            setPadding(0, 0, 0, 0)
            setOnClickListener {
                val show = quickInputRow.visibility != View.VISIBLE
                quickInputRow.visibility = if (show) View.VISIBLE else View.GONE
                setPillFocusable(show)
            }
        }
        topRow.addView(btnTypeToggle, LinearLayout.LayoutParams(96, 84).apply { marginEnd = 8 })

        btnStop = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "■"
            textSize = UiTokens.SIZE_UI
            setBackgroundResource(R.drawable.bg_btn_danger_red)
            setTextColor(Color.WHITE)
            setPadding(0, 0, 0, 0)
            setOnClickListener {
                gateway.sendManualBargeIn()
                canvasView.clearAll()
            }
        }
        topRow.addView(btnStop, LinearLayout.LayoutParams(78, 84).apply { marginEnd = 8 })

        val btnClose = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "✕"
            textSize = UiTokens.SIZE_UI
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            setTextColor(Color.parseColor("#B4B4BE"))
            setPadding(0, 0, 0, 0)
            setOnClickListener {
                stopSelf()
            }
        }
        topRow.addView(btnClose, LinearLayout.LayoutParams(78, 84))
        pillRoot.addView(topRow)

        // Optional quick text command row (hidden by default)
        quickInputRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            visibility = View.GONE
            setPadding(0, 12, 0, 0)
        }
        edQuickCmd = EditText(this).apply {
            typeface = UiTokens.FONT_FAMILY
            hint = I18n.tr(this@FloatingOrbService, "hint.quick_cmd")
            setTextColor(Color.parseColor("#F5F5F5"))
            setHintTextColor(Color.parseColor("#8E8E93"))
            setBackgroundResource(R.drawable.bg_input_dark)
            setPadding(24, 14, 24, 14)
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
        val btnSend = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "↑"
            textSize = UiTokens.SIZE_BODY
            setBackgroundResource(R.drawable.bg_btn_primary_white)
            setTextColor(Color.WHITE)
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
        quickInputRow.addView(edQuickCmd, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = 10 })
        quickInputRow.addView(btnSend, LinearLayout.LayoutParams(96, 88))
        pillRoot.addView(quickInputRow)

        // Sensitive action Approval row
        approvalRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            setPadding(0, 12, 0, 0)
        }
        lblApproval = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            setTextColor(Color.parseColor("#E59838"))
            textSize = UiTokens.SIZE_UI
        }
        val btnAppOk = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_UI
            text = I18n.tr(this@FloatingOrbService, "pill.approve")
            setBackgroundResource(R.drawable.bg_btn_primary_rect)
            setTextColor(Color.WHITE)
            setOnClickListener {
                approvalRow.visibility = View.GONE
                gateway.sendApprovalDecision(true)
            }
        }
        val btnAppNo = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_UI
            text = I18n.tr(this@FloatingOrbService, "pill.reject")
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            setTextColor(Color.parseColor("#ECECEC"))
            setOnClickListener {
                approvalRow.visibility = View.GONE
                gateway.sendApprovalDecision(false)
            }
        }
        approvalRow.addView(lblApproval, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        approvalRow.addView(btnAppOk)
        approvalRow.addView(btnAppNo)
        pillRoot.addView(approvalRow)

        // GLM-Phone Manual Takeover Checkpoint row (Login / Payment / OTP / CAPTCHA)
        takeoverRow = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            setPadding(0, 12, 0, 0)
        }
        lblTakeover = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            setTextColor(Color.parseColor("#ECECEC"))
            textSize = UiTokens.SIZE_UI
        }
        val toBtns = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val btnResume = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_UI
            text = I18n.tr(this@FloatingOrbService, "pill.resume")
            setBackgroundResource(R.drawable.bg_btn_primary_white)
            setTextColor(Color.WHITE)
            setOnClickListener {
                takeoverRow.visibility = View.GONE
                gateway.sendTakeOverDone(true)
            }
        }
        val btnCancelTo = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_UI
            text = I18n.tr(this@FloatingOrbService, "pill.cancel")
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            setTextColor(Color.parseColor("#ECECEC"))
            setOnClickListener {
                takeoverRow.visibility = View.GONE
                gateway.sendTakeOverDone(false)
            }
        }
        toBtns.addView(btnResume, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        toBtns.addView(btnCancelTo)
        takeoverRow.addView(lblTakeover)
        takeoverRow.addView(toBtns)
        pillRoot.addView(takeoverRow)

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

    private fun toggleMic() {
        micActive = !micActive
        if (micActive) {
            btnMic.text = "🔴"
            voice.startListening(keepContinuous = true)
        } else {
            btnMic.text = "🎤"
            voice.stopListening()
            updateCaption(I18n.tr(this, "pill.standby"))
        }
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
        updateCaption(if (connected) I18n.tr(this, "pill.standby") else "Offline: $detail")
    }

    override fun onStatusCaption(state: String, caption: String) {
        updateCaption(caption.ifEmpty { state })
    }

    override fun onApprovalRequest(summary: String, sensitive: Boolean) {
        mainHandler.post {
            lblApproval.text = "⚠️ $summary"
            approvalRow.visibility = View.VISIBLE
        }
    }

    override fun onApprovalClosed() {
        mainHandler.post { approvalRow.visibility = View.GONE }
    }

    override fun onTakeOverRequest(reason: String) {
        mainHandler.post {
            lblTakeover.text = "✋ ${I18n.tr(this, "pill.takeover")}: $reason"
            takeoverRow.visibility = View.VISIBLE
        }
    }

    override fun onTakeOverClosed() {
        mainHandler.post { takeoverRow.visibility = View.GONE }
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

    override fun onSpeakText(text: String) {
        voice.speakIfEnabled(text)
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
