package com.dispatch.mobile.feature.system

import androidx.compose.runtime.Composable
import com.dispatch.mobile.core.ui.PlaceholderScreen

/**
 * M0 stub for OS integration. FCM sits behind a PushTokenProvider interface in
 * M1, with an inert no-push flavor; no Firebase config is added in M0.
 */
@Composable
fun SystemScreen(onBack: () -> Unit) {
    PlaceholderScreen(
        title = "System",
        onBack = onBack,
        planned = listOf(
            "Notification channels and deep links",
            "Push token registration behind PushTokenProvider (FCM optional)",
            "WorkManager jobs: token retry, unread badge refresh",
        ),
    )
}
