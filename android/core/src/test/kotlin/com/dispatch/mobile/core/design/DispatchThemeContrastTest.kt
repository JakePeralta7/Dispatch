package com.dispatch.mobile.core.design

import androidx.compose.ui.graphics.Color
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.roundToInt

/**
 * WCAG 2.2 contrast guard for the semantic palette: 4.5:1 for text tokens,
 * 3:1 for control boundaries and focus rings. The decorative hairline is not a
 * control boundary and is deliberately excluded.
 */
class DispatchThemeContrastTest {
    private fun assertContrast(pair: String, fg: Color, bg: Color, minimum: Double) {
        val ratio = Contrast.ratio(fg, bg)
        val rounded = (ratio * 100).roundToInt() / 100.0
        assertTrue("$pair is $rounded:1, needs $minimum:1", ratio >= minimum)
    }

    private fun assertPalette(name: String, colors: DispatchColors) {
        assertContrast("$name text/surface", colors.text, colors.surface, 4.5)
        assertContrast("$name text/canvas", colors.text, colors.canvas, 4.5)
        assertContrast("$name muted/surface", colors.textMuted, colors.surface, 4.5)
        assertContrast("$name faint/surface", colors.textFaint, colors.surface, 4.5)
        assertContrast("$name controlBorder/surface", colors.controlBorder, colors.surface, 3.0)
        assertContrast("$name controlBorder/canvas", colors.controlBorder, colors.canvas, 3.0)
        assertContrast("$name focus/surface", colors.focus, colors.surface, 3.0)
        assertContrast("$name onAccent/accent", colors.onAccent, colors.accent, 4.5)
        assertContrast("$name onAccentContainer", colors.onAccentContainer, colors.accentContainer, 4.5)
        assertContrast("$name onSuccessContainer", colors.onSuccessContainer, colors.successContainer, 4.5)
        assertContrast("$name onWarningContainer", colors.onWarningContainer, colors.warningContainer, 4.5)
        assertContrast("$name onDangerContainer", colors.onDangerContainer, colors.dangerContainer, 4.5)
        assertContrast("$name onNeutralContainer", colors.onNeutralContainer, colors.neutralContainer, 4.5)
        assertContrast("$name danger/surface", colors.danger, colors.surface, 4.5)
    }

    @Test
    fun `light palette meets wcag aa`() = assertPalette("light", DispatchPalette.resolve(dark = false))

    @Test
    fun `dark palette meets wcag aa`() = assertPalette("dark", DispatchPalette.resolve(dark = true))

    @Test
    fun `high contrast palettes are stronger than standard`() {
        for (dark in listOf(false, true)) {
            val standard = DispatchPalette.resolve(dark)
            val high = DispatchPalette.resolve(dark, highContrast = true)
            assertTrue(high.highContrast)
            assertPalette(if (dark) "hc-dark" else "hc-light", high)
            assertTrue(
                "high contrast must not weaken the control boundary",
                Contrast.ratio(high.controlBorder, high.surface) >=
                    Contrast.ratio(standard.controlBorder, standard.surface),
            )
        }
    }

    @Test
    fun `control border is distinguishable from the decorative hairline`() {
        for (dark in listOf(false, true)) {
            val colors = DispatchPalette.resolve(dark)
            assertTrue(colors.controlBorder != colors.hairline)
            assertTrue(
                Contrast.ratio(colors.controlBorder, colors.surface) >
                    Contrast.ratio(colors.hairline, colors.surface),
            )
        }
    }

    @Test
    fun `m3 scheme is complete and never tints`() {
        for (dark in listOf(false, true)) {
            val scheme = DispatchPalette.resolve(dark).toColorScheme()
            assertTrue(scheme.surfaceTint == Color.Transparent)
            assertTrue(scheme.surfaceContainer != scheme.surfaceContainerHighest)
            assertTrue(scheme.errorContainer != scheme.surface)
            assertTrue(scheme.secondaryContainer != scheme.surface)
            assertTrue(scheme.tertiaryContainer != scheme.surface)
            assertContrast("scheme onSurface", scheme.onSurface, scheme.surface, 4.5)
            assertContrast("scheme outline", scheme.outline, scheme.surface, 3.0)
        }
    }

    @Test
    fun `every on-colour pair in the m3 scheme meets aa`() {
        for (dark in listOf(false, true)) {
            for (highContrast in listOf(false, true)) {
                val name = when {
                    dark && highContrast -> "hc-dark"
                    dark -> "dark"
                    highContrast -> "hc-light"
                    else -> "light"
                }
                val scheme = DispatchPalette.resolve(dark, highContrast).toColorScheme()
                val pairs = listOf(
                    "onPrimary" to (scheme.onPrimary to scheme.primary),
                    "onPrimaryContainer" to (scheme.onPrimaryContainer to scheme.primaryContainer),
                    "onSecondary" to (scheme.onSecondary to scheme.secondary),
                    "onSecondaryContainer" to (scheme.onSecondaryContainer to scheme.secondaryContainer),
                    "onTertiary" to (scheme.onTertiary to scheme.tertiary),
                    "onTertiaryContainer" to (scheme.onTertiaryContainer to scheme.tertiaryContainer),
                    "onBackground" to (scheme.onBackground to scheme.background),
                    "onSurface" to (scheme.onSurface to scheme.surface),
                    "onSurfaceVariant" to (scheme.onSurfaceVariant to scheme.surfaceVariant),
                    "onError" to (scheme.onError to scheme.error),
                    "onErrorContainer" to (scheme.onErrorContainer to scheme.errorContainer),
                    "inverseOnSurface" to (scheme.inverseOnSurface to scheme.inverseSurface),
                    "onSurface/container" to (scheme.onSurface to scheme.surfaceContainer),
                    "onSurface/containerHighest" to (scheme.onSurface to scheme.surfaceContainerHighest),
                )
                pairs.forEach { (label, colors) ->
                    assertContrast("$name $label", colors.first, colors.second, 4.5)
                }
            }
        }
    }
}
