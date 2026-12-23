package com.dispatch.mobile.core.design

import androidx.compose.material3.Typography
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.unit.sp

/**
 * System sans for prose (the web app's stack resolves to the platform UI font on
 * Android) and the platform monospace for data: task keys, counts, hosts and
 * versions. Every size is in sp so the user's font scale applies.
 */
object DispatchTypography {
    val Sans: FontFamily = FontFamily.Default
    val Mono: FontFamily = FontFamily.Monospace

    private fun sans(
        size: Int,
        lineHeight: Int,
        weight: FontWeight = FontWeight.Normal,
        tracking: Double = 0.0,
    ): TextStyle = TextStyle(
        fontFamily = Sans,
        fontWeight = weight,
        fontSize = size.sp,
        lineHeight = lineHeight.sp,
        letterSpacing = tracking.sp,
        textDirection = TextDirection.Content,
    )

    private fun mono(size: Int, lineHeight: Int, weight: FontWeight = FontWeight.Medium): TextStyle =
        TextStyle(
            fontFamily = Mono,
            fontWeight = weight,
            fontSize = size.sp,
            lineHeight = lineHeight.sp,
        )

    /** Brand wordmark on Setup and empty states. */
    val brand: TextStyle = sans(28, 36, FontWeight.SemiBold, -0.4)

    /** Page title (task detail). */
    val display: TextStyle = sans(28, 36, FontWeight.SemiBold, -0.4)

    /** Screen headline. */
    val headline: TextStyle = sans(24, 32, FontWeight.SemiBold, -0.3)

    /** Section / card title. */
    val titleLarge: TextStyle = sans(20, 28, FontWeight.SemiBold, -0.2)

    /** List title, top-bar title. */
    val titleMedium: TextStyle = sans(16, 24, FontWeight.Medium, -0.1)

    /** Row subtitle emphasis. */
    val titleSmall: TextStyle = sans(14, 20, FontWeight.Medium)

    val bodyLarge: TextStyle = sans(16, 24)
    val bodyMedium: TextStyle = sans(14, 20)
    val bodySmall: TextStyle = sans(12, 16)

    val labelLarge: TextStyle = sans(14, 20, FontWeight.Medium)
    val labelMedium: TextStyle = sans(12, 16, FontWeight.Medium)

    /** Uppercase metadata (section headers, table labels). */
    val labelSmall: TextStyle = sans(11, 16, FontWeight.Medium, 0.06)

    /** Monospace data: keys, counts, hosts, versions. */
    val monoSmall: TextStyle = mono(11, 16)

    val monoMedium: TextStyle = mono(12, 16)

    val monoLarge: TextStyle = mono(14, 20)
}

/** Material 3 type roles mapped onto the Dispatch scale. */
val DispatchM3Typography: Typography = Typography(
    displayLarge = DispatchTypography.display,
    displayMedium = DispatchTypography.brand,
    displaySmall = DispatchTypography.headline,
    headlineLarge = DispatchTypography.brand,
    headlineMedium = DispatchTypography.headline,
    headlineSmall = DispatchTypography.titleLarge,
    titleLarge = DispatchTypography.titleLarge,
    titleMedium = DispatchTypography.titleMedium,
    titleSmall = DispatchTypography.titleSmall,
    bodyLarge = DispatchTypography.bodyLarge,
    bodyMedium = DispatchTypography.bodyMedium,
    bodySmall = DispatchTypography.bodySmall,
    labelLarge = DispatchTypography.labelLarge,
    labelMedium = DispatchTypography.labelMedium,
    labelSmall = DispatchTypography.labelSmall,
)
