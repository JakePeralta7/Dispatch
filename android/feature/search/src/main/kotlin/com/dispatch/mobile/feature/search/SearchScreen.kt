package com.dispatch.mobile.feature.search

import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import com.dispatch.mobile.core.design.DispatchIcons
import com.dispatch.mobile.core.ui.FeatureUnavailable

/** M0 stub: navigation is wired, behavior lands in M1. */
@Composable
fun SearchScreen(onBack: () -> Unit, onBackToProjects: () -> Unit) {
    FeatureUnavailable(
        title = stringResource(R.string.search_title),
        purpose = stringResource(R.string.search_purpose),
        icon = DispatchIcons.Search,
        onBack = onBack,
        onBackToProjects = onBackToProjects,
        planned = listOf(
            stringResource(R.string.search_planned_query),
            stringResource(R.string.search_planned_recent),
        ),
    )
}
