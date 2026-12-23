package com.dispatch.mobile.feature.approvals

import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import com.dispatch.mobile.core.design.DispatchIcons
import com.dispatch.mobile.core.ui.FeatureUnavailable

/**
 * M0 stub. Approvals stay read-only until the server enforces step-up for
 * token callers; the app will never offer an offline approval decision.
 */
@Composable
fun ApprovalsScreen(onBackToProjects: () -> Unit) {
    FeatureUnavailable(
        title = stringResource(R.string.approvals_title),
        purpose = stringResource(R.string.approvals_purpose),
        icon = DispatchIcons.Approvals,
        onBackToProjects = onBackToProjects,
        planned = listOf(
            stringResource(R.string.approvals_planned_detail),
            stringResource(R.string.approvals_planned_decide),
        ),
    )
}
