package com.qwendive.mobile

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.inputmethod.EditorInfo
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
 * Codex-styled Page-1 Control Console for QwenDive Mobile (No-Root Android):
 *   - Sticky matte-graphite Top Status Bar (#181818) with live status pill, permission counter,
 *     one-tap `🌐 中文 / 🌐 EN` toggle, and collapsible Setup drawer.
 *   - Codex conversation stream (right-aligned #263B70 user bubbles, muted #8E8E93 action rows).
 *   - Centered floating status pill + sticky bottom Codex Composer Pill (#222225) with amber
 *     safety chip and crisp white circular CTA button (#F5F5F5).
 */
class MainActivity : AppCompatActivity() {

    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    // Top Status Bar
    private lateinit var lblTitle: TextView
    private lateinit var pillState: TextView
    private lateinit var pillPerms: TextView
    private lateinit var btnLang: Button
    private lateinit var btnToggleSetup: Button

    // Collapsible Setup Panel (Gateway + 3-Step Permissions)
    private lateinit var setupPanel: LinearLayout
    private lateinit var lblSubtitle: TextView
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

    // Codex Stream + Bottom Composer
    private lateinit var scrollView: ScrollView
    private lateinit var lblLogTitle: TextView
    private lateinit var feedContainer: LinearLayout
    private lateinit var lblStatusChip: TextView
    private lateinit var edQuickCmd: EditText
    private lateinit var btnSafetyChip: TextView
    private lateinit var btnGuideChip: TextView
    private lateinit var btnWakeCta: Button

    private var setupExpanded = true

    private val logListener: (String) -> Unit = {
        runOnUiThread { refreshLogs() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        buildUi()
        loadConfig()
        applyLanguage()
        refreshPermissions()
        refreshWakeButton()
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

    private fun makePillDrawable(fillHex: String, strokeHex: String, radiusDp: Int = 12): GradientDrawable =
        GradientDrawable().apply {
            setColor(Color.parseColor(fillHex))
            setStroke(dp(1), Color.parseColor(strokeHex))
            cornerRadius = dp(radiusDp).toFloat()
        }

    private fun buildUi() {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#141414"))
        }

        // ---- 1. Integrated Codex Dark Top Status Bar (#181818) ----
        val topBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#181818"))
            setPadding(dp(14), dp(10), dp(10), dp(10))
        }

        lblTitle = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_TITLE
            setTextColor(Color.parseColor("#F5F5F5"))
            paint.isFakeBoldText = true
            setPadding(0, 0, dp(8), 0)
        }
        topBar.addView(lblTitle)

        pillState = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#9A9AA0"))
            paint.isFakeBoldText = true
            background = makePillDrawable("#202022", "#2C2C30", 10)
            setPadding(dp(8), dp(3), dp(8), dp(3))
        }
        topBar.addView(pillState, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { marginEnd = dp(6) })

        pillPerms = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#9A9AA0"))
            paint.isFakeBoldText = true
            background = makePillDrawable("#202022", "#2C2C30", 10)
            setPadding(dp(8), dp(3), dp(8), dp(3))
            setOnClickListener { toggleSetupPanel() }
        }
        topBar.addView(pillPerms)

        topBar.addView(View(this), LinearLayout.LayoutParams(0, 1, 1f))

        btnLang = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            isAllCaps = false
            setTextColor(Color.parseColor("#D4D4D8"))
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            minimumHeight = 0
            minHeight = 0
            minimumWidth = 0
            minWidth = 0
            setPadding(dp(10), dp(5), dp(10), dp(5))
            setOnClickListener {
                AppConfig.toggleLang(this@MainActivity)
                applyLanguage()
                refreshPermissions()
                refreshWakeButton()
            }
        }
        topBar.addView(btnLang, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { marginEnd = dp(6) })

        btnToggleSetup = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "⚙"
            textSize = UiTokens.SIZE_BODY
            isAllCaps = false
            setTextColor(Color.parseColor("#ECECEC"))
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            minimumHeight = 0
            minHeight = 0
            minimumWidth = 0
            minWidth = 0
            setPadding(dp(10), dp(5), dp(10), dp(5))
            setOnClickListener { toggleSetupPanel() }
        }
        topBar.addView(btnToggleSetup)
        root.addView(topBar)

        // Hairline divider under Top Status Bar
        root.addView(View(this).apply { setBackgroundColor(Color.parseColor("#262626")) },
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(1)))

        // ---- 2. Scrollable Middle Canvas (#141414) ----
        scrollView = ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#141414"))
            isFillViewport = true
        }
        val body = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(12), dp(14), dp(16))
        }

        // Collapsible Setup Drawer (Connection + 3-Step Permissions)
        setupPanel = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }

        lblSubtitle = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#8E8E93"))
            setPadding(dp(2), 0, dp(2), dp(8))
        }
        setupPanel.addView(lblSubtitle)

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

        chkTls = CheckBox(this).apply {
            typeface = UiTokens.FONT_FAMILY
            setTextColor(Color.parseColor("#D4D4D8"))
            textSize = UiTokens.SIZE_UI
        }
        chkTts = CheckBox(this).apply {
            typeface = UiTokens.FONT_FAMILY
            setTextColor(Color.parseColor("#D4D4D8"))
            textSize = UiTokens.SIZE_UI
        }
        connCard.addView(chkTls)
        connCard.addView(chkTts)

        val btnRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(6), 0, 0)
        }
        btnVerify = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            isAllCaps = false
            textSize = UiTokens.SIZE_UI
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            setTextColor(Color.parseColor("#ECECEC"))
            setOnClickListener { verifyInvite() }
        }
        btnSave = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            isAllCaps = false
            textSize = UiTokens.SIZE_UI
            setBackgroundResource(R.drawable.bg_btn_primary_white)
            setTextColor(Color.parseColor("#141414"))
            paint.isFakeBoldText = true
            setOnClickListener { saveConfig() }
        }
        btnRow.addView(btnVerify, LinearLayout.LayoutParams(0, dp(40), 1f).apply { marginEnd = dp(8) })
        btnRow.addView(btnSave, LinearLayout.LayoutParams(0, dp(40), 1f))
        connCard.addView(btnRow)

        lblVerifyResult = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_UI
            setTextColor(Color.parseColor("#9A9AA0"))
            setPadding(0, dp(6), 0, 0)
        }
        connCard.addView(lblVerifyResult)
        setupPanel.addView(connCard, cardParams(topDp = 0))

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
        setupPanel.addView(permCard, cardParams(topDp = 10))
        body.addView(setupPanel)

        // Codex Conversation / Activity Stream Section
        lblLogTitle = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#6E6E73"))
            paint.isFakeBoldText = true
            setPadding(dp(4), dp(14), dp(4), dp(6))
        }
        body.addView(lblLogTitle)

        feedContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(2), 0, dp(2), dp(8))
        }
        body.addView(feedContainer)

        scrollView.addView(body)
        root.addView(scrollView, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))

        // ---- 3. Centered Floating Status Pill above Bottom Composer (Codex Style!) ----
        val chipWrap = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(16), dp(4), dp(16), dp(6))
        }
        lblStatusChip = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#A1A1AA"))
            background = makePillDrawable("#1C1C1F", "#2E2E33", 14)
            setPadding(dp(14), dp(5), dp(14), dp(5))
        }
        chipWrap.addView(lblStatusChip)
        root.addView(chipWrap)

        // ---- 4. Bottom Sticky Codex Floating Composer Pill (#222225) ----
        val compOuter = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), 0, dp(14), dp(12))
        }
        val composer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundResource(R.drawable.bg_composer_dark)
            setPadding(dp(14), dp(10), dp(10), dp(8))
        }

        edQuickCmd = EditText(this).apply {
            typeface = UiTokens.FONT_FAMILY
            setTextColor(Color.parseColor("#F5F5F5"))
            setHintTextColor(Color.parseColor("#7A7A82"))
            background = null
            textSize = UiTokens.SIZE_BODY
            maxLines = 3
            imeOptions = EditorInfo.IME_ACTION_SEND
            setPadding(dp(2), dp(2), dp(2), dp(6))
            setOnEditorActionListener { _, actionId, _ ->
                if (actionId == EditorInfo.IME_ACTION_SEND) {
                    dispatchComposerOrToggle()
                    true
                } else {
                    false
                }
            }
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = refreshWakeButton()
                override fun afterTextChanged(s: Editable?) = Unit
            })
        }
        composer.addView(edQuickCmd)

        val compBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        btnSafetyChip = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_UI
            setTextColor(Color.parseColor("#E59838"))
            paint.isFakeBoldText = true
            setPadding(dp(6), dp(6), dp(10), dp(6))
            setOnClickListener {
                AppConfig.cycleSafetyMode(this@MainActivity)
                applySafetyAndGuideChips()
                syncRunningServiceConfig()
            }
        }
        compBar.addView(btnSafetyChip)

        btnGuideChip = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_UI
            setTextColor(Color.parseColor("#9A9AA0"))
            setPadding(dp(6), dp(6), dp(10), dp(6))
            setOnClickListener {
                AppConfig.setAnnotateOnly(this@MainActivity, !AppConfig.isAnnotateOnly(this@MainActivity))
                applySafetyAndGuideChips()
                syncRunningServiceConfig()
            }
        }
        compBar.addView(btnGuideChip)

        compBar.addView(View(this), LinearLayout.LayoutParams(0, 1, 1f))

        btnWakeCta = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            text = "▶"
            textSize = UiTokens.SIZE_BODY
            isAllCaps = false
            setBackgroundResource(R.drawable.bg_btn_primary_white)
            setTextColor(Color.parseColor("#141414"))
            paint.isFakeBoldText = true
            setPadding(0, 0, 0, 0)
            setOnClickListener { dispatchComposerOrToggle() }
        }
        compBar.addView(btnWakeCta, LinearLayout.LayoutParams(dp(36), dp(36)))

        composer.addView(compBar)
        compOuter.addView(composer)
        root.addView(compOuter)

        setContentView(root)
    }

    private fun toggleSetupPanel() {
        setupExpanded = !setupExpanded
        setupPanel.visibility = if (setupExpanded) View.VISIBLE else View.GONE
    }

    private fun syncRunningServiceConfig() {
        if (FloatingOrbService.isRunning) {
            val itn = Intent(this, FloatingOrbService::class.java).apply {
                action = FloatingOrbService.ACTION_SYNC_CONFIG
            }
            startService(itn)
        }
    }

    private fun dispatchComposerOrToggle() {
        val txt = edQuickCmd.text.toString().trim()
        if (txt.isNotEmpty()) {
            if (!FloatingOrbService.isRunning) {
                toggleFloatingOrb()
            }
            val itn = Intent(this, FloatingOrbService::class.java).apply {
                action = FloatingOrbService.ACTION_SEND_TEXT
                putExtra(FloatingOrbService.EXTRA_TEXT, txt)
            }
            startService(itn)
            edQuickCmd.setText("")
        } else {
            toggleFloatingOrb()
        }
    }

    private fun makeCard(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setBackgroundResource(R.drawable.bg_card_dark)
        setPadding(dp(14), dp(12), dp(14), dp(12))
    }

    private fun cardParams(topDp: Int = 10): LinearLayout.LayoutParams = LinearLayout.LayoutParams(
        LinearLayout.LayoutParams.MATCH_PARENT,
        LinearLayout.LayoutParams.WRAP_CONTENT,
    ).apply { topMargin = dp(topDp) }

    private fun makeSectionTitle(): TextView = TextView(this).apply {
        typeface = UiTokens.FONT_FAMILY
        textSize = UiTokens.SIZE_BODY
        setTextColor(Color.parseColor("#ECECEC"))
        paint.isFakeBoldText = true
        setPadding(0, 0, 0, dp(6))
    }

    private fun makeFieldLabel(): TextView = TextView(this).apply {
        typeface = UiTokens.FONT_FAMILY
        textSize = UiTokens.SIZE_CAPTION
        setTextColor(Color.parseColor("#8E8E93"))
        setPadding(0, dp(6), 0, dp(3))
    }

    private fun makeEditText(): EditText = EditText(this).apply {
        typeface = UiTokens.FONT_FAMILY
        setTextColor(Color.parseColor("#F5F5F5"))
        setHintTextColor(Color.parseColor("#6E6E73"))
        setBackgroundResource(R.drawable.bg_input_dark)
        setPadding(dp(10), dp(8), dp(10), dp(8))
        textSize = UiTokens.SIZE_UI
    }

    private fun makePermRow(onClick: () -> Unit): Triple<LinearLayout, TextView, Button> {
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(4), 0, dp(4))
        }
        val lbl = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_UI
            setTextColor(Color.parseColor("#D4D4D8"))
        }
        val btn = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            isAllCaps = false
            textSize = UiTokens.SIZE_CAPTION
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            setTextColor(Color.parseColor("#ECECEC"))
            minimumHeight = 0
            minHeight = 0
            setPadding(dp(10), dp(5), dp(10), dp(5))
            setOnClickListener { onClick() }
        }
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
        lblVerifyResult.setTextColor(Color.parseColor("#4ADE80"))
        lblVerifyResult.text = "✅ Saved"
        SessionLogBus.post("Settings saved")
        syncRunningServiceConfig()
    }

    private fun verifyInvite() {
        saveConfig()
        lblVerifyResult.setTextColor(Color.parseColor("#9A9AA0"))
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
            lblVerifyResult.setTextColor(Color.parseColor(if (ok) "#4ADE80" else "#FCA5A5"))
            lblVerifyResult.text = (if (ok) "✅ " else "❌ ") + msg
        }
    }

    private fun applySafetyAndGuideChips() {
        val sKey = when (AppConfig.getSafetyMode(this)) {
            "strict" -> "safety.strict"
            "auto" -> "safety.auto"
            else -> "safety.smart"
        }
        btnSafetyChip.text = I18n.tr(this, sKey)
        val guideOn = AppConfig.isAnnotateOnly(this)
        btnGuideChip.text = I18n.tr(this, if (guideOn) "guide.on" else "guide.off")
        btnGuideChip.setTextColor(Color.parseColor(if (guideOn) "#F5F5F5" else "#9A9AA0"))
    }

    private fun applyLanguage() {
        lblTitle.text = I18n.tr(this, "bar.brand")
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
        edQuickCmd.hint = I18n.tr(this, "hint.quick_cmd")
        lblLogTitle.text = I18n.tr(this, "log.title")
        applySafetyAndGuideChips()
        refreshWakeButton()
    }

    private fun refreshPermissions() {
        val a11yOk = QwenDiveAccessibilityService.isConnected
        val overlayOk = Settings.canDrawOverlays(this)
        val micOk = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        btnA11y.text = if (a11yOk) "✅ ${I18n.tr(this, "perm.ok")}" else I18n.tr(this, "perm.missing")
        btnOverlay.text = if (overlayOk) "✅ ${I18n.tr(this, "perm.ok")}" else I18n.tr(this, "perm.missing")
        btnMicPerm.text = if (micOk) "✅ ${I18n.tr(this, "perm.ok")}" else I18n.tr(this, "perm.missing")
        val okCount = listOf(a11yOk, overlayOk, micOk).count { it }
        pillPerms.text = "$okCount/3"
        if (okCount == 3) {
            pillPerms.setTextColor(Color.parseColor("#4ADE80"))
            pillPerms.background = makePillDrawable("#182820", "#22543D", 10)
        } else {
            pillPerms.setTextColor(Color.parseColor("#E59838"))
            pillPerms.background = makePillDrawable("#2A2218", "#5A4220", 10)
        }
    }

    private fun refreshWakeButton() {
        val running = FloatingOrbService.isRunning
        val hasText = edQuickCmd.text.toString().trim().isNotEmpty()
        btnWakeCta.text = when {
            hasText -> "↑"
            running -> "■"
            else -> "▶"
        }
        if (running) {
            pillState.text = "● ${I18n.tr(this, "bar.live")}"
            pillState.setTextColor(Color.parseColor("#4ADE80"))
            pillState.background = makePillDrawable("#182820", "#22543D", 10)
            lblStatusChip.text = I18n.tr(this, "status.live")
            lblStatusChip.setTextColor(Color.parseColor("#ECECEC"))
        } else {
            pillState.text = "● ${I18n.tr(this, "bar.standby")}"
            pillState.setTextColor(Color.parseColor("#9A9AA0"))
            pillState.background = makePillDrawable("#202022", "#2C2C30", 10)
            lblStatusChip.text = I18n.tr(this, "status.standby")
            lblStatusChip.setTextColor(Color.parseColor("#9A9AA0"))
        }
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
        btnWakeCta.postDelayed({ refreshWakeButton() }, 250L)
    }

    private fun refreshLogs() {
        feedContainer.removeAllViews()
        val items = SessionLogBus.snapshot().takeLast(20)
        if (items.isEmpty()) {
            feedContainer.addView(TextView(this).apply {
                typeface = UiTokens.FONT_FAMILY
                text = "▸ Ready."
                textSize = UiTokens.SIZE_UI
                setTextColor(Color.parseColor("#6E6E73"))
                setPadding(dp(4), dp(4), dp(4), dp(4))
            })
            return
        }
        for (line in items) {
            val isUser = line.contains("🎤 ") || line.contains("⌨️ ")
            if (isUser) {
                val clean = line.substringAfter("🎤 ", line.substringAfter("⌨️ ", line)).trim()
                val row = LinearLayout(this).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.END
                    setPadding(dp(44), dp(4), 0, dp(4))
                }
                val bubble = TextView(this).apply {
                    typeface = UiTokens.FONT_FAMILY
                    text = clean
                    textSize = UiTokens.SIZE_BODY
                    setTextColor(Color.parseColor("#F3F4F6"))
                    setBackgroundResource(R.drawable.bg_user_bubble)
                    setPadding(dp(14), dp(8), dp(14), dp(8))
                }
                row.addView(bubble)
                feedContainer.addView(row)
            } else {
                val tv = TextView(this).apply {
                    typeface = UiTokens.FONT_FAMILY
                    text = "▸ $line"
                    textSize = UiTokens.SIZE_UI
                    setTextColor(Color.parseColor("#8E8E93"))
                    setPadding(dp(4), dp(3), dp(4), dp(3))
                }
                feedContainer.addView(tv)
            }
        }
    }
}
