package com.qwendive.mobile

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.os.Build
import android.os.Bundle
import android.util.Base64
import android.util.DisplayMetrics
import android.util.Log
import android.view.Display
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.coroutines.resume
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * No-Root GLM-Phone Core Service for Android 11+ (API 30+):
 *  - Native AccessibilityService.takeScreenshot() (ZERO MediaProjection dialog nag!)
 *  - Live AccessibilityNodeInfo UI tree -> normalized [0..1000] `uia` nodes (compatible with Gateway `bind_actions`)
 *  - Atomic touch/gesture/text/navigation executor (`click`, `double_click`, `long_press`, `swipe`, `type`, `open_app`, `phone_op`, `wait`)
 */
class QwenDiveAccessibilityService : AccessibilityService() {

    private val screenshotExecutor = Executors.newSingleThreadExecutor()
    private val cancelFlag = AtomicBoolean(false)

    @Volatile
    private var lastFgPackage: String = ""

    @Volatile
    private var lastFgLabel: String = ""

    @Volatile
    private var lastScreenshotAtMs: Long = 0L

    private val nodeBoundsById = HashMap<String, Rect>()

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        Log.i(TAG, "QwenDiveAccessibilityService connected (No-Root Android mode ready)")
        SessionLogBus.post("Accessibility Service connected (No-Root ready)")
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        val pkg = event?.packageName?.toString()?.trim().orEmpty()
        if (pkg.isNotEmpty() && pkg != packageName && pkg != "com.android.systemui") {
            lastFgPackage = pkg
            lastFgLabel = resolveAppLabel(pkg)
        }
    }

    override fun onInterrupt() {
        cancelFlag.set(true)
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        screenshotExecutor.shutdownNow()
        super.onDestroy()
    }

    fun cancelCurrentBatch() {
        cancelFlag.set(true)
    }

    fun getScreenSize(): Pair<Int, Int> {
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val b = wm.currentWindowMetrics.bounds
            Pair(max(1, b.width()), max(1, b.height()))
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            wm.defaultDisplay.getRealMetrics(dm)
            Pair(max(1, dm.widthPixels), max(1, dm.heightPixels))
        }
    }

    private fun getNavigationBarInsetBottomPx(): Int {
        return try {
            val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                val insets = wm.currentWindowMetrics.windowInsets.getInsetsIgnoringVisibility(
                    android.view.WindowInsets.Type.navigationBars()
                )
                max(0, insets.bottom)
            } else {
                0
            }
        } catch (_: Exception) {
            0
        }
    }

    private fun resolveAppLabel(pkg: String): String {
        if (pkg.isEmpty()) return ""
        return try {
            val ai = packageManager.getApplicationInfo(pkg, 0)
            packageManager.getApplicationLabel(ai)?.toString()?.trim().orEmpty().ifEmpty { pkg }
        } catch (_: Exception) {
            pkg
        }
    }

    /**
     * Capture the current screen via Android 11+ No-Root AccessibilityService.takeScreenshot(),
     * temporarily hiding QwenDive's own floating overlay so Qwen4 sees the clean foreground app.
     */
    suspend fun captureScreenJpegBase64(maxLongEdge: Int = 1080, quality: Int = 78): String {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return ""
        val now = System.currentTimeMillis()
        val gap = now - lastScreenshotAtMs
        if (gap in 0..320) {
            delay(340L - gap)
        }
        FloatingOrbService.setOverlayVisibilityForCapture(false)
        delay(55L)
        return try {
            var b64 = takeScreenshotOnce(maxLongEdge, quality)
            if (b64.isEmpty()) {
                // Retry once after OEM rate-limit cooldown (~650ms on some Android 11-14 devices)
                delay(650L)
                b64 = takeScreenshotOnce(maxLongEdge, quality)
            }
            b64
        } finally {
            FloatingOrbService.setOverlayVisibilityForCapture(true)
        }
    }

    private suspend fun takeScreenshotOnce(maxLongEdge: Int, quality: Int): String {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return ""
        return withTimeoutOrNull(3500L) {
            suspendCancellableCoroutine { cont ->
                try {
                    takeScreenshot(
                        Display.DEFAULT_DISPLAY,
                        screenshotExecutor,
                        object : TakeScreenshotCallback {
                            override fun onSuccess(screenshot: ScreenshotResult) {
                                lastScreenshotAtMs = System.currentTimeMillis()
                                var hwBmp: Bitmap? = null
                                var swBmp: Bitmap? = null
                                var scaled: Bitmap? = null
                                try {
                                    hwBmp = Bitmap.wrapHardwareBuffer(screenshot.hardwareBuffer, screenshot.colorSpace)
                                    screenshot.hardwareBuffer.close()
                                    if (hwBmp == null) {
                                        if (cont.isActive) cont.resume("")
                                        return
                                    }
                                    swBmp = hwBmp.copy(Bitmap.Config.ARGB_8888, false)
                                    val w = swBmp.width
                                    val h = swBmp.height
                                    val longEdge = max(w, h)
                                    val outBmp = if (longEdge > maxLongEdge) {
                                        val ratio = maxLongEdge.toFloat() / longEdge.toFloat()
                                        scaled = Bitmap.createScaledBitmap(
                                            swBmp,
                                            max(1, (w * ratio).roundToInt()),
                                            max(1, (h * ratio).roundToInt()),
                                            true
                                        )
                                        scaled
                                    } else {
                                        swBmp
                                    }
                                    val baos = ByteArrayOutputStream()
                                    outBmp.compress(Bitmap.CompressFormat.JPEG, quality, baos)
                                    val b64 = Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP)
                                    if (cont.isActive) cont.resume(b64)
                                } catch (e: Exception) {
                                    Log.w(TAG, "Screenshot encode error: ${e.message}")
                                    if (cont.isActive) cont.resume("")
                                } finally {
                                    scaled?.recycle()
                                    swBmp?.recycle()
                                    hwBmp?.recycle()
                                }
                            }

                            override fun onFailure(errorCode: Int) {
                                Log.w(TAG, "takeScreenshot failed with code=$errorCode")
                                if (cont.isActive) cont.resume("")
                            }
                        }
                    )
                } catch (e: Exception) {
                    Log.w(TAG, "takeScreenshot threw: ${e.message}")
                    if (cont.isActive) cont.resume("")
                }
            }
        } ?: ""
    }

    private fun isImeOrSelfPackage(pkg: String): Boolean {
        if (pkg.isEmpty() || pkg == packageName || pkg == "com.android.systemui") return true
        val low = pkg.lowercase()
        return low.contains("inputmethod") || low.contains(".ime") || low.contains("keyboard") ||
            low.contains("gboard") || low.contains("sogou") || low.contains("iflytek")
    }

    private fun findBestAppRootNode(): AccessibilityNodeInfo? {
        val active = rootInActiveWindow
        val activePkg = active?.packageName?.toString()?.trim().orEmpty()
        var bestNode: AccessibilityNodeInfo? = null
        var bestScore = Long.MIN_VALUE
        try {
            val allWins = windows
            if (allWins != null) {
                val rect = Rect()
                for (w in allWins) {
                    if (w.type != AccessibilityWindowInfo.TYPE_APPLICATION) continue
                    val r = w.root ?: continue
                    val p = r.packageName?.toString()?.trim().orEmpty()
                    if (isImeOrSelfPackage(p)) continue
                    w.getBoundsInScreen(rect)
                    val area = max(0L, rect.width().toLong()) * max(0L, rect.height().toLong())
                    var score = area
                    if (w.isFocused) score += 50_000_000L
                    if (w.isActive) score += 30_000_000L
                    if (lastFgPackage.isNotEmpty() && p == lastFgPackage) score += 80_000_000L
                    if (score > bestScore) {
                        bestScore = score
                        bestNode = r
                    }
                }
            }
        } catch (_: Exception) {
        }
        if (bestNode != null) return bestNode
        if (active != null && !isImeOrSelfPackage(activePkg)) {
            return active
        }
        return active
    }

    /**
     * Build the Gateway-compatible `win_ctx` JSON including normalized [0..1000] Accessibility UI controls.
     */
    fun buildWindowContext(includeInstalledApps: Boolean = false, queryHint: String = ""): JSONObject {
        val (sw, sh) = getScreenSize()
        val uiaArray = JSONArray()
        nodeBoundsById.clear()

        val root = findBestAppRootNode()
        val fgPkg = root?.packageName?.toString()?.trim().takeUnless { isImeOrSelfPackage(it.orEmpty()) }
            ?: lastFgPackage
        val fgTitle = resolveAppLabel(fgPkg).ifEmpty { lastFgLabel }

        if (root != null) {
            val collected = ArrayList<JSONObject>()
            val budget = intArrayOf(0)
            val deadlineMs = System.currentTimeMillis() + 450L
            collectUiNodes(root, sw, sh, collected, depth = 0, visitedCounter = budget, deadlineMs = deadlineMs)
            for (obj in collected) {
                uiaArray.put(obj)
            }
        }

        val navBottomPx = getNavigationBarInsetBottomPx()
        val hasNavBar = navBottomPx >= 48
        val safeBottomY = if (hasNavBar) {
            (((sh - navBottomPx).toFloat() / sh.toFloat()) * 1000f).roundToInt().coerceIn(860, 990)
        } else {
            988
        }

        val ctx = JSONObject().apply {
            put("client_os", "android")
            put("screen_w", sw)
            put("screen_h", sh)
            put("has_nav_bar", hasNavBar)
            put("safe_bottom_y", safeBottomY)
            put("foreground_app", fgPkg)
            put("foreground_title", fgTitle)
            put("uipi_blocked", false)
            put("open_windows", JSONArray().apply {
                if (fgPkg.isNotEmpty()) put("$fgPkg | $fgTitle")
            })
            put("uia", uiaArray)
        }
        if (includeInstalledApps) {
            val apps = AppCatalog.getInstalledApps(this)
            val ranked = AppCatalog.rankAppsForContext(apps, queryHint = queryHint, limit = 96)
            val appArr = JSONArray()
            for (lbl in ranked) {
                appArr.put(lbl)
            }
            ctx.put("installed_apps", appArr)
        }
        return ctx
    }

    private fun collectUiNodes(
        node: AccessibilityNodeInfo,
        sw: Int,
        sh: Int,
        out: MutableList<JSONObject>,
        depth: Int,
        visitedCounter: IntArray = intArrayOf(0),
        deadlineMs: Long = Long.MAX_VALUE,
    ) {
        if (out.size >= 60 || depth > 24 || visitedCounter[0] >= 650 || System.currentTimeMillis() > deadlineMs) return
        visitedCounter[0]++
        val rect = Rect()
        node.getBoundsInScreen(rect)
        val onScreen = rect.right > 0 && rect.bottom > 0 && rect.left < sw && rect.top < sh
        val validBox = rect.width() >= 12 && rect.height() >= 12 && onScreen

        // Skip subtrees completely off-screen (unless root), but DO NOT abort container recursion solely
        // because an intermediate OEM/custom wrapper reports `isVisibleToUser=false` while its children are visible!
        if (depth > 0 && rect.width() > 0 && rect.height() > 0 && !onScreen) return

        val text = node.text?.toString()?.trim().orEmpty()
        val desc = node.contentDescription?.toString()?.trim().orEmpty()
        val hint = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) node.hintText?.toString()?.trim().orEmpty() else ""
        val label = when {
            text.isNotEmpty() -> text
            desc.isNotEmpty() -> desc
            hint.isNotEmpty() -> hint
            else -> ""
        }.replace('\n', ' ').take(48)

        val cls = node.className?.toString().orEmpty()
        val isEditable = isNodeEditable(node)
        val isInteractive = node.isClickable || isEditable || node.isCheckable || node.isLongClickable

        if (validBox && node.isVisibleToUser && (isInteractive || label.isNotEmpty())) {
            val id = "u${out.size + 1}"
            val x1 = ((rect.left.toFloat() / sw) * 1000f).roundToInt().coerceIn(0, 1000)
            val y1 = ((rect.top.toFloat() / sh) * 1000f).roundToInt().coerceIn(0, 1000)
            val x2 = ((rect.right.toFloat() / sw) * 1000f).roundToInt().coerceIn(0, 1000)
            val y2 = ((rect.bottom.toFloat() / sh) * 1000f).roundToInt().coerceIn(0, 1000)
            val cx = (x1 + x2) / 2
            val cy = (y1 + y2) / 2
            val role = when {
                isEditable -> "Input"
                cls.contains("Button", true) -> "Button"
                cls.contains("CheckBox", true) || cls.contains("Switch", true) -> "Toggle"
                node.isClickable -> "Button"
                else -> "Text"
            }
            if (label.isNotEmpty() || isEditable) {
                nodeBoundsById[id] = Rect(rect)
                out.add(
                    JSONObject().apply {
                        put("id", id)
                        put("t", role)
                        put("n", label.ifEmpty { if (isEditable) "TextField" else role })
                        put("x", cx)
                        put("y", cy)
                        put("bbox", JSONArray().apply { put(x1); put(y1); put(x2); put(y2) })
                    }
                )
            }
        }

        for (i in 0 until node.childCount) {
            if (out.size >= 60 || visitedCounter[0] >= 650 || System.currentTimeMillis() > deadlineMs) break
            val child = node.getChild(i) ?: continue
            collectUiNodes(child, sw, sh, out, depth + 1, visitedCounter, deadlineMs)
        }
    }

    /**
     * Execute a Gateway action batch atomically on Android (GLM-Phone No-Root workflow).
     */
    suspend fun executeBatch(actions: JSONArray): JSONObject {
        cancelFlag.set(false)
        val (sw, sh) = getScreenSize()
        val details = ArrayList<String>()
        var allOk = true
        var lastError = ""
        var launchCandidates: List<String> = emptyList()
        var launchHints: List<String> = emptyList()

        for (i in 0 until actions.length()) {
            if (cancelFlag.get()) {
                allOk = false
                lastError = "aborted"
                break
            }
            val a = actions.optJSONObject(i) ?: continue
            val act = a.optString("act", "").trim().lowercase()
            when (act) {
                "open_app", "focus_window" -> {
                    val app = a.optString("app", "").trim()
                    val out = AppCatalog.launch(this, app)
                    details.add(out.detail)
                    if (!out.ok) {
                        allOk = false
                        lastError = out.detail
                        launchCandidates = out.candidates
                        launchHints = out.installedHints
                        break
                    }
                    delay(850L)
                }

                "click", "click_text" -> {
                    val (px, py) = if (act == "click_text") {
                        resolveTextPoint(a.optString("text", ""), a, sw, sh)
                    } else {
                        resolvePoint(a, sw, sh)
                    }
                    val ok = dispatchTap(px, py, durationMs = 75L)
                    details.add("tap($px,$py)=$ok")
                    if (!ok) {
                        allOk = false
                        lastError = "Tap gesture rejected at ($px,$py)"
                        break
                    }
                    delay(260L)
                }

                "double_click" -> {
                    val (px, py) = resolvePoint(a, sw, sh)
                    val ok1 = dispatchTap(px, py, 60L)
                    delay(75L)
                    val ok2 = dispatchTap(px, py, 60L)
                    details.add("double_tap($px,$py)=${ok1 && ok2}")
                    delay(240L)
                }

                "long_press", "mouse_hold" -> {
                    val (px, py) = resolvePoint(a, sw, sh)
                    val dur = a.optInt("duration_ms", 650).coerceIn(350, 3000).toLong()
                    val ok = dispatchTap(px, py, dur)
                    details.add("long_press($px,$py,${dur}ms)=$ok")
                    delay(280L)
                }

                "swipe", "drag" -> {
                    val x1 = normToPx(a.optDouble("x", a.optDouble("x1", 500.0)), sw)
                    val y1 = normToPx(a.optDouble("y", a.optDouble("y1", 750.0)), sh)
                    val x2 = normToPx(a.optDouble("x2", 500.0), sw)
                    val y2 = normToPx(a.optDouble("y2", 250.0), sh)
                    val dur = a.optInt("duration_ms", 360).coerceIn(120, 2000).toLong()
                    val ok = dispatchSwipe(x1, y1, x2, y2, dur)
                    details.add("swipe($x1,$y1->$x2,$y2)=$ok")
                    delay(320L)
                }

                "scroll" -> {
                    val cx = normToPx(a.optDouble("x", 500.0), sw)
                    val dy = a.optInt("dy", -450)
                    // Negative dy = scroll down -> finger drags UP
                    val y1 = if (dy < 0) (sh * 0.76f) else (sh * 0.28f)
                    val y2 = if (dy < 0) (sh * 0.26f) else (sh * 0.78f)
                    val ok = dispatchSwipe(cx, y1, cx, y2, 340L)
                    details.add("scroll(dy=$dy)=$ok")
                    delay(300L)
                }

                "type" -> {
                    val text = a.optString("text", "")
                    val clickFirst = a.optBoolean("click_first", true)
                    val clear = a.optBoolean("clear", false)
                    val pressEnter = a.optBoolean("press_enter", false)
                    val hasCoords = a.has("x") && a.has("y")
                    val tapPt = if (hasCoords) resolvePoint(a, sw, sh) else null

                    // Guard empty type(text="") when not clearing or pressing Enter: simply focus the field if requested
                    if (text.isEmpty() && !clear && !pressEnter) {
                        if (clickFirst && tapPt != null) {
                            dispatchTap(tapPt.first, tapPt.second, 70L)
                            delay(220L)
                        }
                        details.add("type(empty_focus_only)=true")
                        continue
                    }

                    // Focus-preserving check: if an editable EditText ALREADY holds input focus (e.g. Step 1
                    // clicked a fake search pill and opened a dedicated search screen with an auto-focused EditText!),
                    // only tap (x, y) when (x, y) actually hits a DIFFERENT editable field — otherwise tapping stale
                    // coordinates would steal focus away from the real input box!
                    val existingFocused = findCurrentlyFocusedEditable()
                    val hitAtTap = if (tapPt != null) findEditableAtPoint(tapPt.first, tapPt.second) else null
                    val shouldTap = clickFirst && tapPt != null && (
                        existingFocused == null || (hitAtTap != null && hitAtTap != existingFocused)
                    )
                    if (shouldTap) {
                        val pt = tapPt!!
                        dispatchTap(pt.first, pt.second, 70L)
                        delay(240L)
                    }
                    var ok = injectTextIntoFocusedNode(text, clear = clear, pressEnter = pressEnter, tapPt = tapPt)
                    if (!ok) {
                        // Search activities / WebView / custom chat inputs often take 250-600ms to mount their EditText after a tap
                        for (waitMs in longArrayOf(240L, 380L)) {
                            delay(waitMs)
                            ok = injectTextIntoFocusedNode(text, clear = clear, pressEnter = pressEnter, tapPt = tapPt)
                            if (ok) break
                        }
                    }
                    details.add("type(len=${text.length},enter=$pressEnter)=$ok")
                    if (!ok) {
                        allOk = false
                        lastError = "No editable input box focused for typing"
                        break
                    }
                    delay(220L)
                }

                "phone_op" -> {
                    val op = a.optString("op", "").trim().lowercase()
                    val ok = executePhoneOp(op)
                    details.add("phone_op($op)=$ok")
                    delay(380L)
                }

                "browser_op" -> {
                    val op = a.optString("op", "").trim().lowercase()
                    if (op == "back") {
                        performGlobalAction(GLOBAL_ACTION_BACK)
                        details.add("back")
                        delay(320L)
                    } else if (op == "goto" && a.optString("url", "").isNotEmpty()) {
                        AppCatalog.launch(this, a.optString("url"))
                        details.add("goto")
                        delay(800L)
                    }
                }

                "wait" -> {
                    val ms = a.optInt("ms", 600).coerceIn(100, 5000).toLong()
                    delay(ms)
                    details.add("wait(${ms}ms)")
                }

                else -> details.add("skip($act)")
            }
        }

        // Brief post-action settle then capture fresh screenshot + UI tree within bounded timeout
        // so slow app launches / OEM screenshot rate-limits can NEVER cause 18s Gateway client_timeout!
        delay(240L)
        val freshB64 = withTimeoutOrNull(4500L) { captureScreenJpegBase64() } ?: ""
        val freshCtx = buildWindowContext(includeInstalledApps = !allOk && launchHints.isNotEmpty())

        return JSONObject().apply {
            put("ok", allOk)
            put("detail", details.joinToString("; "))
            if (lastError.isNotEmpty()) put("error", lastError)
            if (launchCandidates.isNotEmpty()) {
                put("candidates", JSONArray(launchCandidates))
            }
            if (launchHints.isNotEmpty()) {
                put("installed_hints", JSONArray(launchHints))
            }
            if (freshB64.isNotEmpty()) put("image_b64", freshB64)
            put("win_ctx", freshCtx)
        }
    }

    private fun resolvePoint(action: JSONObject, sw: Int, sh: Int): Pair<Float, Float> {
        val tid = action.optString("target_id", "").trim().removePrefix("#")
        if (tid.isNotEmpty()) {
            nodeBoundsById[tid]?.let { r ->
                return Pair(r.exactCenterX().coerceIn(2f, sw - 2f), r.exactCenterY().coerceIn(2f, sh - 2f))
            }
        }
        val px = normToPx(action.optDouble("x", 500.0), sw)
        var py = normToPx(action.optDouble("y", 500.0), sh)
        // Guard against accidental clicks inside the Android 3-button system navigation bar
        // (Home / Back / Recents), which ejects the user out of the active app to launcher!
        val navBottomPx = getNavigationBarInsetBottomPx()
        if (navBottomPx >= 48) {
            val safeMaxY = (sh - navBottomPx - 8).toFloat().coerceAtLeast(sh * 0.84f)
            if (py > safeMaxY) {
                py = safeMaxY
            }
        }
        return Pair(px, py)
    }

    private fun normToPx(norm: Double, maxDim: Int): Float =
        ((norm / 1000.0) * maxDim).toFloat().coerceIn(2f, max(2, maxDim - 2).toFloat())

    private suspend fun dispatchTap(x: Float, y: Float, durationMs: Long): Boolean {
        val path = Path().apply { moveTo(x, y) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs.coerceAtLeast(30L))
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        return dispatchGestureAwait(gesture)
    }

    private suspend fun dispatchSwipe(x1: Float, y1: Float, x2: Float, y2: Float, durationMs: Long): Boolean {
        val path = Path().apply {
            moveTo(x1, y1)
            lineTo(x2, y2)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs.coerceAtLeast(80L))
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        return dispatchGestureAwait(gesture)
    }

    private fun resolveTextPoint(needle: String, action: JSONObject, sw: Int, sh: Int): Pair<Float, Float> {
        val q = needle.trim()
        if (q.isNotEmpty()) {
            val root = findBestAppRootNode()
            val hitRect = root?.let { findNodeRectByText(it, q, sw, sh) }
            if (hitRect != null) {
                return Pair(hitRect.exactCenterX().coerceIn(2f, sw - 2f), hitRect.exactCenterY().coerceIn(2f, sh - 2f))
            }
        }
        return resolvePoint(action, sw, sh)
    }

    private fun findNodeRectByText(node: AccessibilityNodeInfo, needle: String, sw: Int, sh: Int, depth: Int = 0): Rect? {
        if (depth > 16 || !node.isVisibleToUser) return null
        val t = node.text?.toString()?.trim().orEmpty()
        val d = node.contentDescription?.toString()?.trim().orEmpty()
        if (t.equals(needle, ignoreCase = true) || d.equals(needle, ignoreCase = true) ||
            (needle.length >= 2 && (t.contains(needle, ignoreCase = true) || d.contains(needle, ignoreCase = true)))
        ) {
            val r = Rect()
            node.getBoundsInScreen(r)
            if (r.width() >= 10 && r.height() >= 10 && r.right > 0 && r.bottom > 0 && r.left < sw && r.top < sh) {
                return r
            }
        }
        for (i in 0 until node.childCount) {
            val c = node.getChild(i) ?: continue
            findNodeRectByText(c, needle, sw, sh, depth + 1)?.let { return it }
        }
        return null
    }

    private suspend fun dispatchGestureAwait(gesture: GestureDescription, timeoutMs: Long = 3500L): Boolean =
        withTimeoutOrNull(timeoutMs) {
            suspendCancellableCoroutine { cont ->
                val started = dispatchGesture(
                    gesture,
                    object : GestureResultCallback() {
                        override fun onCompleted(gestureDescription: GestureDescription?) {
                            if (cont.isActive) cont.resume(true)
                        }

                        override fun onCancelled(gestureDescription: GestureDescription?) {
                            if (cont.isActive) cont.resume(false)
                        }
                    },
                    null
                )
                if (!started && cont.isActive) cont.resume(false)
            }
        } ?: false

    private fun isNodeEditable(node: AccessibilityNodeInfo): Boolean {
        val cls = node.className?.toString().orEmpty()
        if (node.isEditable || cls.contains("EditText", ignoreCase = true) || cls.contains("AutoComplete", ignoreCase = true)) {
            return true
        }
        return try {
            node.actionList.any {
                it.id == AccessibilityNodeInfo.ACTION_SET_TEXT || it.id == AccessibilityNodeInfo.ACTION_PASTE
            }
        } catch (_: Exception) {
            false
        }
    }

    private fun candidateAppRoots(): List<AccessibilityNodeInfo> {
        val roots = ArrayList<AccessibilityNodeInfo>()
        findBestAppRootNode()?.let { roots.add(it) }
        val active = rootInActiveWindow
        if (active != null && roots.none { it == active }) roots.add(active)
        try {
            val allWins = windows
            if (allWins != null) {
                for (w in allWins) {
                    if (w.type != AccessibilityWindowInfo.TYPE_APPLICATION) continue
                    val r = w.root ?: continue
                    val pkg = r.packageName?.toString()?.trim().orEmpty()
                    if (!isImeOrSelfPackage(pkg) && roots.none { it == r }) {
                        roots.add(r)
                    }
                }
            }
        } catch (_: Exception) {
        }
        return roots
    }

    private fun collectEditableNodes(
        node: AccessibilityNodeInfo,
        out: MutableList<AccessibilityNodeInfo>,
        depth: Int = 0,
        visitedCounter: IntArray = intArrayOf(0),
        deadlineMs: Long = Long.MAX_VALUE,
    ) {
        if (depth > 32 || out.size >= 32 || visitedCounter[0] >= 800 || System.currentTimeMillis() > deadlineMs) return
        visitedCounter[0]++
        if (isNodeEditable(node)) {
            val r = Rect()
            node.getBoundsInScreen(r)
            if (r.width() >= 8 && r.height() >= 8) {
                out.add(node)
            }
        }
        for (i in 0 until node.childCount) {
            if (out.size >= 32 || visitedCounter[0] >= 800 || System.currentTimeMillis() > deadlineMs) break
            val c = node.getChild(i) ?: continue
            collectEditableNodes(c, out, depth + 1, visitedCounter, deadlineMs)
        }
    }

    private fun findDeepestNodeAtPoint(
        node: AccessibilityNodeInfo,
        ix: Int,
        iy: Int,
        depth: Int = 0,
        visitedCounter: IntArray = intArrayOf(0),
        deadlineMs: Long = Long.MAX_VALUE,
    ): AccessibilityNodeInfo? {
        if (depth > 32 || visitedCounter[0] >= 800 || System.currentTimeMillis() > deadlineMs) return null
        visitedCounter[0]++
        val r = Rect()
        node.getBoundsInScreen(r)
        if (!r.contains(ix, iy)) return null
        var bestChild: AccessibilityNodeInfo? = null
        for (i in 0 until node.childCount) {
            val c = node.getChild(i) ?: continue
            val hit = findDeepestNodeAtPoint(c, ix, iy, depth + 1, visitedCounter, deadlineMs)
            if (hit != null) bestChild = hit
        }
        if (bestChild != null) return bestChild
        return if (node.isFocusable || node.isClickable || isNodeEditable(node)) node else null
    }

    private fun findCurrentlyFocusedEditable(): AccessibilityNodeInfo? {
        try {
            val svcFocus = findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            if (svcFocus != null) {
                val pkg = svcFocus.packageName?.toString().orEmpty()
                if (!isImeOrSelfPackage(pkg) && isNodeEditable(svcFocus)) return svcFocus
            }
        } catch (_: Exception) {
        }
        for (r in candidateAppRoots()) {
            val f = r.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            if (f != null && isNodeEditable(f)) return f
        }
        return null
    }

    private fun findEditableAtPoint(px: Float, py: Float): AccessibilityNodeInfo? {
        val ix = px.roundToInt()
        val iy = py.roundToInt()
        val edits = ArrayList<AccessibilityNodeInfo>()
        val counter = intArrayOf(0)
        val deadline = System.currentTimeMillis() + 350L
        for (r in candidateAppRoots()) {
            collectEditableNodes(r, edits, visitedCounter = counter, deadlineMs = deadline)
        }
        val rBox = Rect()
        return edits.firstOrNull { n ->
            n.getBoundsInScreen(rBox)
            rBox.contains(ix, iy)
        }
    }

    private fun findBestEditableNode(tapPt: Pair<Float, Float>?): AccessibilityNodeInfo? {
        // 1. Service-level cross-window input focus (most reliable when soft keyboard / OEM overlays are active!)
        try {
            val svcFocus = findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            if (svcFocus != null) {
                val pkg = svcFocus.packageName?.toString().orEmpty()
                if (!isImeOrSelfPackage(pkg) && isNodeEditable(svcFocus)) return svcFocus
            }
        } catch (_: Exception) {
        }
        val edits = ArrayList<AccessibilityNodeInfo>()
        val counter = intArrayOf(0)
        val deadline = System.currentTimeMillis() + 450L
        val roots = candidateAppRoots()
        for (r in roots) {
            val f = r.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            if (f != null && isNodeEditable(f)) return f
            collectEditableNodes(r, edits, visitedCounter = counter, deadlineMs = deadline)
        }
        if (edits.isNotEmpty()) {
            if (tapPt != null) {
                val rBox = Rect()
                val ix = tapPt.first.roundToInt()
                val iy = tapPt.second.roundToInt()
                edits.firstOrNull { n ->
                    n.getBoundsInScreen(rBox)
                    rBox.contains(ix, iy)
                }?.let { return it }
                return edits.minByOrNull { n ->
                    n.getBoundsInScreen(rBox)
                    val dx = rBox.exactCenterX() - tapPt.first
                    val dy = rBox.exactCenterY() - tapPt.second
                    dx * dx + dy * dy
                }
            }
            return edits.firstOrNull()
        }
        // 2. Custom-editor fallback: accept framework-focused non-IME node OR deepest focusable/clickable node at tapPt
        try {
            val svcFocus = findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            if (svcFocus != null && !isImeOrSelfPackage(svcFocus.packageName?.toString().orEmpty())) {
                return svcFocus
            }
        } catch (_: Exception) {
        }
        if (tapPt != null) {
            val ix = tapPt.first.roundToInt()
            val iy = tapPt.second.roundToInt()
            val hitCounter = intArrayOf(0)
            val hitDeadline = System.currentTimeMillis() + 300L
            for (r in roots) {
                findDeepestNodeAtPoint(r, ix, iy, visitedCounter = hitCounter, deadlineMs = hitDeadline)?.let { return it }
            }
        }
        return null
    }

    /**
     * Inject Unicode text directly via Accessibility ACTION_SET_TEXT with automatic Clipboard+PASTE fallback
     * so Chinese & English input works out-of-the-box with ZERO ADBKeyboard installation!
     */
    private fun injectTextIntoFocusedNode(
        text: String,
        clear: Boolean,
        pressEnter: Boolean,
        tapPt: Pair<Float, Float>? = null,
    ): Boolean {
        val target = findBestEditableNode(tapPt) ?: return false
        if (!target.isFocused) {
            target.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
            target.performAction(AccessibilityNodeInfo.ACTION_CLICK)
        }

        val existing = if (clear) "" else (target.text?.toString() ?: "")
        val combined = if (clear || existing.isEmpty()) text else "$existing$text"

        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, combined)
        }
        var ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)

        if (!ok) {
            // Fallback: Clipboard + ACTION_PASTE for custom WebView/Compose/Flutter inputs
            try {
                if (clear && !target.text.isNullOrEmpty()) {
                    val sel = Bundle().apply {
                        putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, 0)
                        putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, target.text.length)
                    }
                    target.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, sel)
                }
                val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                cm.setPrimaryClip(ClipData.newPlainText("QwenDive", text))
                ok = target.performAction(AccessibilityNodeInfo.ACTION_PASTE)
            } catch (_: Exception) {
                ok = false
            }
        }

        if (ok && pressEnter && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            target.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
        }
        return ok
    }

    private fun executePhoneOp(op: String): Boolean {
        val action = when (op) {
            "back" -> GLOBAL_ACTION_BACK
            "home" -> GLOBAL_ACTION_HOME
            "recents", "overview" -> GLOBAL_ACTION_RECENTS
            "notifications" -> GLOBAL_ACTION_NOTIFICATIONS
            "quick_settings" -> GLOBAL_ACTION_QUICK_SETTINGS
            "lock", "lock_screen" -> GLOBAL_ACTION_LOCK_SCREEN
            else -> return false
        }
        return performGlobalAction(action)
    }

    companion object {
        private const val TAG = "QwenDiveA11y"

        @Volatile
        var instance: QwenDiveAccessibilityService? = null
            private set

        val isConnected: Boolean
            get() = instance != null
    }
}
