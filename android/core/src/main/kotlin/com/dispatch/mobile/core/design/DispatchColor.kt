package com.dispatch.mobile.core.design

import androidx.compose.material3.ColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver

/**
 * Dispatch's semantic colours for one theme state, beyond what Material 3 has
 * roles for: status, priority, signal and the control-vs-decorative border
 * split. Material roles are still available through `MaterialTheme`.
 *
 * Values derive from the web app's HSL tokens (`ui-components` `tokens.css`
 * neutrals plus Dispatch's amber `accent.css`), converted to hex and verified
 * for contrast by `DispatchThemeContrastTest`.
 *
 * [hairline] is decorative (row dividers, card edges); [controlBorder] is the
 * boundary of interactive controls and keeps at least 3:1 against surfaces.
 */
@Immutable
data class DispatchColors(
    val isDark: Boolean,
    val highContrast: Boolean,
    val canvas: Color,
    val surface: Color,
    val surfaceMuted: Color,
    val surfaceInset: Color,
    val text: Color,
    val textMuted: Color,
    val textFaint: Color,
    val hairline: Color,
    val controlBorder: Color,
    val focus: Color,
    val accent: Color,
    val onAccent: Color,
    val accentContainer: Color,
    val onAccentContainer: Color,
    val success: Color,
    val successContainer: Color,
    val onSuccessContainer: Color,
    val warning: Color,
    val warningContainer: Color,
    val onWarningContainer: Color,
    val danger: Color,
    val dangerContainer: Color,
    val onDangerContainer: Color,
    val neutralContainer: Color,
    val onNeutralContainer: Color,
    val scrim: Color,
) {
    /** A 12% tint of [color] over [surface], for quiet chip fills. */
    fun tint(color: Color, alpha: Float = 0.12f): Color =
        color.copy(alpha = alpha).compositeOver(surface)
}

/** Resolves the light/dark and standard/high-contrast palettes. */
object DispatchPalette {
    val Light = DispatchColors(
        isDark = false,
        highContrast = false,
        canvas = Color(0xFFF8F8FA),
        surface = Color(0xFFFFFFFF),
        surfaceMuted = Color(0xFFF0F2F4),
        surfaceInset = Color(0xFFE9EBEE),
        text = Color(0xFF171C26),
        textMuted = Color(0xFF566376),
        textFaint = Color(0xFF58687E),
        hairline = Color(0xFFDCDFE4),
        controlBorder = Color(0xFF8790A1),
        focus = Color(0xFF2E5BD6),
        accent = Color(0xFFB35309),
        onAccent = Color(0xFFFFFFFF),
        accentContainer = Color(0xFFFCF4EE),
        onAccentContainer = Color(0xFF743606),
        success = Color(0xFF1FAD53),
        successContainer = Color(0xFFEDF7F1),
        onSuccessContainer = Color(0xFF15793A),
        warning = Color(0xFFF59F0A),
        warningContainer = Color(0xFFFEF5E7),
        onWarningContainer = Color(0xFFA15912),
        danger = Color(0xFFDC2828),
        dangerContainer = Color(0xFFFEF1F1),
        onDangerContainer = Color(0xFFB81E1E),
        neutralContainer = Color(0xFFF0F2F4),
        onNeutralContainer = Color(0xFF566376),
        scrim = Color(0xFF000000),
    )

    val Dark = DispatchColors(
        isDark = true,
        highContrast = false,
        canvas = Color(0xFF0E0F13),
        surface = Color(0xFF14151A),
        surfaceMuted = Color(0xFF1C1E23),
        surfaceInset = Color(0xFF25262D),
        text = Color(0xFFF3F5F7),
        textMuted = Color(0xFFA8B1BD),
        textFaint = Color(0xFF929CAB),
        hairline = Color(0xFF2E3038),
        controlBorder = Color(0xFF6B6F80),
        focus = Color(0xFF558BF6),
        accent = Color(0xFFFBBD23),
        onAccent = Color(0xFF2B2005),
        accentContainer = Color(0xFF392D0E),
        onAccentContainer = Color(0xFFFCD164),
        success = Color(0xFF33CC6B),
        successContainer = Color(0xFF192E21),
        onSuccessContainer = Color(0xFF81E4A5),
        warning = Color(0xFFD48D11),
        warningContainer = Color(0xFF31230C),
        onWarningContainer = Color(0xFFF4A825),
        // Lighter than the light-theme red: dark surface text needs 4.5:1.
        danger = Color(0xFFF07171),
        dangerContainer = Color(0xFF361212),
        onDangerContainer = Color(0xFFED8282),
        neutralContainer = Color(0xFF1C1E23),
        onNeutralContainer = Color(0xFFA8B1BD),
        scrim = Color(0xFF000000),
    )

