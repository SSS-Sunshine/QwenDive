package com.qwendive.mobile

import android.graphics.Typeface

/**
 * Unified Codex-inspired Typography & Palette tokens for QwenDive Mobile (Android).
 * Strictly mirrors Desktop's 4-tier typographic scale (Title / Body / UI / Caption)
 * using Android's system sans-serif family uniformly across all screens and overlays.
 */
object UiTokens {
    val FONT_FAMILY: Typeface = Typeface.SANS_SERIF

    const val SIZE_TITLE = 15f    // Top bar brand & section headings
    const val SIZE_BODY = 13.5f   // User bubbles, composer input, primary actions
    const val SIZE_UI = 12f       // Controls, permissions, buttons, pill status
    const val SIZE_CAPTION = 11f  // Status chips, section labels, muted log rows, hints
}
