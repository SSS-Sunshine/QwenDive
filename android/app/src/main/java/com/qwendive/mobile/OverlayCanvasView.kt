package com.qwendive.mobile

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.os.Handler
import android.os.Looper
import android.view.View
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * Full-screen transparent non-touchable overlay drawing Skydive-style vector annotations
 * (circle, ellipse, rect, arrow, line, star, heart, check, cross, text, polyline, polygon)
 * plus subtle tap ripples and floating callout cards right over any Android app.
 */
class OverlayCanvasView(context: Context) : View(context) {

    data class VectorMark(
        val shape: String,
        val x1: Float,
        val y1: Float,
        val x2: Float,
        val y2: Float,
        val label: String,
        val text: String = "",
        val colorHex: String = "",
        val fill: Boolean = false,
        val closed: Boolean = false,
        val strokeWidth: Float = 6f,
        val points: List<Pair<Float, Float>> = emptyList(),
        val expiresAt: Long,
    )

    private val items = ArrayList<VectorMark>()
    private val mainHandler = Handler(Looper.getMainLooper())

    private val cardBg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#F018181A")
        style = Paint.Style.FILL
    }

    private val cardBorder = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#383840")
        style = Paint.Style.STROKE
        strokeWidth = 3f
    }

    private val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = UiTokens.FONT_FAMILY
        color = Color.parseColor("#F5F5F5")
        textSize = 36f
        isFakeBoldText = true
    }

    private val bodyPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = UiTokens.FONT_FAMILY
        color = Color.parseColor("#D4D4D8")
        textSize = 30f
    }

    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = UiTokens.FONT_FAMILY
        textSize = 42f
        isFakeBoldText = true
    }

    private val labelOutline = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = UiTokens.FONT_FAMILY
        color = Color.parseColor("#D9080C16")
        textSize = 42f
        isFakeBoldText = true
        style = Paint.Style.STROKE
        strokeWidth = 6f
    }

    fun showAnnotate(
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
    ) {
        mainHandler.post {
            val shape = kind.trim().lowercase().ifEmpty { "circle" }
            if (shape == "clear") {
                items.clear()
                invalidate()
                return@post
            }
            val now = System.currentTimeMillis()
            items.removeAll { it.expiresAt <= now }
            items.add(
                VectorMark(
                    shape = shape,
                    x1 = x1.coerceIn(0f, 1000f),
                    y1 = y1.coerceIn(0f, 1000f),
                    x2 = x2.coerceIn(0f, 1000f),
                    y2 = y2.coerceIn(0f, 1000f),
                    label = label,
                    colorHex = colorHex,
                    fill = fill,
                    closed = closed || shape == "polygon",
                    strokeWidth = strokeWidth.coerceIn(3f, 16f),
                    points = points,
                    expiresAt = now + durationMs.coerceIn(500L, 30_000L),
                )
            )
            while (items.size > 24) items.removeAt(0)
            invalidate()
            scheduleCleanup(durationMs + 80L)
        }
    }

    fun showCallout(x1: Float, y1: Float, x2: Float, y2: Float, title: String, text: String, circle: Boolean, durationMs: Long) {
        mainHandler.post {
            val now = System.currentTimeMillis()
            items.removeAll { it.expiresAt <= now }
            if (circle) {
                items.add(VectorMark("circle", x1, y1, x2, y2, "", expiresAt = now + durationMs))
            }
            items.add(
                VectorMark(
                    shape = "callout",
                    x1 = x1, y1 = y1, x2 = x2, y2 = y2,
                    label = title, text = text,
                    expiresAt = now + durationMs.coerceIn(2000L, 30_000L),
                )
            )
            invalidate()
            scheduleCleanup(durationMs + 80L)
        }
    }

    fun clearAll() {
        mainHandler.post {
            items.clear()
            invalidate()
        }
    }

    private fun scheduleCleanup(delayMs: Long) {
        mainHandler.postDelayed({
            val now = System.currentTimeMillis()
            if (items.removeAll { it.expiresAt <= now }) invalidate()
        }, delayMs)
    }

    private fun resolveColor(hex: String, shape: String): Int {
        val c = hex.trim()
        if (c.startsWith("#")) {
            try {
                return Color.parseColor(c)
            } catch (_: Exception) {
            }
        }
        return when (shape) {
            "arrow", "line", "polyline", "polygon", "rect", "click" -> Color.parseColor("#38BDF8")
            "star" -> Color.parseColor("#FACC15")
            "heart" -> Color.parseColor("#F472B6")
            "check" -> Color.parseColor("#4ADE80")
            "text" -> Color.parseColor("#F8FAFC")
            else -> Color.parseColor("#EF4444")
        }
    }

    private fun drawGlowPath(canvas: Canvas, path: Path, baseColor: Int, sw: Float, fill: Boolean) {
        if (fill) {
            val fp = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.argb(72, Color.red(baseColor), Color.green(baseColor), Color.blue(baseColor))
                style = Paint.Style.FILL
            }
            canvas.drawPath(path, fp)
        }
        val glow = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(85, Color.red(baseColor), Color.green(baseColor), Color.blue(baseColor))
            style = Paint.Style.STROKE
            strokeWidth = sw * 2.2f
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
        }
        val core = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(245, Color.red(baseColor), Color.green(baseColor), Color.blue(baseColor))
            style = Paint.Style.STROKE
            strokeWidth = sw
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
        }
        canvas.drawPath(path, glow)
        canvas.drawPath(path, core)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val now = System.currentTimeMillis()
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return

        for (it in items) {
            if (it.expiresAt <= now) continue
            val rx1 = (it.x1 / 1000f) * w
            val ry1 = (it.y1 / 1000f) * h
            val rx2 = (it.x2 / 1000f) * w
            val ry2 = (it.y2 / 1000f) * h
            val cx = (rx1 + rx2) / 2f
            val cy = (ry1 + ry2) / 2f
            val rx = max(28f, (max(rx1, rx2) - min(rx1, rx2)) / 2f)
            val ry = max(28f, (max(ry1, ry2) - min(ry1, ry2)) / 2f)
            val baseColor = resolveColor(it.colorHex, it.shape)

            when (it.shape) {
                "click" -> {
                    val p = Path().apply {
                        addCircle(cx, cy, 34f, Path.Direction.CW)
                        addCircle(cx, cy, 12f, Path.Direction.CW)
                    }
                    drawGlowPath(canvas, p, baseColor, 5f, false)
                }

                "circle", "ellipse" -> {
                    val effRx = max(42f, (max(rx1, rx2) - min(rx1, rx2)) / 2f + 10f)
                    val effRy = max(36f, (max(ry1, ry2) - min(ry1, ry2)) / 2f + 10f)
                    val box = RectF(cx - effRx, cy - effRy, cx + effRx, cy + effRy)
                    val p = Path().apply { addOval(box, Path.Direction.CW) }
                    drawGlowPath(canvas, p, baseColor, it.strokeWidth, it.fill)
                }

                "rect" -> {
                    val box = RectF(min(rx1, rx2), min(ry1, ry2), max(rx1, rx2), max(ry1, ry2))
                    val p = Path().apply { addRoundRect(box, 18f, 18f, Path.Direction.CW) }
                    drawGlowPath(canvas, p, baseColor, it.strokeWidth, it.fill)
                }

                "arrow", "line" -> {
                    val p = Path().apply {
                        moveTo(rx1, ry1)
                        lineTo(rx2, ry2)
                        if (it.shape == "arrow") {
                            val ang = atan2((ry2 - ry1).toDouble(), (rx2 - rx1).toDouble())
                            val headLen = hypot((rx2 - rx1).toDouble(), (ry2 - ry1).toDouble()).toFloat() * 0.16f
                            val hl = headLen.coerceIn(22f, 44f)
                            val wing = Math.toRadians(28.0)
                            moveTo(rx2, ry2)
                            lineTo(rx2 - (hl * cos(ang - wing)).toFloat(), ry2 - (hl * sin(ang - wing)).toFloat())
                            moveTo(rx2, ry2)
                            lineTo(rx2 - (hl * cos(ang + wing)).toFloat(), ry2 - (hl * sin(ang + wing)).toFloat())
                        }
                    }
                    drawGlowPath(canvas, p, baseColor, it.strokeWidth, false)
                    if (it.label.isNotEmpty()) {
                        labelPaint.color = baseColor
                        val lx = (rx1 - 24f).coerceIn(24f, w - 120f)
                        val ly = (ry1 - 16f).coerceIn(60f, h - 40f)
                        canvas.drawText(it.label, lx, ly, labelOutline)
                        canvas.drawText(it.label, lx, ly, labelPaint)
                    }
                }

                "star" -> {
                    val r = min(rx, ry).coerceAtLeast(28f)
                    val p = Path()
                    for (i in 0 until 10) {
                        val ang = -PI / 2.0 + i * PI / 5.0
                        val s = if (i % 2 == 0) 1.0 else 0.42
                        val px = cx + (cos(ang) * r * s).toFloat()
                        val py = cy + (sin(ang) * r * s).toFloat()
                        if (i == 0) p.moveTo(px, py) else p.lineTo(px, py)
                    }
                    p.close()
                    drawGlowPath(canvas, p, baseColor, it.strokeWidth, true)
                }

                "heart" -> {
                    val r = min(rx, ry).coerceAtLeast(28f)
                    val p = Path()
                    for (i in 0..40) {
                        val t = (i / 40.0) * 2.0 * PI
                        val hx = 16.0 * sin(t) * sin(t) * sin(t) / 16.0
                        val hy = -(13.0 * cos(t) - 5.0 * cos(2 * t) - 2.0 * cos(3 * t) - cos(4 * t)) / 16.0
                        val px = cx + (hx * r).toFloat()
                        val py = cy + (hy * r).toFloat()
                        if (i == 0) p.moveTo(px, py) else p.lineTo(px, py)
                    }
                    p.close()
                    drawGlowPath(canvas, p, baseColor, it.strokeWidth, it.fill)
                }

                "check" -> {
                    val r = min(rx, ry).coerceAtLeast(28f)
                    val p = Path().apply {
                        moveTo(cx - r * 0.75f, cy + r * 0.05f)
                        lineTo(cx - r * 0.15f, cy + r * 0.65f)
                        lineTo(cx + r * 0.85f, cy - r * 0.60f)
                    }
                    drawGlowPath(canvas, p, baseColor, it.strokeWidth, false)
                }

                "cross" -> {
                    val r = min(rx, ry).coerceAtLeast(26f)
                    val p = Path().apply {
                        moveTo(cx - r, cy - r); lineTo(cx + r, cy + r)
                        moveTo(cx + r, cy - r); lineTo(cx - r, cy + r)
                    }
                    drawGlowPath(canvas, p, baseColor, it.strokeWidth, false)
                }

                "text" -> {
                    labelPaint.color = baseColor
                    val txt = it.label.ifEmpty { "✦" }
                    val tw = labelPaint.measureText(txt)
                    val lx = (cx - tw / 2f).coerceIn(24f, max(24f, w - tw - 24f))
                    val ly = cy.coerceIn(64f, h - 40f)
                    canvas.drawText(txt, lx, ly, labelOutline)
                    canvas.drawText(txt, lx, ly, labelPaint)
                }

                "polyline", "polygon" -> {
                    if (it.points.size >= 2) {
                        val p = Path()
                        it.points.forEachIndexed { idx, pt ->
                            val px = (pt.first / 1000f) * w
                            val py = (pt.second / 1000f) * h
                            if (idx == 0) p.moveTo(px, py) else p.lineTo(px, py)
                        }
                        if (it.closed) p.close()
                        drawGlowPath(canvas, p, baseColor, it.strokeWidth, it.fill && it.closed)
                    }
                }

                "callout" -> {
                    val cardW = min(w - 64f, 820f)
                    val left = ((w - cardW) / 2f).coerceAtLeast(32f)
                    val lines = wrapText(it.text, bodyPaint, cardW - 48f).take(6)
                    val cardH = 72f + lines.size * 42f + 24f
                    val top = if (ry2 + 24f + cardH < h - 80f) ry2 + 24f else max(96f, ry1 - cardH - 24f)
                    val rect = RectF(left, top, left + cardW, top + cardH)
                    canvas.drawRoundRect(rect, 24f, 24f, cardBg)
                    canvas.drawRoundRect(rect, 24f, 24f, cardBorder)
                    canvas.drawText(it.label.take(28), left + 24f, top + 48f, titlePaint)
                    var ty = top + 96f
                    for (line in lines) {
                        canvas.drawText(line, left + 24f, ty, bodyPaint)
                        ty += 42f
                    }
                }
            }
        }
    }

    private fun wrapText(text: String, paint: Paint, maxWidth: Float): List<String> {
        val out = ArrayList<String>()
        var cur = StringBuilder()
        for (ch in text) {
            if (ch == '\n') {
                out.add(cur.toString())
                cur = StringBuilder()
                continue
            }
            cur.append(ch)
            if (paint.measureText(cur.toString()) > maxWidth) {
                val last = cur[cur.length - 1]
                cur.deleteCharAt(cur.length - 1)
                out.add(cur.toString())
                cur = StringBuilder().append(last)
            }
        }
        if (cur.isNotEmpty()) out.add(cur.toString())
        return out
    }
}
