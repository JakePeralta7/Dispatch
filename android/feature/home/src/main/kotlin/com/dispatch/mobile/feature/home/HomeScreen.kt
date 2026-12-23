package com.dispatch.mobile.feature.home

import android.content.res.Configuration
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.dispatch.mobile.core.design.DispatchIcons
import com.dispatch.mobile.core.design.DispatchShapes
import com.dispatch.mobile.core.design.DispatchSpacing
import com.dispatch.mobile.core.design.DispatchTheme
import com.dispatch.mobile.core.design.DispatchTypography
import com.dispatch.mobile.core.ui.DispatchIconAction
import com.dispatch.mobile.core.ui.DispatchScaffold
import com.dispatch.mobile.core.ui.DispatchTopAppBar
import com.dispatch.mobile.core.ui.EmptyState
import com.dispatch.mobile.core.ui.ErrorBanner
import com.dispatch.mobile.core.ui.ErrorState
import com.dispatch.mobile.core.ui.KeyBadge
import com.dispatch.mobile.core.ui.SkeletonList
import com.dispatch.mobile.core.ui.StatusDot
import com.dispatch.mobile.core.ui.TopBarTitle
import com.dispatch.mobile.server.ServerSession

/** M0 home: the project list of the active server. */
@Composable
fun HomeRoute(
    session: ServerSession,
    onOpenProject: (id: Long, name: String) -> Unit,
    onOpenSearch: () -> Unit,
    onOpenSettings: () -> Unit,
    viewModel: HomeViewModel = viewModel(
        factory = viewModelFactory { initializer { HomeViewModel(session) } },
    ),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    HomeScreen(
        state = state,
        onAction = viewModel::onAction,
        onOpenProject = onOpenProject,
        onOpenSearch = onOpenSearch,
        onOpenSettings = onOpenSettings,
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeScreen(
    state: HomeState,
    onAction: (HomeAction) -> Unit,
    onOpenProject: (id: Long, name: String) -> Unit,
    onOpenSearch: () -> Unit,
    onOpenSettings: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val listState = rememberLazyListState()
    val hairline by remember { derivedStateOf { listState.canScrollBackward } }
    val colors = DispatchTheme.colors
    DispatchScaffold(
        modifier = modifier,
        topBar = {
            DispatchTopAppBar(
                title = { TopBarTitle(stringResource(R.string.home_app_title)) },
                hairline = hairline,                actions = {
                    DispatchIconAction(
                        icon = DispatchIcons.Search,
                        contentDescription = stringResource(com.dispatch.mobile.core.R.string.common_search),
                        onClick = onOpenSearch,
                    )
                },
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
        ) {
            Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.TopCenter) {
                Column(
                    modifier = Modifier
                        .widthIn(max = DispatchSpacing.contentMaxWidth)
                        .fillMaxSize(),
                ) {
                    ConnectionStrip(state = state, onAction = onAction, onOpenSettings = onOpenSettings)
                    HorizontalDivider(color = colors.hairline)
                    ProjectsHeader(count = state.projects.size)
                    PullToRefreshBox(
                        isRefreshing = state.refreshing,
                        onRefresh = { onAction(HomeAction.Refresh) },
                        modifier = Modifier.fillMaxSize(),
                    ) {
                        when {
                            state.phase == HomeState.Phase.Loading && state.projects.isEmpty() ->
                                SkeletonList(rows = 7)
                            state.phase == HomeState.Phase.Failed && state.projects.isEmpty() -> ErrorState(
                                message = state.error ?: stringResource(R.string.home_error_default),
                                onRetry = { onAction(HomeAction.Refresh) },
                            )
                            state.isEmpty -> EmptyState(
                                title = stringResource(R.string.home_empty_title),
                                detail = stringResource(R.string.home_empty_detail),
                                actionLabel = stringResource(R.string.home_refresh),
                                onAction = { onAction(HomeAction.Refresh) },
                            )
                            else -> LazyColumn(
                                state = listState,
                                modifier = Modifier.fillMaxSize(),
                                contentPadding = PaddingValues(bottom = DispatchSpacing.xxl),
                            ) {
                                state.error?.let { message ->
                                    item(key = "error") {
                                        ErrorBanner(
                                            message = message,
                                            modifier = Modifier.padding(DispatchSpacing.screenInset),
                                            onRetry = { onAction(HomeAction.Refresh) },
                                        )
                                    }
                                }
                                items(state.projects, key = { it.id }) { project ->
                                    ProjectRow(
                                        project = project,
                                        onClick = { onOpenProject(project.id, project.name) },
                                    )
                                    HorizontalDivider(color = colors.hairline)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

/** Server identity and state, with refresh/settings behind the overflow. */
@Composable
private fun ConnectionStrip(
    state: HomeState,
    onAction: (HomeAction) -> Unit,
    onOpenSettings: () -> Unit,
) {
    val colors = DispatchTheme.colors
    var menu by remember { mutableStateOf(false) }
    val label = when (state.connection) {
        HomeConnection.Connected -> stringResource(R.string.home_connection_connected)
        HomeConnection.Connecting -> stringResource(R.string.home_connection_connecting)
        HomeConnection.Offline -> stringResource(R.string.home_connection_offline)
        HomeConnection.Stale -> stringResource(R.string.home_connection_stale)
    }
    val dot = when (state.connection) {
        HomeConnection.Connected -> colors.success
        HomeConnection.Connecting, HomeConnection.Stale -> colors.warning
        HomeConnection.Offline -> colors.danger
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 44.dp)
            .padding(start = DispatchSpacing.screenInset, end = DispatchSpacing.xs),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
    ) {
        StatusDot(color = dot)
        Text(
            text = label,
            style = MaterialTheme.typography.labelMedium,
            color = colors.textMuted,
            maxLines = 1,
        )
        Text(
            text = state.serverHost,
            style = DispatchTypography.monoMedium,
            color = colors.textFaint,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f),
        )
        Box {
            IconButton(onClick = { menu = true }, modifier = Modifier.size(DispatchSpacing.touchTarget)) {
                Icon(
                    DispatchIcons.MoreVert,
                    contentDescription = stringResource(R.string.home_server_actions),
                    tint = colors.textMuted,
                )
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.home_refresh)) },
                    leadingIcon = { Icon(DispatchIcons.Refresh, contentDescription = null) },
                    onClick = {
                        menu = false
                        onAction(HomeAction.Refresh)
                    },
                )
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.home_open_settings)) },
                    leadingIcon = { Icon(DispatchIcons.Settings, contentDescription = null) },
                    onClick = {
                        menu = false
                        onOpenSettings()
                    },
                )
            }
        }
    }
}

@Composable
private fun ProjectsHeader(count: Int) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = DispatchSpacing.screenInset, vertical = DispatchSpacing.sm),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
    ) {
        Text(
            text = stringResource(R.string.home_projects_header),
            style = DispatchTypography.titleLarge,
            modifier = Modifier.weight(1f),
        )
        if (count > 0) {
            val description = pluralStringResource(R.plurals.home_project_count, count, count)
            Surface(
                color = DispatchTheme.colors.surfaceMuted,
                contentColor = DispatchTheme.colors.textMuted,
                shape = DispatchShapes.pill,
                modifier = Modifier.clearAndSetSemantics { contentDescription = description },
            ) {
                Text(
                    text = count.toString(),
                    style = DispatchTypography.monoMedium,
                    modifier = Modifier.padding(horizontal = DispatchSpacing.sm, vertical = 2.dp),
                )
            }
        }
    }
}

