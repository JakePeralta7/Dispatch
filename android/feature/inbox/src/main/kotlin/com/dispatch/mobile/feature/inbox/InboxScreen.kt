package com.dispatch.mobile.feature.inbox

import androidx.compose.runtime.Composable
import com.dispatch.mobile.core.ui.PlaceholderScreen

/** M0 stub: navigation is wired, behavior lands in M1. */
@Composable
fun InboxScreen(onBack: () -> Unit) {
    PlaceholderScreen(
        title = "Inbox",
        onBack = onBack,
        planned = listOf(
            "Unread and all notifications with type filters",
            "Mark read / mark all read and deep links",
            "Unread badge on the home surface",
        ),
    )
}
