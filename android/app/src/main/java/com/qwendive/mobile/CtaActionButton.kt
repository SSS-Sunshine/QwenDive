package com.qwendive.mobile

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.CornerPathEffect
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Shader
import android.view.MotionEvent
import android.view.View

/**
 * Custom anti-aliased circular CTA button matching Desktop's `_ComposerCtaButton`:
 *   - "start": Sapphire-indigo gradient (#3B82F6 -> #6366F1) + optically centered rounded white Play glyph
 *   - "send" : Luminous sky-blue gradient (#2563EB -> #38BDF8) + geometric white Up-Arrow
 *   - "stop" : Refined crimson gradient (#DC2626 -> #EF4444) + crisp white rounded-square Stop glyph
 */
class CtaActionButton(context: Context) : View(context) {

    var mode: String = "start"
        set(value) {
            val norm = if (value in setOf("start", "send", "stop")) value else "start"
            if (field != norm) {
                field = norm
                invalidate()
            }
        }

    private var pressedVisual = false

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val rimPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        color = Color.argb(56, 255, 255, 255)
    }
    private val fillGlyphPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = Color.WHITE
    }
    private val playPathPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL_AND_STROKE
        color = Color.WHITE
        strokeJoin = Paint.Join.ROUND
        strokeCap = Paint.Cap.ROUND
    }
    private val strokeGlyphPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        color = Color.WHITE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }

    private val glyphPath = Path()
    private val tmpRect = RectF()

    init {
        isClickable = true
        isFocusable = true
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                pressedVisual = true
                invalidate()
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                pressedVisual = false
                invalidate()
            }
        }
        return super.onTouchEvent(event)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return

        val d = resources.displayMetrics.density
        val pad = 1f * d
        val cx = w / 2f
        val cy = h / 2f
        val radius = (minOf(w, h) / 2f) - pad

        val (c0, c1) = when (mode) {
            "stop" -> if (pressedVisual) "#B91C1C" to "#DC2626" else "#DC2626" to "#EF4444"
            "send" -> if (pressedVisual) "#1D4ED8" to "#0284C7" else "#2563EB" to "#38BDF8"
            else -> if (pressedVisual) "#2563EB" to "#4F46E5" else "#3B82F6" to "#6366F1"
        }
        bgPaint.shader = LinearGradient(
            pad, pad, w - pad, h - pad,
            Color.parseColor(c0), Color.parseColor(c1),
            Shader.TileMode.CLAMP,
        )
        canvas.drawCircle(cx, cy, radius, bgPaint)

        rimPaint.strokeWidth = 1f * d
        canvas.drawCircle(cx, cy, radius - 0.5f * d, rimPaint)

        when (mode) {
            "stop" -> {
                val half = radius * 0.30f
                val corner = radius * 0.14f
                tmpRect.set(cx - half, cy - half, cx + half, cy + half)
                canvas.drawRoundRect(tmpRect, corner, corner, fillGlyphPaint)
            }
            "send" -> {
                strokeGlyphPaint.strokeWidth = maxOf(2.1f * d, radius * 0.13f)
                val stem = radius * 0.32f
                val wing = radius * 0.27f
                canvas.drawLine(cx, cy + stem, cx, cy - stem, strokeGlyphPaint)
                glyphPath.reset()
                glyphPath.moveTo(cx - wing, cy - stem + wing)
                glyphPath.lineTo(cx, cy - stem)
                glyphPath.lineTo(cx + wing, cy - stem + wing)
                canvas.drawPath(glyphPath, strokeGlyphPaint)
            }
            else -> {
                // Optically centered rounded Play triangle
                val ox = cx + radius * 0.08f
                val halfH = radius * 0.31f
                val leftX = ox - radius * 0.25f
                val tipX = ox + radius * 0.31f
                glyphPath.reset()
                glyphPath.moveTo(leftX, cy - halfH)
                glyphPath.lineTo(tipX, cy)
                glyphPath.lineTo(leftX, cy + halfH)
                glyphPath.close()
                playPathPaint.strokeWidth = 1.6f * d
                playPathPaint.pathEffect = CornerPathEffect(1.8f * d)
                canvas.drawPath(glyphPath, playPathPaint)
            }
        }
    }
}
