package com.dispatch.mobile.feature.inbox

import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import com.dispatch.mobile.core.design.DispatchIcons
import com.dispatch.mobile.core.ui.FeatureUnavailable

/** M0 stub: navigation is wired, behavior lands in M1. */
@Composable
fun InboxScreen(onBackToProjects: () -> Unit) {
    FeatureUnavailable(
        title = stringResource(R.string.inbox_title),
        purpose = stringResource(R.string.inbox_purpose),
        icon = DispatchIcons.Inbox,
        onBackToProjects = onBackToProjects,
        planned = listOf(
            stringResource(R.string.inbox_planned_filters),
            stringResource(R.string.inbox_planned_read),
        ),
    )
}