    fun resolve(dark: Boolean, highContrast: Boolean = false): DispatchColors {
        val base = if (dark) Dark else Light
        if (!highContrast) return base
        return if (dark) {
            base.copy(
                highContrast = true,
                text = Color(0xFFFFFFFF),
                textMuted = Color(0xFFCBD2DC),
                textFaint = Color(0xFFB8C1CC),
                hairline = Color(0xFF4A4F5B),
                controlBorder = Color(0xFF9AA0AE),
                accent = Color(0xFFFFD24D),
                accentContainer = Color(0xFF4A3A12),
                onAccentContainer = Color(0xFFFFE08A),
                successContainer = Color(0xFF1E3A28),
                onSuccessContainer = Color(0xFFA5F0BF),
                warningContainer = Color(0xFF3E2C0E),
                onWarningContainer = Color(0xFFFFC65C),
                dangerContainer = Color(0xFF451616),
                onDangerContainer = Color(0xFFFFA8A8),
                neutralContainer = Color(0xFF25262D),
                onNeutralContainer = Color(0xFFCBD2DC),
            )
        } else {
            base.copy(
                highContrast = true,
                text = Color(0xFF0A0E16),
                textMuted = Color(0xFF3C4658),
                textFaint = Color(0xFF3C4658),
                hairline = Color(0xFFB4B9C4),
                controlBorder = Color(0xFF5B6474),
                accent = Color(0xFF8A3E06),
                accentContainer = Color(0xFFF7E5D6),
                onAccentContainer = Color(0xFF5A2704),
                successContainer = Color(0xFFE2F5E9),
                onSuccessContainer = Color(0xFF0D5F2C),
                warningContainer = Color(0xFFFBEBCF),
                onWarningContainer = Color(0xFF7A430A),
                dangerContainer = Color(0xFFFBE3E3),
                onDangerContainer = Color(0xFF961414),
                neutralContainer = Color(0xFFECEFF2),
                onNeutralContainer = Color(0xFF3C4658),
            )
        }
    }
}

/**
 * Maps the semantic palette onto a *complete* Material 3 scheme: every
 * container role is set and `surfaceTint` is transparent, so Material never
 * paints a tonal-elevation tint that would drift away from the amber identity.
 * Dynamic colour is deliberately not used anywhere: the wallpaper palette would
 * replace Dispatch's brand.
 */
fun DispatchColors.toColorScheme(): ColorScheme {
    val base = if (isDark) darkColorScheme() else lightColorScheme()
    val focusContainer = focus.copy(alpha = 0.12f).compositeOver(surface)
    val inverseAccent = if (isDark) Color(0xFFB35309) else Color(0xFFFBBD23)
    return base.copy(
        primary = accent,
        onPrimary = onAccent,
        primaryContainer = accentContainer,
        onPrimaryContainer = onAccentContainer,
        inversePrimary = inverseAccent,
        secondary = textMuted,
        onSecondary = surface,
        secondaryContainer = surfaceMuted,
        onSecondaryContainer = text,
        tertiary = focus,
        onTertiary = if (isDark) Color(0xFF07101F) else Color.White,
        tertiaryContainer = focusContainer,
        onTertiaryContainer = text,
        background = canvas,
        onBackground = text,
        surface = surface,
        onSurface = text,
        surfaceVariant = surfaceMuted,
        onSurfaceVariant = textMuted,
        surfaceTint = Color.Transparent,
        inverseSurface = text,
        inverseOnSurface = canvas,
        error = danger,
        onError = if (isDark) Color(0xFF2B0A0A) else Color.White,
        errorContainer = dangerContainer,
        onErrorContainer = onDangerContainer,
        outline = controlBorder,
        outlineVariant = hairline,
        scrim = scrim,
        surfaceBright = if (isDark) surfaceInset else surface,
        surfaceDim = if (isDark) canvas else surfaceInset,
        surfaceContainerLowest = surface,
        surfaceContainerLow = if (isDark) surface else canvas,
        surfaceContainer = surfaceMuted,
        surfaceContainerHigh = surfaceMuted,
        surfaceContainerHighest = surfaceInset,
    )
}

/** The current theme's [DispatchColors]; provided once by `DispatchTheme`. */
val LocalDispatchColors = staticCompositionLocalOf { DispatchPalette.Light }
