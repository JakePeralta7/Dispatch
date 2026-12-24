package com.dispatch.mobile.core.design

import androidx.compose.ui.graphics.Color
import io.github.jakeperalta7.uicomponents.kit.EcosystemColors
import io.github.jakeperalta7.uicomponents.kit.EcosystemContrast
import io.github.jakeperalta7.uicomponents.kit.EcosystemPalette
import io.github.jakeperalta7.uicomponents.kit.toColorScheme
import io.github.jakeperalta7.uicomponents.tokens.HslColor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.roundToInt

/**
 * Dispatch's only design-token override is the amber accent. Pin that it
 * matches `web/src/accent.css` and that the shared token/theme resolution with
 * that accent still meets WCAG 2.2 AA: 4.5:1 for text tokens, 3:1 for control
 * boundaries and focus rings. The decorative hairline is excluded.
 */
class DispatchThemeContrastTest {
    private fun assertContrast(pair: String, fg: Color, bg: Color, minimum: Double) {
        val ratio = EcosystemContrast.ratio(fg, bg)
        val rounded = (ratio * 100).roundToInt() / 100.0
        assertTrue("$pair is $rounded:1, needs $minimum:1", ratio >= minimum)
    }

    private fun assertPalette(name: String, colors: EcosystemColors) {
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
    fun `dispatch accent matches the web accent scale`() {
        assertEquals(HslColor(26f, 70f, 96f).color, DispatchAccent.light.accent50)
        assertEquals(HslColor(26f, 75f, 90f).color, DispatchAccent.light.accent100)
        assertEquals(HslColor(26f, 90f, 37f).color, DispatchAccent.light.accent500)
        assertEquals(HslColor(26f, 90f, 31f).color, DispatchAccent.light.accent600)
        assertEquals(HslColor(26f, 90f, 24f).color, DispatchAccent.light.accent700)
        assertEquals(HslColor(0f, 0f, 100f).color, DispatchAccent.light.accentFg)

        assertEquals(HslColor(43f, 60f, 14f).color, DispatchAccent.dark.accent50)
        assertEquals(HslColor(43f, 65f, 20f).color, DispatchAccent.dark.accent100)
        assertEquals(HslColor(43f, 96f, 56f).color, DispatchAccent.dark.accent500)
        assertEquals(HslColor(43f, 96f, 62f).color, DispatchAccent.dark.accent600)
        assertEquals(HslColor(43f, 96f, 69f).color, DispatchAccent.dark.accent700)
        assertEquals(HslColor(33f, 100f, 8f).color, DispatchAccent.dark.accentFg)
    }

    @Test
    fun `light palette meets wcag aa`() =
        assertPalette("light", EcosystemPalette.resolve(dark = false, accent = DispatchAccent))

    @Test
    fun `dark palette meets wcag aa`() =
        assertPalette("dark", EcosystemPalette.resolve(dark = true, accent = DispatchAccent))

    @Test
    fun `high contrast palettes are stronger than standard`() {
        for (dark in listOf(false, true)) {
            val standard = EcosystemPalette.resolve(dark, accent = DispatchAccent)
            val high = EcosystemPalette.resolve(dark, highContrast = true, accent = DispatchAccent)
            assertTrue(high.highContrast)
            assertPalette(if (dark) "hc-dark" else "hc-light", high)
            assertTrue(
                "high contrast must not weaken the control boundary",
                EcosystemContrast.ratio(high.controlBorder, high.surface) >=
                    EcosystemContrast.ratio(standard.controlBorder, standard.surface),
            )
        }
    }

    @Test
    fun `control border is distinguishable from the decorative hairline`() {
        for (dark in listOf(false, true)) {
            val colors = EcosystemPalette.resolve(dark, accent = DispatchAccent)
            assertTrue(colors.controlBorder != colors.hairline)
            assertTrue(
                EcosystemContrast.ratio(colors.controlBorder, colors.surface) >
                    EcosystemContrast.ratio(colors.hairline, colors.surface),
            )
        }
    }

    @Test
    fun `m3 scheme is complete and never tints`() {
        for (dark in listOf(false, true)) {
            val scheme = EcosystemPalette.resolve(dark, accent = DispatchAccent).toColorScheme()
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
                val scheme = EcosystemPalette.resolve(
                    dark,
                    highContrast = highContrast,
                    accent = DispatchAccent,
                ).toColorScheme()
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
