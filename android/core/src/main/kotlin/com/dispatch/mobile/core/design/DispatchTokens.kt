package com.dispatch.mobile.core.design

import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

/**
 * Spacing on the 4 dp grid (2 dp only for optical alignment). Screen content is
 * inset by [screenInset] and capped at [contentMaxWidth] so forms and lists stay
 * readable on tablets instead of stretching edge to edge.
 */
object DispatchSpacing {
    val xxs: Dp = 2.dp
    val xs: Dp = 4.dp
    val sm: Dp = 8.dp
    val md: Dp = 12.dp
    val lg: Dp = 16.dp
    val xl: Dp = 20.dp
    val xxl: Dp = 24.dp
    val xxxl: Dp = 32.dp

    /** Horizontal inset for screen content. */
    val screenInset: Dp = lg

    /** Padding inside cards and grouped surfaces. */
    val cardPadding: Dp = lg

    /** Gap between logical sections. */
    val sectionGap: Dp = xxl

    /** Readable content width on expanded windows. */
    val contentMaxWidth: Dp = 720.dp

    /** Minimum interactive size (WCAG 2.5.8 / Material). */
    val touchTarget: Dp = 48.dp

    /** A standard list row. */
    val rowMinHeight: Dp = 48.dp

    /** A project row with a key badge and two text lines. */
    val projectRowHeight: Dp = 64.dp

    /** The canvas top bar's row; grows with large text. */
    val topBarHeight: Dp = 56.dp
}

/** Corner radii: chips are tight, controls 8, cards 12, sheets 16. */
object DispatchRadius {
    val xs: Dp = 4.dp
    val sm: Dp = 8.dp
    val md: Dp = 12.dp
    val lg: Dp = 16.dp
    val xl: Dp = 24.dp
}

/** Shared motion durations (ms): quick state changes to emphasized pushes. */
object DispatchMotion {
    const val Fast = 120
    const val Base = 180
    const val Emphasized = 240
}

/** WCAG relative-luminance contrast, shared by the theme test and docs. */
object Contrast {
    fun relativeLuminance(color: androidx.compose.ui.graphics.Color): Double {
        fun channel(value: Float): Double {
            val v = value.toDouble()
            return if (v <= 0.03928) v / 12.92 else ((v + 0.055) / 1.055).pow(2.4)
        }
        return 0.2126 * channel(color.red) +
            0.7152 * channel(color.green) +
            0.0722 * channel(color.blue)
    }

    fun ratio(a: androidx.compose.ui.graphics.Color, b: androidx.compose.ui.graphics.Color): Double {
        val first = relativeLuminance(a)
        val second = relativeLuminance(b)
        return (max(first, second) + 0.05) / (min(first, second) + 0.05)
    }
}
