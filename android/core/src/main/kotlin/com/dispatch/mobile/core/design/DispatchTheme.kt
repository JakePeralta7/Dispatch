package com.dispatch.mobile.core.design

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.Composable
import io.github.jakeperalta7.uicomponents.kit.EcosystemTheme
import io.github.jakeperalta7.uicomponents.kit.rememberHighContrast
import io.github.jakeperalta7.uicomponents.kit.rememberReduceMotion
import io.github.jakeperalta7.uicomponents.tokens.AccentColors
import io.github.jakeperalta7.uicomponents.tokens.AccentScale
import io.github.jakeperalta7.uicomponents.tokens.HslColor

/**
 * Dispatch's amber accent, the only design token the app overrides. Values
 * mirror `web/src/accent.css` (`--accent-50/100/500/600/700` and `--accent-fg`
 * in light and dark); every other token comes from the shared `:tokens` layer
 * and is resolved by the shared `EcosystemTheme`.
 */
val DispatchAccent: AccentScale = AccentScale(
    light = AccentColors(
        accent50 = HslColor(26f, 70f, 96f).color,
        accent100 = HslColor(26f, 75f, 90f).color,
        accent500 = HslColor(26f, 90f, 37f).color,
        accent600 = HslColor(26f, 90f, 31f).color,
        accent700 = HslColor(26f, 90f, 24f).color,
        accentFg = HslColor(0f, 0f, 100f).color,
    ),
    dark = AccentColors(
        accent50 = HslColor(43f, 60f, 14f).color,
        accent100 = HslColor(43f, 65f, 20f).color,
        accent500 = HslColor(43f, 96f, 56f).color,
        accent600 = HslColor(43f, 96f, 62f).color,
        accent700 = HslColor(43f, 96f, 69f).color,
        accentFg = HslColor(33f, 100f, 8f).color,
    ),
)

/**
 * The app's single theme wrapper: applies the shared `EcosystemTheme` once at
 * the root with Dispatch's amber [DispatchAccent]. Dynamic colour stays off and
 * system bars/high-contrast/reduced-motion are owned by the shared kit.
 */
@Composable
fun DispatchTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    highContrast: Boolean = rememberHighContrast(),
    reduceMotion: Boolean = rememberReduceMotion(),
    content: @Composable () -> Unit,
) {
    EcosystemTheme(
        accent = DispatchAccent,
        darkTheme = darkTheme,
        highContrast = highContrast,
        reduceMotion = reduceMotion,
        content = content,
    )
}
