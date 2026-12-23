package com.dispatch.mobile.feature.approvals

import androidx.compose.runtime.Composable
import com.dispatch.mobile.core.ui.PlaceholderScreen

/**
 * M0 stub. Approvals stay read-only until the server enforces step-up for
 * token callers; the app will never offer an offline approval decision.
 */
@Composable
fun ApprovalsScreen(onBack: () -> Unit) {
    PlaceholderScreen(
        title = "Approvals",
        onBack = onBack,
        planned = listOf(
            "Pending approvals for me, read-only detail with votes and history",
            "Decide actions only after server-side step-up enforcement",
        ),
    )
}
