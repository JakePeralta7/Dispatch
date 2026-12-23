package com.dispatch.mobile.feature.tasks

import android.content.res.Configuration
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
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
import com.dispatch.mobile.core.ui.Avatar
import com.dispatch.mobile.core.ui.DispatchBackButton
import com.dispatch.mobile.core.ui.DispatchIconAction
import com.dispatch.mobile.core.ui.DispatchScaffold
import com.dispatch.mobile.core.ui.DispatchTopAppBar
import com.dispatch.mobile.core.ui.DueLabel
import com.dispatch.mobile.core.ui.EmptyState
import com.dispatch.mobile.core.ui.ErrorBanner
import com.dispatch.mobile.core.ui.ErrorState
import com.dispatch.mobile.core.ui.FilterPill
import com.dispatch.mobile.core.ui.KeyBadge
import com.dispatch.mobile.core.ui.OfflineBanner
import com.dispatch.mobile.core.ui.PriorityBadge
import com.dispatch.mobile.core.ui.SkeletonList
import com.dispatch.mobile.core.ui.StatusChip
import com.dispatch.mobile.core.ui.StatusCategory
import com.dispatch.mobile.server.ServerSession

@Composable
fun TaskListRoute(
    session: ServerSession,
    projectId: Long,
    projectName: String,
    onBack: () -> Unit,
    onOpenTask: (taskId: Long, projectName: String) -> Unit,
    viewModel: TaskListViewModel = viewModel(
        factory = viewModelFactory { initializer { TaskListViewModel(session, projectId, projectName) } },
    ),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    TaskListScreen(
        state = state,
        onAction = viewModel::onAction,
        onBack = onBack,
        onOpenTask = { taskId -> onOpenTask(taskId, projectName) },
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TaskListScreen(
    state: TaskListState,
    onAction: (TaskListAction) -> Unit,
    onBack: () -> Unit,
    onOpenTask: (taskId: Long) -> Unit,
    modifier: Modifier = Modifier,
) {
    val listState = rememberLazyListState()
    val hairline by remember { derivedStateOf { listState.canScrollBackward } }
    var sortMenu by remember { mutableStateOf(false) }
    val colors = DispatchTheme.colors
    DispatchScaffold(
        modifier = modifier,
        topBar = {
            DispatchTopAppBar(
                title = {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
                    ) {
                        Text(
                            text = state.projectName.ifBlank { stringResource(R.string.tasks_title) },
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f, fill = false),
                        )
                        if (state.tasks.isNotEmpty()) {
                            CountPill(count = state.tasks.size)
                        }
                    }
                },
                navigation = { DispatchBackButton(onBack) },
                hairline = hairline,
                actions = {
                    Box {
                        DispatchIconAction(
                            icon = DispatchIcons.Sort,
                            contentDescription = stringResource(R.string.tasks_sort),
                            onClick = { sortMenu = true },
                        )
                        DropdownMenu(expanded = sortMenu, onDismissRequest = { sortMenu = false }) {
                            TaskSort.entries.forEach { option ->
                                DropdownMenuItem(
                                    text = { Text(stringResource(option.labelRes())) },
                                    leadingIcon = if (state.sort == option) {
                                        { Icon(DispatchIcons.Check, contentDescription = null) }
                                    } else {
                                        null
                                    },
                                    onClick = {
                                        sortMenu = false
                                        onAction(TaskListAction.SortChanged(option))
                                    },
                                )
                            }
                        }
                    }
                    DispatchIconAction(
                        icon = DispatchIcons.Refresh,
                        contentDescription = stringResource(R.string.tasks_refresh),
                        onClick = { onAction(TaskListAction.Refresh) },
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
                    if (state.realtimeAttempted && state.realtime == RealtimeStatus.Disconnected) {
                        OfflineBanner(text = stringResource(R.string.tasks_offline))
                    }
                    if (state.statuses.isNotEmpty()) {
                        StatusFilters(state = state, onAction = onAction)
                    }
                    HorizontalDivider(color = colors.hairline)
                    // Hoisted out of the list states so a filter that hides every row
                    // cannot hide a failed refresh.
                    if (state.error != null && state.tasks.isNotEmpty()) {
                        ErrorBanner(
                            message = state.error,
                            modifier = Modifier.padding(horizontal = DispatchSpacing.screenInset, vertical = DispatchSpacing.sm),
                            onRetry = { onAction(TaskListAction.Refresh) },
                        )
                    }
                    PullToRefreshBox(
                        isRefreshing = state.refreshing,
                        onRefresh = { onAction(TaskListAction.Refresh) },
                        modifier = Modifier.fillMaxSize(),
                    ) {
                        val visible = state.visibleTasks()
                        when {
                            state.phase == TaskListState.Phase.Loading && state.tasks.isEmpty() ->
                                SkeletonList(rows = 8)
                            state.phase == TaskListState.Phase.Failed && state.tasks.isEmpty() -> ErrorState(
                                message = state.error ?: stringResource(R.string.tasks_error_default),
                                onRetry = { onAction(TaskListAction.Refresh) },
                            )
                            state.isEmpty -> EmptyState(
                                title = stringResource(R.string.tasks_empty_title),
                                detail = stringResource(R.string.tasks_empty_detail),
                            )
                            visible.isEmpty() -> EmptyState(
                                title = stringResource(R.string.tasks_empty_filtered_title),
                                detail = stringResource(R.string.tasks_empty_filtered_detail),
                                actionLabel = stringResource(R.string.tasks_show_all),
                                onAction = { onAction(TaskListAction.StatusFilterChanged(null)) },
                            )
                            else -> LazyColumn(
                                state = listState,
                                modifier = Modifier.fillMaxSize(),
                                contentPadding = PaddingValues(bottom = DispatchSpacing.xxl),
                            ) {
                                items(visible, key = { it.id }) { task ->
                                    TaskRow(task = task, onClick = { onOpenTask(task.id) })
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

private fun TaskSort.labelRes(): Int = when (this) {
    TaskSort.Default -> R.string.tasks_sort_default
    TaskSort.Due -> R.string.tasks_sort_due
    TaskSort.Priority -> R.string.tasks_sort_priority
}

@Composable
private fun CountPill(count: Int) {
    val description = pluralStringResource(R.plurals.tasks_count, count, count)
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

@Composable
private fun StatusFilters(state: TaskListState, onAction: (TaskListAction) -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .horizontalScroll(rememberScrollState())
            .padding(horizontal = DispatchSpacing.screenInset, vertical = DispatchSpacing.xs),
        horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        FilterPill(
            label = stringResource(R.string.tasks_filter_all),
            selected = state.filterStatus == null,
            onClick = { onAction(TaskListAction.StatusFilterChanged(null)) },
        )
        state.statuses.forEach { status ->
            FilterPill(
                label = status,
                selected = state.filterStatus == status,
                onClick = {
                    onAction(
                        TaskListAction.StatusFilterChanged(if (state.filterStatus == status) null else status),
                    )
                },
            )
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun TaskRow(task: TaskSummary, onClick: () -> Unit) {
    val category = StatusCategory.from(task.statusCategory)
    val assignee = task.assigneeName
    val openLabel = stringResource(R.string.tasks_open_task, task.title)
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClickLabel = openLabel, role = Role.Button, onClick = onClick)
            .padding(horizontal = DispatchSpacing.screenInset, vertical = DispatchSpacing.md),
        horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.md),
    ) {
        StatusGlyph(category = category, modifier = Modifier.padding(top = 2.dp))
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = task.title,
                style = MaterialTheme.typography.titleSmall,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            FlowRow(
                modifier = Modifier.padding(top = DispatchSpacing.xs),
                horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.xs),
                verticalArrangement = Arrangement.spacedBy(DispatchSpacing.xs),
            ) {
                KeyBadge(task.key)
                StatusChip(status = task.status, category = category)
                if (task.priority != "none") PriorityBadge(task.priority)
                DueLabel(task.dueDate)
            }
        }
        if (assignee != null) {
            Avatar(
                name = assignee,
                size = 28.dp,
                contentDescription = stringResource(R.string.tasks_assignee, assignee),
            )
        }
    }
}

@Preview(name = "Dark", showBackground = true, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Preview(name = "Dark 200% font", showBackground = true, uiMode = Configuration.UI_MODE_NIGHT_YES, fontScale = 2f)
@Preview(name = "Tablet", showBackground = true, widthDp = 1000, heightDp = 700)
@Composable
private fun TaskListScreenPreview() {
    DispatchTheme {
        TaskListScreen(
            state = TaskListState(
                phase = TaskListState.Phase.Ready,
                projectName = "Dispatch Android",
                realtime = RealtimeStatus.Connected,
                tasks = listOf(
                    TaskSummary(1, "DSP-101", "Add optimistic updates to the board", "In progress", "in_progress", "high", "2026-12-27", 3, "Ada Lovelace"),
                    TaskSummary(2, "DSP-102", "Document the setup flow", "Todo", "todo", "medium", null, 1, null),
                    TaskSummary(3, "DSP-103", "Fix the token refresh race", "Done", "done", "urgent", "2026-12-20", 2, "Grace Hopper"),
                ),
            ),
            onAction = {},
            onBack = {},
            onOpenTask = {},
        )
    }
}
