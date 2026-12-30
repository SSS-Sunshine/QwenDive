package com.qwendive.mobile

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.Gravity
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * English-default Page-1 Control Console for QwenDive Mobile (No-Root Android)
 * with instant `🌐 中文 / 🌐 EN` toggle, 3-step No-Root permission checklist,
 * Beta Invite Code verification, and Floating Orb launcher.
 */
class MainActivity : AppCompatActivity() {

    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    private lateinit var lblTitle: TextView
    private lateinit var lblSubtitle: TextView
    private lateinit var btnLang: Button
    private lateinit var lblGrpConn: TextView
    private lateinit var lblServer: TextView
    private lateinit var edServer: EditText
    private lateinit var lblToken: TextView
    private lateinit var edToken: EditText
    private lateinit var chkTls: CheckBox
    private lateinit var chkTts: CheckBox
    private lateinit var btnVerify: Button
    private lateinit var btnSave: Button
    private lateinit var lblVerifyResult: TextView

    private lateinit var lblGrpPerms: TextView
    private lateinit var lblA11y: TextView
    private lateinit var btnA11y: Button
    private lateinit var lblOverlay: TextView
    private lateinit var btnOverlay: Button
    private lateinit var lblMic: TextView
    private lateinit var btnMicPerm: Button

    private lateinit var btnWake: Button
    private lateinit var lblQuickCmd: TextView
    private lateinit var edQuickCmd: EditText
    private lateinit var btnSendCmd: Button
    private lateinit var lblLogTitle: TextView
    private lateinit var tvLog: TextView

    private val logListener: (String) -> Unit = {
        runOnUiThread { refreshLogs() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        buildUi()
        loadConfig()
        applyLanguage()
        refreshPermissions()
        refreshLogs()
        SessionLogBus.subscribe(logListener)
    }

    override fun onResume() {
        super.onResume()
        refreshPermissions()
        refreshWakeButton()
    }

    override fun onDestroy() {
        SessionLogBus.unsubscribe(logListener)
        super.onDestroy()
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun buildUi() {
        val scroll = ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#0B0F19"))
            isFillViewport = true
        }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(18), dp(16), dp(24))
        }

