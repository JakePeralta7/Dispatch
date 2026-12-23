package com.dispatch.mobile.core.design

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

/**
 * Dispatch identity: a control-room board with signal-amber accents, derived
 * from the web app's HSL tokens (accent 26 90% 37% light / 43 96% 56% dark,
 * neutral stone surfaces). Mono is reserved for data (task keys, counts),
 * never prose.
 */
object DispatchColors {
    val Amber = Color(0xFFB45309)
    val AmberBright = Color(0xFFFBBF24)
    val AmberContainer = Color(0xFFFFEDD5)
    val AmberOnContainer = Color(0xFF431407)
    val Ink = Color(0xFF1C1917)
    val Stone = Color(0xFF57534E)
    val Paper = Color(0xFFFAFAF9)
    val Surface = Color(0xFFFFFFFF)
    val Border = Color(0xFFE7E5E4)
    val Danger = Color(0xFFB91C1C)
    val Success = Color(0xFF15803D)
    val Night = Color(0xFF171412)
    val NightSurface = Color(0xFF262220)
    val NightBorder = Color(0xFF44403C)
}

private val LightScheme = lightColorScheme(
    primary = DispatchColors.Amber,
    onPrimary = Color.White,
    primaryContainer = DispatchColors.AmberContainer,
    onPrimaryContainer = DispatchColors.AmberOnContainer,
    secondary = DispatchColors.Stone,
    background = DispatchColors.Paper,
    onBackground = DispatchColors.Ink,
    surface = DispatchColors.Surface,
    onSurface = DispatchColors.Ink,
    surfaceVariant = Color(0xFFF5F5F4),
    onSurfaceVariant = DispatchColors.Stone,
    outline = DispatchColors.Border,
    error = DispatchColors.Danger,
)

private val DarkScheme = darkColorScheme(
    primary = DispatchColors.AmberBright,
    onPrimary = Color(0xFF422006),
    primaryContainer = Color(0xFF78350F),
    onPrimaryContainer = Color(0xFFFFEDD5),
    secondary = Color(0xFFD6D3D1),
    background = DispatchColors.Night,
    onBackground = Color(0xFFF5F5F4),
    surface = DispatchColors.NightSurface,
    onSurface = Color(0xFFF5F5F4),
    surfaceVariant = Color(0xFF292524),
    onSurfaceVariant = Color(0xFFD6D3D1),
    outline = DispatchColors.NightBorder,
    error = Color(0xFFFCA5A5),
)

@Composable
fun DispatchTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    MaterialTheme(
        colorScheme = if (darkTheme) DarkScheme else LightScheme,
        typography = Typography(),
        content = content,
    )
}
