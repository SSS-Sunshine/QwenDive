package com.qwendive.mobile

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.os.Handler
import android.os.Looper
import android.view.View
import kotlin.math.max
import kotlin.math.min

/**
 * Full-screen transparent non-touchable overlay drawing QwenDive's red circle annotations,
 * subtle blue tap ripples, and floating callout cards right over any Android app.
 */
class OverlayCanvasView(context: Context) : View(context) {

    private data class DrawItem(
        val kind: String, // "circle" | "click" | "callout"
        val x1: Float,
        val y1: Float,
        val x2: Float,
        val y2: Float,
        val title: String,
        val text: String,
        val expiresAt: Long,
    )

    private val items = ArrayList<DrawItem>()
    private val mainHandler = Handler(Looper.getMainLooper())

    private val redStroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#FF3B30")
        style = Paint.Style.STROKE
        strokeWidth = 7f
        strokeCap = Paint.Cap.ROUND
    }

    private val clickRing = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#38BDF8")
        style = Paint.Style.STROKE
        strokeWidth = 5f
    }

    private val cardBg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#EB0F172A")
        style = Paint.Style.FILL
    }

    private val cardBorder = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#38BDF8")
        style = Paint.Style.STROKE
        strokeWidth = 3f
    }

    private val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#38BDF8")
        textSize = 36f
        isFakeBoldText = true
    }

    private val bodyPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#F1F5F9")
        textSize = 30f
    }

    fun showAnnotate(x1: Float, y1: Float, x2: Float, y2: Float, label: String, kind: String, durationMs: Long) {
        mainHandler.post {
            val now = System.currentTimeMillis()
            items.removeAll { it.expiresAt <= now }
            items.add(
                DrawItem(
                    kind = kind,
                    x1 = x1.coerceIn(0f, 1000f),
                    y1 = y1.coerceIn(0f, 1000f),
                    x2 = x2.coerceIn(0f, 1000f),
                    y2 = y2.coerceIn(0f, 1000f),
                    title = label,
                    text = "",
                    expiresAt = now + durationMs.coerceIn(500L, 20_000L),
                )
            )
            invalidate()
            scheduleCleanup(durationMs + 60L)
        }
    }

    fun showCallout(x1: Float, y1: Float, x2: Float, y2: Float, title: String, text: String, circle: Boolean, durationMs: Long) {
        mainHandler.post {
            val now = System.currentTimeMillis()
            items.removeAll { it.expiresAt <= now }
            if (circle) {
                items.add(DrawItem("circle", x1, y1, x2, y2, "", "", now + durationMs))
            }
            items.add(DrawItem("callout", x1, y1, x2, y2, title, text, now + durationMs.coerceIn(2000L, 20_000L)))
            invalidate()
            scheduleCleanup(durationMs + 60L)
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
            val changed = items.removeAll { it.expiresAt <= now }
            if (changed) invalidate()
        }, delayMs)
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
            when (it.kind) {
                "click" -> {
                    val cx = (rx1 + rx2) / 2f
                    val cy = (ry1 + ry2) / 2f
                    canvas.drawCircle(cx, cy, 34f, clickRing)
                    canvas.drawCircle(cx, cy, 12f, clickRing)
                }

                "circle" -> {
                    val box = RectF(min(rx1, rx2) - 10f, min(ry1, ry2) - 10f, max(rx1, rx2) + 10f, max(ry1, ry2) + 10f)
                    canvas.drawOval(box, redStroke)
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
                    canvas.drawText(it.title.take(28), left + 24f, top + 48f, titlePaint)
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
