package com.dispatch.mobile.feature.system

import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import com.dispatch.mobile.core.ui.FeatureUnavailable
import io.github.jakeperalta7.uicomponents.kit.EcosystemIcons

/**
 * M0 stub for OS integration. FCM sits behind a PushTokenProvider interface in
 * M1, with an inert no-push flavor; no Firebase config is added in M0.
 */
@Composable
fun SystemScreen(onBack: () -> Unit, onBackToProjects: () -> Unit) {
    FeatureUnavailable(
        title = stringResource(R.string.system_title),
        purpose = stringResource(R.string.system_purpose),
        icon = EcosystemIcons.Info,
        onBack = onBack,
        onBackToProjects = onBackToProjects,
        planned = listOf(
            stringResource(R.string.system_planned_channels),
            stringResource(R.string.system_planned_push),
            stringResource(R.string.system_planned_work),
        ),
    )
}