        // Header + Page-1 Bilingual Toggle
        val hdr = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val titleCol = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        lblTitle = TextView(this).apply {
            textSize = 18f
            setTextColor(Color.parseColor("#38BDF8"))
            paint.isFakeBoldText = true
        }
        lblSubtitle = TextView(this).apply {
            textSize = 12f
            setTextColor(Color.parseColor("#94A3B8"))
        }
        titleCol.addView(lblTitle)
        titleCol.addView(lblSubtitle)
        hdr.addView(titleCol, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))

        btnLang = Button(this).apply {
            setOnClickListener {
                AppConfig.toggleLang(this@MainActivity)
                applyLanguage()
                refreshPermissions()
                refreshWakeButton()
            }
        }
        hdr.addView(btnLang)
        root.addView(hdr)

        // Card 1: Connection & Invite Code
        val connCard = makeCard()
        lblGrpConn = makeSectionTitle()
        connCard.addView(lblGrpConn)

        lblServer = makeFieldLabel()
        edServer = makeEditText()
        connCard.addView(lblServer)
        connCard.addView(edServer)

        lblToken = makeFieldLabel()
        edToken = makeEditText()
        connCard.addView(lblToken)
        connCard.addView(edToken)

        chkTls = CheckBox(this).apply { setTextColor(Color.parseColor("#E2E8F0")) }
        chkTts = CheckBox(this).apply { setTextColor(Color.parseColor("#E2E8F0")) }
        connCard.addView(chkTls)
        connCard.addView(chkTts)

        val btnRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        btnVerify = Button(this).apply { setOnClickListener { verifyInvite() } }
        btnSave = Button(this).apply { setOnClickListener { saveConfig() } }
        btnRow.addView(btnVerify, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        btnRow.addView(btnSave, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        connCard.addView(btnRow)

        lblVerifyResult = TextView(this).apply {
            textSize = 12f
            setTextColor(Color.parseColor("#94A3B8"))
            setPadding(0, dp(6), 0, 0)
        }
        connCard.addView(lblVerifyResult)
        root.addView(connCard, cardParams())

        // Card 2: 3-Step No-Root Permissions
        val permCard = makeCard()
        lblGrpPerms = makeSectionTitle()
        permCard.addView(lblGrpPerms)

        val (r1, t1, b1) = makePermRow { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
        lblA11y = t1; btnA11y = b1; permCard.addView(r1)

        val (r2, t2, b2) = makePermRow {
            startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
        }
        lblOverlay = t2; btnOverlay = b2; permCard.addView(r2)

        val (r3, t3, b3) = makePermRow {
            val perms = mutableListOf(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                perms.add(Manifest.permission.POST_NOTIFICATIONS)
            }
            ActivityCompat.requestPermissions(this, perms.toTypedArray(), 101)
        }
        lblMic = t3; btnMicPerm = b3; permCard.addView(r3)
        root.addView(permCard, cardParams())

        // Wake / Sleep Primary Button
        btnWake = Button(this).apply {
            textSize = 15f
            setBackgroundColor(Color.parseColor("#0284C7"))
            setTextColor(Color.WHITE)
            setPadding(dp(12), dp(14), dp(12), dp(14))
            setOnClickListener { toggleFloatingOrb() }
        }
        root.addView(btnWake, cardParams())

        // Quick Text Command Card
        val cmdCard = makeCard()
        lblQuickCmd = makeFieldLabel()
        val cmdRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        edQuickCmd = makeEditText()
        btnSendCmd = Button(this).apply {
            setOnClickListener {
                val txt = edQuickCmd.text.toString().trim()
                if (txt.isEmpty()) return@setOnClickListener
                if (!FloatingOrbService.isRunning) toggleFloatingOrb()
                val itn = Intent(this@MainActivity, FloatingOrbService::class.java).apply {
                    action = FloatingOrbService.ACTION_SEND_TEXT
                    putExtra(FloatingOrbService.EXTRA_TEXT, txt)
                }
                startService(itn)
                edQuickCmd.setText("")
            }
        }
        cmdRow.addView(edQuickCmd, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        cmdRow.addView(btnSendCmd)
        cmdCard.addView(lblQuickCmd)
        cmdCard.addView(cmdRow)
        root.addView(cmdCard, cardParams())

        // Live Log Card
        val logCard = makeCard()
        lblLogTitle = makeSectionTitle()
        tvLog = TextView(this).apply {
            textSize = 11.5f
            setTextColor(Color.parseColor("#CBD5E1"))
            setPadding(0, dp(6), 0, 0)
        }
        logCard.addView(lblLogTitle)
        logCard.addView(tvLog)
        root.addView(logCard, cardParams())

        scroll.addView(root)
        setContentView(scroll)
    }

    private fun makeCard(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setBackgroundResource(R.drawable.bg_card_dark)
        setPadding(dp(14), dp(12), dp(14), dp(12))
    }

    private fun cardParams(): LinearLayout.LayoutParams = LinearLayout.LayoutParams(
        LinearLayout.LayoutParams.MATCH_PARENT,
        LinearLayout.LayoutParams.WRAP_CONTENT,
    ).apply { topMargin = dp(12) }

    private fun makeSectionTitle(): TextView = TextView(this).apply {
        textSize = 14f
        setTextColor(Color.parseColor("#F8FAFC"))
        paint.isFakeBoldText = true
        setPadding(0, 0, 0, dp(6))
    }

    private fun makeFieldLabel(): TextView = TextView(this).apply {
        textSize = 12f
        setTextColor(Color.parseColor("#94A3B8"))
        setPadding(0, dp(6), 0, dp(2))
    }

    private fun makeEditText(): EditText = EditText(this).apply {
        setTextColor(Color.WHITE)
        setHintTextColor(Color.parseColor("#64748B"))
        setBackgroundColor(Color.parseColor("#0B1220"))
        setPadding(dp(10), dp(8), dp(10), dp(8))
        textSize = 13f
    }

    private fun makePermRow(onClick: () -> Unit): Triple<LinearLayout, TextView, Button> {
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(4), 0, dp(4))
        }
        val lbl = TextView(this).apply {
            textSize = 12.5f
            setTextColor(Color.parseColor("#E2E8F0"))
        }
        val btn = Button(this).apply { setOnClickListener { onClick() } }
        row.addView(lbl, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        row.addView(btn)
        return Triple(row, lbl, btn)
    }

    private fun loadConfig() {
        edServer.setText(AppConfig.getServerUrl(this))
        edToken.setText(AppConfig.getToken(this))
        chkTls.isChecked = AppConfig.isTrustSelfSigned(this)
        chkTts.isChecked = AppConfig.isTtsEnabled(this)
    }

    private fun saveConfig() {
        AppConfig.setServerUrl(this, edServer.text.toString())
        AppConfig.setToken(this, edToken.text.toString())
        AppConfig.setTrustSelfSigned(this, chkTls.isChecked)
        AppConfig.setTtsEnabled(this, chkTts.isChecked)
        edServer.setText(AppConfig.getServerUrl(this))
        lblVerifyResult.setTextColor(Color.parseColor("#6EE7B7"))
        lblVerifyResult.text = "✅ Saved"
        SessionLogBus.post("Settings saved")
    }

    private fun verifyInvite() {
        saveConfig()
        lblVerifyResult.setTextColor(Color.parseColor("#94A3B8"))
        lblVerifyResult.text = "⏳ Verifying…"
        val srv = AppConfig.getServerUrl(this)
        val tok = AppConfig.getToken(this)
        val client = GatewayClient(this, object : GatewayEventSink {
            override fun onConnectionState(connected: Boolean, detail: String) = Unit
            override fun onStatusCaption(state: String, caption: String) = Unit
            override fun onApprovalRequest(summary: String, sensitive: Boolean) = Unit
            override fun onApprovalClosed() = Unit
            override fun onTakeOverRequest(reason: String) = Unit
            override fun onTakeOverClosed() = Unit
            override fun onAnnotate(
                x1: Float, y1: Float, x2: Float, y2: Float,
                label: String, kind: String, durationMs: Long,
                colorHex: String, fill: Boolean, closed: Boolean,
                strokeWidth: Float, points: List<Pair<Float, Float>>,
            ) = Unit
            override fun onCallout(x1: Float, y1: Float, x2: Float, y2: Float, title: String, text: String, circle: Boolean, durationMs: Long) = Unit
            override fun onSpeakText(text: String) = Unit
        })
        uiScope.launch {
            val (ok, msg) = withContext(Dispatchers.IO) { client.verifyInviteCode(srv, tok) }
            lblVerifyResult.setTextColor(Color.parseColor(if (ok) "#6EE7B7" else "#FCA5A5"))
            lblVerifyResult.text = (if (ok) "✅ " else "❌ ") + msg
        }
    }

    private fun applyLanguage() {
        lblTitle.text = I18n.tr(this, "title")
        lblSubtitle.text = I18n.tr(this, "subtitle")
        btnLang.text = I18n.tr(this, "lang.toggle")
        lblGrpConn.text = I18n.tr(this, "grp.conn")
        lblServer.text = I18n.tr(this, "lbl.server")
        lblToken.text = I18n.tr(this, "lbl.token")
        chkTls.text = I18n.tr(this, "chk.tls")
        chkTts.text = I18n.tr(this, "chk.tts")
        btnVerify.text = I18n.tr(this, "btn.verify")
        btnSave.text = I18n.tr(this, "btn.save")
        lblGrpPerms.text = I18n.tr(this, "grp.perms")
        lblA11y.text = I18n.tr(this, "perm.a11y")
        lblOverlay.text = I18n.tr(this, "perm.overlay")
        lblMic.text = I18n.tr(this, "perm.mic")
        lblQuickCmd.text = I18n.tr(this, "lbl.quick_cmd")
        edQuickCmd.hint = I18n.tr(this, "hint.quick_cmd")
        btnSendCmd.text = I18n.tr(this, "btn.send")
        lblLogTitle.text = I18n.tr(this, "log.title")
        refreshWakeButton()
    }

    private fun refreshPermissions() {
        val a11yOk = QwenDiveAccessibilityService.isConnected
        val overlayOk = Settings.canDrawOverlays(this)
        val micOk = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        btnA11y.text = if (a11yOk) "✅ ${I18n.tr(this, "perm.ok")}" else I18n.tr(this, "perm.missing")
        btnOverlay.text = if (overlayOk) "✅ ${I18n.tr(this, "perm.ok")}" else I18n.tr(this, "perm.missing")
        btnMicPerm.text = if (micOk) "✅ ${I18n.tr(this, "perm.ok")}" else I18n.tr(this, "perm.missing")
    }

    private fun refreshWakeButton() {
        val running = FloatingOrbService.isRunning
        btnWake.text = I18n.tr(this, if (running) "btn.sleep" else "btn.wake")
        btnWake.setBackgroundColor(Color.parseColor(if (running) "#334155" else "#0284C7"))
    }

    private fun toggleFloatingOrb() {
        saveConfig()
        if (FloatingOrbService.isRunning) {
            stopService(Intent(this, FloatingOrbService::class.java))
        } else {
            if (!Settings.canDrawOverlays(this)) {
                startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
                return
            }
            val itn = Intent(this, FloatingOrbService::class.java)
            ContextCompat.startForegroundService(this, itn)
        }
        btnWake.postDelayed({ refreshWakeButton() }, 250L)
    }

    private fun refreshLogs() {
        val items = SessionLogBus.snapshot().takeLast(14)
        tvLog.text = if (items.isEmpty()) "Ready." else items.joinToString("\n")
    }
}
