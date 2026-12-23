package com.dispatch.mobile.feature.settings

import androidx.compose.runtime.Composable
import com.dispatch.mobile.core.ui.PlaceholderScreen

/** M0 stub: server management, notifications and about land in M1. */
@Composable
fun SettingsScreen(onBack: () -> Unit) {
    PlaceholderScreen(
        title = "Settings",
        onBack = onBack,
        planned = listOf(
            "Servers and server switcher, sign out / remove server",
            "Notification preferences and registered devices",
            "About/version, connection diagnostics, link to web token management",
        ),
    )
}
