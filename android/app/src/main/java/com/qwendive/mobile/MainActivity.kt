package com.qwendive.mobile

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Codex-styled Page-1 Control Console for QwenDive Mobile (No-Root Android):
 *   - Sticky matte-graphite Top Status Bar (#181818) with live status pill, permission counter,
 *     auto-update pill, one-tap `🌐 中文 / 🌐 EN` toggle, and collapsible Setup drawer.
 *   - Built-in background auto-updater (startup + 60s poll, SHA-256 verified APK download & one-tap install).
 *   - Zero-config hosted Beta setup: WebSocket URL hidden by default (collapsible Advanced toggle for
 *     self-hosters), and trial invite code pre-filled out of the box.
 *   - Codex conversation stream + centered floating status pill + sticky bottom Composer Pill (#222225)
 *     with sleek custom-painted gradient vector CTA button (`CtaActionButton`).
 */
class MainActivity : Activity() {

    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var updateLoopJob: Job? = null
    private var downloadJob: Job? = null

    // Top Status Bar (minimalist: Brand · Status · Update · Lang · Settings)
    private lateinit var lblTitle: TextView
    private lateinit var pillState: TextView
    private lateinit var pillUpdate: TextView
    private lateinit var btnLang: Button
    private lateinit var btnToggleSetup: Button

    // Subtle 1-line permission reminder (only visible when <3/3 perms AND Setup drawer is closed)
    private lateinit var permBanner: TextView

    // Auto-Update Banner (below Top Bar)
    private lateinit var updateBanner: LinearLayout
    private lateinit var lblUpdateTitle: TextView
    private lateinit var lblUpdateSub: TextView
    private lateinit var btnUpdateAction: Button

    // Collapsible Settings Drawer (tucked behind ⚙ — Invite Code, Permissions, Voice, Guide-Only)
    private lateinit var setupPanel: LinearLayout
    private lateinit var lblSubtitle: TextView
    private lateinit var lblGrpConn: TextView
    private lateinit var lblHostedBadge: TextView
    private lateinit var lblToken: TextView
    private lateinit var edToken: EditText
    private lateinit var lblTokenHint: TextView
    private lateinit var lblModel: TextView
    private lateinit var btnModelPick: Button
    private lateinit var chkTts: CheckBox
    private lateinit var btnVerify: Button
    private lateinit var btnSave: Button
    private lateinit var btnCheckUpd: Button
    private lateinit var lblVerifyResult: TextView

    private lateinit var lblGrpPerms: TextView
    private lateinit var lblA11y: TextView
    private lateinit var btnA11y: Button
    private lateinit var lblOverlay: TextView
    private lateinit var btnOverlay: Button
    private lateinit var lblMic: TextView
    private lateinit var btnMicPerm: Button

    // Codex Stream + Minimalist Single-Row Bottom Composer
    private lateinit var scrollView: ScrollView
    private lateinit var lblLogTitle: TextView
    private lateinit var feedContainer: LinearLayout
    private lateinit var lblStatusChip: TextView
    private lateinit var edQuickCmd: EditText
    private lateinit var btnWakeCta: CtaActionButton

    private var setupExpanded = false
    private var pendingStartOrbAfterMic = false

    // Auto-update state
    private var latestUpdate: UpdateInfo? = null
    private var downloadedApk: File? = null
    private var downloadPercent: Int = -1
    private var downloadFailed: Boolean = false
    private var pendingInstallAfterPerm: Boolean = false
    private var installingApk: Boolean = false

    private val logListener: (String) -> Unit = {
        runOnUiThread {
            refreshLogs()
            refreshWakeButton()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        @Suppress("DEPRECATION")
        window.setDecorFitsSystemWindows(false)
        buildUi()
        window.insetsController?.setSystemBarsAppearance(
            0,
            WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or
                WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS,
        )
        loadConfig()
        applyInitialSetupCollapse()
        applyLanguage()
        refreshPermissions()
        refreshWakeButton()
        refreshLogs()
        SessionLogBus.subscribe(logListener)
        startAutoUpdatePolling()
    }

    override fun onResume() {
        super.onResume()
        refreshPermissions()
        refreshWakeButton()
        val apk = downloadedApk
        if (pendingInstallAfterPerm && apk != null && apk.isFile && AppUpdater.hasInstallPermission(this)) {
            pendingInstallAfterPerm = false
            launchFastApkInstall(apk)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.action == AppUpdater.ACTION_INSTALL_COMMIT) {
            installingApk = false
            refreshUpdateBannerUi()
            val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
            when (status) {
                PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                    @Suppress("DEPRECATION")
                    val confirm = intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)
                    if (confirm != null) {
                        try {
                            startActivity(confirm)
                        } catch (_: Exception) {
                            downloadedApk?.let { AppUpdater.launchLegacyApkInstaller(this, it) }
                        }
                    }
                }
                PackageInstaller.STATUS_SUCCESS -> {
                    SessionLogBus.post("✅ Update installed")
                }
                PackageInstaller.STATUS_FAILURE_ABORTED -> {
                    SessionLogBus.post("Update installation canceled")
                }
                else -> {
                    val msg = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE).orEmpty()
                    SessionLogBus.post("⚠️ PackageInstaller status=$status $msg — falling back")
                    downloadedApk?.let { AppUpdater.launchLegacyApkInstaller(this, it) }
                }
            }
        }
    }

    override fun onDestroy() {
        SessionLogBus.unsubscribe(logListener)
        updateLoopJob?.cancel()
        downloadJob?.cancel()
        uiScope.cancel()
        super.onDestroy()
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun makePillDrawable(fillHex: String, strokeHex: String, radiusDp: Int = 12): GradientDrawable =
        GradientDrawable().apply {
            setColor(Color.parseColor(fillHex))
            setStroke(dp(1), Color.parseColor(strokeHex))
            cornerRadius = dp(radiusDp).toFloat()
        }

    private fun applyInitialSetupCollapse() {
        // Main home page always opens ultra-clean & minimalist; all config lives inside ⚙ drawer
        setupExpanded = false
        setupPanel.visibility = View.GONE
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

        val ivBrandLogo = ImageView(this).apply {
            setImageResource(R.drawable.ic_qwendive_logo)
            scaleType = ImageView.ScaleType.FIT_CENTER
        }
        topBar.addView(ivBrandLogo, LinearLayout.LayoutParams(dp(24), dp(24)).apply {
            marginEnd = dp(8)
        })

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

        pillUpdate = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#4ADE80"))
            paint.isFakeBoldText = true
            background = makePillDrawable("#182820", "#22543D", 10)
            setPadding(dp(8), dp(3), dp(8), dp(3))
            visibility = View.GONE
            setOnClickListener { onUpdateActionClicked() }
        }
        topBar.addView(pillUpdate)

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
                refreshUpdateBannerUi()
                syncRunningServiceConfig()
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

        // ---- 1b. Sleek Auto-Update Ready Banner (hidden until a newer version is detected) ----
        updateBanner = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = makePillDrawable("#15241D", "#22543D", 12)
            setPadding(dp(12), dp(9), dp(10), dp(9))
            visibility = View.GONE
        }
        val updTextCol = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        lblUpdateTitle = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_UI
            setTextColor(Color.parseColor("#ECFDF5"))
            paint.isFakeBoldText = true
        }
        lblUpdateSub = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#86EFAC"))
            setPadding(0, dp(2), 0, 0)
        }
        updTextCol.addView(lblUpdateTitle)
        updTextCol.addView(lblUpdateSub)
        updateBanner.addView(updTextCol, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
            marginEnd = dp(10)
        })

        btnUpdateAction = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            isAllCaps = false
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.WHITE)
            paint.isFakeBoldText = true
            background = makePillDrawable("#10B981", "#34D399", 10)
            minimumHeight = 0
            minHeight = 0
            minimumWidth = 0
            minWidth = 0
            setPadding(dp(12), dp(6), dp(12), dp(6))
            setOnClickListener { onUpdateActionClicked() }
        }
        updateBanner.addView(btnUpdateAction)
        root.addView(updateBanner, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { setMargins(dp(14), dp(10), dp(14), 0) })

        // ---- 1c. Subtle 1-line Permission Hint (only when <3/3 perms & Settings drawer closed) ----
        permBanner = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#E59838"))
            background = makePillDrawable("#221C14", "#4A381D", 10)
            setPadding(dp(12), dp(7), dp(12), dp(7))
            visibility = View.GONE
            setOnClickListener { toggleSetupPanel() }
        }
        root.addView(permBanner, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { setMargins(dp(14), dp(8), dp(14), 0) })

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

        // Card 1: Zero-Config Connection & Pre-Filled Invite Code
        val connCard = makeCard()
        lblGrpConn = makeSectionTitle()
        connCard.addView(lblGrpConn)

        lblHostedBadge = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#4ADE80"))
            paint.isFakeBoldText = true
            background = makePillDrawable("#16251E", "#22543D", 10)
            setPadding(dp(10), dp(6), dp(10), dp(6))
        }
        connCard.addView(lblHostedBadge, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { bottomMargin = dp(6) })

        lblToken = makeFieldLabel()
        edToken = makeEditText()
        connCard.addView(lblToken)
        connCard.addView(edToken)

        lblTokenHint = TextView(this).apply {
            typeface = UiTokens.FONT_FAMILY
            textSize = UiTokens.SIZE_CAPTION
            setTextColor(Color.parseColor("#8E8E93"))
            setPadding(dp(2), dp(4), dp(2), dp(4))
        }
        connCard.addView(lblTokenHint)

        lblModel = makeFieldLabel()
        btnModelPick = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            isAllCaps = false
            textSize = UiTokens.SIZE_UI
            gravity = Gravity.START or Gravity.CENTER_VERTICAL
            setBackgroundResource(R.drawable.bg_input_dark)
            setTextColor(Color.parseColor("#F5F5F5"))
            setPadding(dp(12), dp(9), dp(12), dp(9))
            setOnClickListener { cycleModelSelection() }
        }
        connCard.addView(lblModel)
        connCard.addView(btnModelPick, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { bottomMargin = dp(6) })

        chkTts = CheckBox(this).apply {
            typeface = UiTokens.FONT_FAMILY
            setTextColor(Color.parseColor("#D4D4D8"))
            textSize = UiTokens.SIZE_UI
            buttonTintList = ColorStateList(
                arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf()),
                intArrayOf(Color.parseColor("#4F7CFF"), Color.parseColor("#71717A")),
            )
        }
        connCard.addView(chkTts)

        val btnRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(8), 0, 0)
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
            setBackgroundResource(R.drawable.bg_btn_primary_rect)
            setTextColor(Color.WHITE)
            paint.isFakeBoldText = true
            setOnClickListener { saveConfig() }
        }
        btnRow.addView(btnVerify, LinearLayout.LayoutParams(0, dp(40), 1f).apply { marginEnd = dp(8) })
        btnRow.addView(btnSave, LinearLayout.LayoutParams(0, dp(40), 1f))
        connCard.addView(btnRow)

        btnCheckUpd = Button(this).apply {
            typeface = UiTokens.FONT_FAMILY
            isAllCaps = false
            textSize = UiTokens.SIZE_UI
            setBackgroundResource(R.drawable.bg_btn_ghost_dark)
            setTextColor(Color.parseColor("#ECECEC"))
            setPadding(dp(12), dp(8), dp(12), dp(8))
            setOnClickListener { manualCheckUpdate() }
        }
        connCard.addView(btnCheckUpd, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(8) })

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

        val (r1, t1, b1) = makePermRow { openAccessibilitySettingsWithGuide() }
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
            requestPermissions(perms.toTypedArray(), 101)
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

        // ---- 4. Ultra-Minimal Single-Row Bottom Composer Pill (#222225) ----
        val compOuter = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), 0, dp(14), dp(12))
        }
        val composer = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundResource(R.drawable.bg_composer_dark)
            setPadding(dp(16), dp(8), dp(8), dp(8))
        }

        edQuickCmd = EditText(this).apply {
            typeface = UiTokens.FONT_FAMILY
            setTextColor(Color.parseColor("#F5F5F5"))
            setHintTextColor(Color.parseColor("#7A7A82"))
            background = null
            textSize = UiTokens.SIZE_BODY
            inputType = InputType.TYPE_CLASS_TEXT
            isSingleLine = true
            maxLines = 1
            imeOptions = EditorInfo.IME_ACTION_SEND
            setPadding(dp(2), dp(6), dp(10), dp(6))
            setOnEditorActionListener { _, actionId, event ->
                val isEnter = event != null && event.keyCode == KeyEvent.KEYCODE_ENTER && event.action == KeyEvent.ACTION_DOWN
                if (actionId == EditorInfo.IME_ACTION_SEND || actionId == EditorInfo.IME_ACTION_DONE || isEnter) {
                    if (text.toString().trim().isNotEmpty()) {
                        dispatchComposerOrToggle()
                    }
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
        composer.addView(edQuickCmd, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))

        btnWakeCta = CtaActionButton(this).apply {
            setOnClickListener { dispatchComposerOrToggle() }
        }
        composer.addView(btnWakeCta, LinearLayout.LayoutParams(dp(34), dp(34)))

        compOuter.addView(composer)
        root.addView(compOuter)

        // Android 11-16 native Edge-to-Edge WindowInsets: keep Top Bar clear of status bar & Composer clear of gesture bar + IME!
        root.setOnApplyWindowInsetsListener { _, insets ->
            val sysBars = insets.getInsets(WindowInsets.Type.systemBars())
            val ime = insets.getInsets(WindowInsets.Type.ime())
            topBar.setPadding(dp(14), sysBars.top + dp(10), dp(10), dp(10))
            compOuter.setPadding(dp(14), 0, dp(14), maxOf(sysBars.bottom, ime.bottom) + dp(12))
            insets
        }

        setContentView(root)
        root.requestApplyInsets()
    }

    // ---- Auto-Updater Polling & One-Tap Install ----

    private fun startAutoUpdatePolling() {
        updateLoopJob?.cancel()
        updateLoopJob = uiScope.launch {
            delay(1500L)
            while (isActive) {
                checkUpdateOnce()
                delay(AppUpdater.CHECK_INTERVAL_MS)
            }
        }
    }

    private fun manualCheckUpdate() {
        btnCheckUpd.isEnabled = false
        lblVerifyResult.setTextColor(Color.parseColor("#9A9AA0"))
        lblVerifyResult.text = I18n.tr(this, "upd.checking")
        uiScope.launch {
            val found = withContext(Dispatchers.IO) { AppUpdater.fetchLatestUpdate(this@MainActivity) }
            btnCheckUpd.isEnabled = true
            if (found != null) {
                latestUpdate = found
                lblVerifyResult.setTextColor(Color.parseColor("#4ADE80"))
                lblVerifyResult.text = String.format(I18n.tr(this@MainActivity, "upd.found"), found.version)
                refreshUpdateBannerUi()
                startApkDownload(found)
            } else {
                lblVerifyResult.setTextColor(Color.parseColor("#4ADE80"))
                lblVerifyResult.text = String.format(I18n.tr(this@MainActivity, "upd.latest"), BuildConfig.VERSION_NAME)
            }
        }
    }

    private suspend fun checkUpdateOnce() {
        val found = withContext(Dispatchers.IO) { AppUpdater.fetchLatestUpdate(this@MainActivity) }
        if (found == null) return
        val prev = latestUpdate
        latestUpdate = found
        if (prev?.version != found.version) {
            downloadedApk = null
            downloadPercent = -1
            downloadFailed = false
            SessionLogBus.post(String.format(I18n.tr(this, "upd.log_found"), found.version))
            refreshUpdateBannerUi()
            startApkDownload(found)
        } else if (downloadedApk == null && downloadJob?.isActive != true && !downloadFailed) {
            startApkDownload(found)
        }
    }

    private fun startApkDownload(info: UpdateInfo) {
        if (downloadJob?.isActive == true) return
        downloadFailed = false
        downloadPercent = 0
        refreshUpdateBannerUi()
        downloadJob = uiScope.launch {
            try {
                val file = withContext(Dispatchers.IO) {
                    AppUpdater.downloadApk(this@MainActivity, info) { pct ->
                        runOnUiThread {
                            downloadPercent = pct
                            refreshUpdateBannerUi()
                        }
                    }
                }
                downloadedApk = file
                downloadPercent = 100
                downloadFailed = false
                SessionLogBus.post(String.format(I18n.tr(this@MainActivity, "upd.log_ready"), info.version))
                refreshUpdateBannerUi()
            } catch (e: Exception) {
                downloadFailed = true
                downloadPercent = -1
                SessionLogBus.post("⚠️ Update download failed: ${e.message}")
                refreshUpdateBannerUi()
            }
        }
    }

    private fun launchFastApkInstall(apk: File) {
        if (!AppUpdater.hasInstallPermission(this)) {
            pendingInstallAfterPerm = true
            AppUpdater.requestInstallPermission(this)
            Toast.makeText(this, I18n.tr(this, "upd.perm_hint"), Toast.LENGTH_LONG).show()
            return
        }
        if (installingApk) return
        installingApk = true
        refreshUpdateBannerUi()
        uiScope.launch {
            val committed = withContext(Dispatchers.IO) {
                AppUpdater.commitPackageInstallerSession(this@MainActivity, apk)
            }
            if (!committed) {
                installingApk = false
                refreshUpdateBannerUi()
                AppUpdater.launchLegacyApkInstaller(this@MainActivity, apk)
            }
        }
    }

    private fun onUpdateActionClicked() {
        val info = latestUpdate ?: return
        val apk = downloadedApk
        if (apk != null && apk.isFile) {
            launchFastApkInstall(apk)
            return
        }
        if (downloadJob?.isActive != true) {
            startApkDownload(info)
        }
    }

    private fun refreshUpdateBannerUi() {
        val info = latestUpdate
        if (info == null) {
            pillUpdate.visibility = View.GONE
            updateBanner.visibility = View.GONE
            return
        }
        pillUpdate.visibility = View.VISIBLE
        pillUpdate.text = "⬆ v${info.version}"
        updateBanner.visibility = View.VISIBLE
        lblUpdateTitle.text = String.format(I18n.tr(this, "upd.found"), info.version)
        when {
            installingApk -> {
                lblUpdateSub.text = String.format(I18n.tr(this, "upd.ready"), info.version)
                btnUpdateAction.text = "…"
                btnUpdateAction.isEnabled = false
            }
            downloadedApk?.isFile == true -> {
                lblUpdateSub.text = String.format(I18n.tr(this, "upd.ready"), info.version)
                btnUpdateAction.text = I18n.tr(this, "upd.btn_install")
                btnUpdateAction.isEnabled = true
            }
            downloadFailed -> {
                lblUpdateSub.text = I18n.tr(this, "upd.failed")
                btnUpdateAction.text = I18n.tr(this, "upd.btn_retry")
                btnUpdateAction.isEnabled = true
            }
            downloadPercent >= 0 -> {
                lblUpdateSub.text = String.format(I18n.tr(this, "upd.downloading"), info.version, downloadPercent)
                btnUpdateAction.text = "${I18n.tr(this, "upd.btn_downloading")} $downloadPercent%"
                btnUpdateAction.isEnabled = false
            }
            else -> {
                lblUpdateSub.text = info.releaseNotes.ifEmpty { "v${info.version}" }.take(64)
                btnUpdateAction.text = I18n.tr(this, "upd.btn_install")
                btnUpdateAction.isEnabled = true
            }
        }
    }

    private fun openAccessibilitySettingsWithGuide() {
        android.app.AlertDialog.Builder(this)
            .setTitle(I18n.tr(this, "a11y.guide_title"))
            .setMessage(I18n.tr(this, "a11y.guide_body"))
            .setPositiveButton(I18n.tr(this, "a11y.guide_ok")) { _, _ ->
                launchAccessibilitySettingsHighlight()
            }
            .setNegativeButton(I18n.tr(this, "a11y.guide_cancel"), null)
            .show()
    }

    private fun launchAccessibilitySettingsHighlight() {
        val intent = Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS).apply {
            // Standard Android Settings deep-link highlight extras (supported on AOSP / MIUI / HyperOS / OneUI)
            val componentStr = "$packageName/${QwenDiveAccessibilityService::class.java.name}"
            val args = Bundle().apply {
                putString(":settings:fragment_args_key", componentStr)
            }
            putExtra(":settings:fragment_args_key", componentStr)
            putExtra(":settings:show_fragment_args", args)
        }
        try {
            startActivity(intent)
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        }
    }

    private fun toggleSetupPanel() {
        setupExpanded = !setupExpanded
        setupPanel.visibility = if (setupExpanded) View.VISIBLE else View.GONE
        refreshPermissions()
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
                saveConfig(silent = true)
                if (!Settings.canDrawOverlays(this)) {
                    startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
                    return
                }
                startFloatingOrbServiceNow()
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

    private fun cycleModelSelection() {
        val list = AppConfig.getAvailableModels(this)
        val cur = AppConfig.getSelectedModel(this)
        val idx = list.indexOfFirst { it.equals(cur, ignoreCase = true) }
        val nxt = list[(if (idx >= 0) idx + 1 else 0) % list.size]
        AppConfig.setSelectedModel(this, nxt)
        refreshModelButton()
        SessionLogBus.post("🧠 Model selected: $nxt")
        syncRunningServiceConfig()
    }

    private fun refreshModelButton() {
        btnModelPick.text = "⚡ ${AppConfig.getSelectedModel(this)} ▾"
    }

    private fun loadConfig() {
        edToken.setText(AppConfig.getToken(this))
        chkTts.isChecked = AppConfig.isTtsEnabled(this)
        refreshModelButton()
        refreshHostedBadge()
    }

    private fun refreshHostedBadge() {
        lblHostedBadge.visibility = View.VISIBLE
        lblHostedBadge.text = I18n.tr(this, "hosted.ready")
        lblHostedBadge.setTextColor(Color.parseColor("#4ADE80"))
        lblHostedBadge.background = makePillDrawable("#16251E", "#22543D", 10)
    }

    private fun saveConfig(silent: Boolean = false) {
        AppConfig.setToken(this, edToken.text.toString())
        AppConfig.setTtsEnabled(this, chkTts.isChecked)
        edToken.setText(AppConfig.getToken(this))
        refreshHostedBadge()
        if (!silent) {
            lblVerifyResult.setTextColor(Color.parseColor("#4ADE80"))
            lblVerifyResult.text = I18n.tr(this, "msg.saved")
            SessionLogBus.post(I18n.tr(this, "msg.saved_log"))
        }
        syncRunningServiceConfig()
    }

    private fun verifyInvite() {
        saveConfig(silent = true)
        lblVerifyResult.setTextColor(Color.parseColor("#9A9AA0"))
        lblVerifyResult.text = I18n.tr(this, "msg.verifying")
        val srv = AppConfig.getServerUrl(this)
        val tok = AppConfig.getToken(this)
        val client = GatewayClient(this, object : GatewayEventSink {
            override fun onConnectionState(connected: Boolean, detail: String) = Unit
            override fun onStatusCaption(state: String, caption: String) = Unit
            override fun onAnnotate(
                x1: Float, y1: Float, x2: Float, y2: Float,
                label: String, kind: String, durationMs: Long,
                colorHex: String, fill: Boolean, closed: Boolean,
                strokeWidth: Float, points: List<Pair<Float, Float>>,
            ) = Unit
            override fun onCallout(x1: Float, y1: Float, x2: Float, y2: Float, title: String, text: String, circle: Boolean, durationMs: Long) = Unit
            override fun onSpeakText(text: String, lang: String) = Unit
        })
        uiScope.launch {
            val (ok, msg) = withContext(Dispatchers.IO) { client.verifyInviteCode(srv, tok) }
            lblVerifyResult.setTextColor(Color.parseColor(if (ok) "#4ADE80" else "#FCA5A5"))
            lblVerifyResult.text = (if (ok) "✅ " else "❌ ") + msg
        }
    }

    private fun applyLanguage() {
        lblTitle.text = I18n.tr(this, "bar.brand")
        lblSubtitle.text = I18n.tr(this, "subtitle")
        btnLang.text = I18n.tr(this, "lang.toggle")
        lblGrpConn.text = I18n.tr(this, "grp.conn")
        lblToken.text = I18n.tr(this, "lbl.token")
        lblTokenHint.text = I18n.tr(this, "token.prefilled")
        lblTokenHint.visibility = if (AppConfig.hasBuiltInToken()) View.VISIBLE else View.GONE
        lblModel.text = I18n.tr(this, "lbl.model")
        refreshModelButton()
        chkTts.text = I18n.tr(this, "chk.tts")
        btnVerify.text = I18n.tr(this, "btn.verify")
        btnSave.text = I18n.tr(this, "btn.save")
        btnCheckUpd.text = "${I18n.tr(this, "btn.check_upd")} (v${BuildConfig.VERSION_NAME.substringBefore("-")})"
        lblGrpPerms.text = I18n.tr(this, "grp.perms")
        lblA11y.text = I18n.tr(this, "perm.a11y")
        lblOverlay.text = I18n.tr(this, "perm.overlay")
        lblMic.text = I18n.tr(this, "perm.mic")
        edQuickCmd.hint = I18n.tr(this, "hint.quick_cmd")
        lblLogTitle.text = I18n.tr(this, "log.title")
        refreshHostedBadge()
        refreshPermissions()
        refreshWakeButton()
        refreshUpdateBannerUi()
    }

    private fun refreshPermissions() {
        val a11yOk = QwenDiveAccessibilityService.isConnected
        val overlayOk = Settings.canDrawOverlays(this)
        val micOk = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        btnA11y.text = if (a11yOk) "✅ ${I18n.tr(this, "perm.ok")}" else I18n.tr(this, "perm.missing")
        btnOverlay.text = if (overlayOk) "✅ ${I18n.tr(this, "perm.ok")}" else I18n.tr(this, "perm.missing")
        btnMicPerm.text = if (micOk) "✅ ${I18n.tr(this, "perm.ok")}" else I18n.tr(this, "perm.missing")
        val okCount = listOf(a11yOk, overlayOk, micOk).count { it }
        if (okCount < 3 && !setupExpanded) {
            permBanner.text = String.format(I18n.tr(this, "perm.banner"), okCount)
            permBanner.visibility = View.VISIBLE
        } else {
            permBanner.visibility = View.GONE
        }
    }

    private fun refreshWakeButton() {
        val running = FloatingOrbService.isRunning
        val hasText = edQuickCmd.text.toString().trim().isNotEmpty()
        btnWakeCta.mode = when {
            hasText -> "send"
            running -> "stop"
            else -> "start"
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

    private fun startFloatingOrbServiceNow() {
        val itn = Intent(this, FloatingOrbService::class.java)
        startForegroundService(itn)
        btnWakeCta.postDelayed({ refreshWakeButton() }, 250L)
    }

    private fun toggleFloatingOrb() {
        saveConfig(silent = true)
        if (FloatingOrbService.isRunning) {
            stopService(Intent(this, FloatingOrbService::class.java))
            btnWakeCta.postDelayed({ refreshWakeButton() }, 250L)
            return
        }
        if (!Settings.canDrawOverlays(this)) {
            startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
            return
        }
        val hasMic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
        if (!hasMic) {
            pendingStartOrbAfterMic = true
            val perms = mutableListOf(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                perms.add(Manifest.permission.POST_NOTIFICATIONS)
            }
            requestPermissions(perms.toTypedArray(), 102)
            return
        }
        startFloatingOrbServiceNow()
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        refreshPermissions()
        if (requestCode == 102 && pendingStartOrbAfterMic) {
            pendingStartOrbAfterMic = false
            if (Settings.canDrawOverlays(this) && !FloatingOrbService.isRunning) {
                startFloatingOrbServiceNow()
            }
        }
    }

    private fun refreshLogs() {
        feedContainer.removeAllViews()
        val items = SessionLogBus.snapshot().takeLast(20)
        if (items.isEmpty()) {
            feedContainer.addView(TextView(this).apply {
                typeface = UiTokens.FONT_FAMILY
                text = I18n.tr(this@MainActivity, "msg.ready")
                textSize = UiTokens.SIZE_UI
                setTextColor(Color.parseColor("#6E6E73"))
                setPadding(dp(4), dp(4), dp(4), dp(4))
            })
            return
        }
        for (line in items) {
            val isUser = line.contains("] 🎤 ") || line.contains("] ⌨️ ") || line.startsWith("🎤 ") || line.startsWith("⌨️ ")
            if (isUser) {
                val clean = line.substringAfter("] 🎤 ", line.substringAfter("] ⌨️ ", line.substringAfter("🎤 ", line.substringAfter("⌨️ ", line)))).trim()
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