@Composable
private fun ProjectRow(project: ProjectSummary, onClick: () -> Unit) {
    val colors = DispatchTheme.colors
    val openLabel = stringResource(R.string.home_open_project, project.name)
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = DispatchSpacing.projectRowHeight)
            .clickable(onClickLabel = openLabel, role = Role.Button, onClick = onClick)
            .padding(horizontal = DispatchSpacing.screenInset, vertical = DispatchSpacing.sm),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.md),
    ) {
        KeyBadge(project.keyPrefix.take(4))
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = project.name,
                style = MaterialTheme.typography.titleMedium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                text = stringResource(
                    R.string.home_project_meta,
                    project.keyPrefix,
                    project.role.replaceFirstChar { it.uppercase() },
                ),
                style = MaterialTheme.typography.bodySmall,
                color = colors.textFaint,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        Icon(
            DispatchIcons.ChevronRight,
            contentDescription = null,
            tint = colors.textFaint,
            modifier = Modifier.size(18.dp),
        )
    }
}

@Preview(name = "Light", showBackground = true)
@Preview(name = "Dark", showBackground = true, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Preview(name = "Tablet", showBackground = true, widthDp = 1000, heightDp = 700)
@Composable
private fun HomeScreenPreview() {
    DispatchTheme {
        HomeScreen(
            state = HomeState(
                phase = HomeState.Phase.Ready,
                projects = listOf(
                    ProjectSummary(1, "Ecosystem Architecture Backlog", "EAB", "owner"),
                    ProjectSummary(2, "Dispatch", "DSP", "admin"),
                    ProjectSummary(3, "Ampy3", "AMPY3", "member"),
                ),
                serverHost = "10.0.2.2",
            ),
            onAction = {},
            onOpenProject = { _, _ -> },
            onOpenSearch = {},
            onOpenSettings = {},
        )
    }
}
