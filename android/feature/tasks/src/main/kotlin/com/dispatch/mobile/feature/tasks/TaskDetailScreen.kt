package com.dispatch.mobile.feature.tasks

import android.content.res.Configuration
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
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
import com.dispatch.mobile.core.ui.ErrorBanner
import com.dispatch.mobile.core.ui.ErrorState
import com.dispatch.mobile.core.ui.KeyBadge
import com.dispatch.mobile.core.ui.PriorityBadge
import com.dispatch.mobile.core.ui.PropertyRow
import com.dispatch.mobile.core.ui.StatusChip
import com.dispatch.mobile.core.ui.StatusCategory
import com.dispatch.mobile.core.ui.TagChip
import com.dispatch.mobile.server.ServerSession

@Composable
fun TaskDetailRoute(
    session: ServerSession,
    taskId: Long,
    projectName: String,
    onBack: () -> Unit,
    viewModel: TaskDetailViewModel = viewModel(
        factory = viewModelFactory { initializer { TaskDetailViewModel(session, taskId) } },
    ),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    TaskDetailScreen(
        state = state,
        projectName = projectName,
        onAction = viewModel::onAction,
        onBack = onBack,
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TaskDetailScreen(
    state: TaskDetailState,
    projectName: String,
    onAction: (TaskDetailAction) -> Unit,
    onBack: () -> Unit,
    modifier: Modifier = Modifier,
) {
    var menu by remember { mutableStateOf(false) }
    val colors = DispatchTheme.colors
    DispatchScaffold(
        modifier = modifier,
        topBar = {
            DispatchTopAppBar(
                title = {
                    Text(
                        text = state.task?.key ?: stringResource(R.string.task_detail_title),
                        style = DispatchTypography.monoLarge,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                },
                navigation = { DispatchBackButton(onBack) },
                actions = {
                    Box {
                        DispatchIconAction(
                            icon = DispatchIcons.MoreVert,
                            contentDescription = stringResource(R.string.task_detail_actions),
                            onClick = { menu = true },
                        )
                        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                            DropdownMenuItem(
                                text = { Text(stringResource(R.string.task_detail_refresh)) },
                                leadingIcon = { Icon(DispatchIcons.Refresh, contentDescription = null) },
                                onClick = {
                                    menu = false
                                    onAction(TaskDetailAction.Refresh)
                                },
                            )
                        }
                    }
                },
            )
        },
    ) { padding ->
        when {
            state.phase == TaskDetailState.Phase.Loading && state.task == null ->
                DetailSkeleton(modifier = Modifier.padding(padding))
            state.phase == TaskDetailState.Phase.Failed && state.task == null -> ErrorState(
                message = state.error ?: stringResource(R.string.task_detail_error_default),
                modifier = Modifier.padding(padding),
                onRetry = { onAction(TaskDetailAction.Refresh) },
            )
            state.task != null -> {
                val task = state.task ?: return@DispatchScaffold
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(padding),
                    contentAlignment = Alignment.TopCenter,
                ) {
                    Column(
                        modifier = Modifier
                            .widthIn(max = DispatchSpacing.contentMaxWidth)
                            .fillMaxSize()
                            .verticalScroll(rememberScrollState())
                            .padding(horizontal = DispatchSpacing.screenInset, vertical = DispatchSpacing.lg),
                        verticalArrangement = Arrangement.spacedBy(DispatchSpacing.lg),
                    ) {
                        state.error?.let { message ->
                            ErrorBanner(
                                message = message,
                                onRetry = { onAction(TaskDetailAction.Refresh) },
                            )
                        }
                        Text(
                            text = task.title,
                            style = DispatchTypography.headline,
                            color = MaterialTheme.colorScheme.onSurface,
                        )
                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
                            verticalArrangement = Arrangement.spacedBy(DispatchSpacing.xs),
                        ) {
                            StatusChip(task.status, StatusCategory.from(task.statusCategory))
                            PriorityBadge(task.priority)
                            DueLabel(task.dueDate)
                        }
                        Breadcrumb(projectName = projectName, projectId = task.projectId, key = task.key)
                        HorizontalDivider(color = colors.hairline)
                        PropertyRow(label = stringResource(R.string.task_detail_assignee)) {
                            val assignee = task.assigneeName
                            if (assignee == null) {
                                Text(
                                    stringResource(R.string.tasks_unassigned),
                                    style = MaterialTheme.typography.bodyMedium,
                                    color = colors.textMuted,
                                )
                            } else {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
                                ) {
                                    Avatar(name = assignee, size = 20.dp)
                                    Text(assignee, style = MaterialTheme.typography.bodyMedium)
                                }
                            }
                        }
                        PropertyRow(label = stringResource(R.string.task_detail_due)) {
                            DueLabel(task.dueDate)
                        }
                        PropertyRow(label = stringResource(R.string.task_detail_subtasks)) {
                            Text(
                                pluralStringResource(
                                    R.plurals.task_detail_subtask_progress,
                                    task.subtaskDone,
                                    task.subtaskDone,
                                    task.subtaskTotal,
                                ),
                                style = MaterialTheme.typography.bodyMedium,
                            )
                        }
                        HorizontalDivider(color = colors.hairline)
                        Column(verticalArrangement = Arrangement.spacedBy(DispatchSpacing.sm)) {
                            Text(
                                stringResource(R.string.task_detail_description),
                                style = MaterialTheme.typography.titleMedium,
                            )
                            DescriptionBody(task.description)
                        }
                        if (task.subtasks.isNotEmpty()) {
                            SubtaskSection(task)
                        }
                        if (task.tags.isNotEmpty()) {
                            Column(verticalArrangement = Arrangement.spacedBy(DispatchSpacing.sm)) {
                                Text(
                                    stringResource(R.string.task_detail_tags),
                                    style = MaterialTheme.typography.titleMedium,
                                )
                                FlowRow(
                                    horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
                                    verticalArrangement = Arrangement.spacedBy(DispatchSpacing.xs),
                                ) {
                                    task.tags.forEach { tag -> TagChip(name = tag.name, color = tag.color) }
                                }
                            }
                        }
                        HorizontalDivider(color = colors.hairline)
                        Column {
                            Text(
                                stringResource(R.string.task_detail_details),
                                style = MaterialTheme.typography.titleMedium,
                                modifier = Modifier.padding(bottom = DispatchSpacing.sm),
                            )
                            PropertyRow(label = stringResource(R.string.task_detail_version)) {
                                Text("v${task.version}", style = DispatchTypography.monoMedium)
                            }
                            PropertyRow(label = stringResource(R.string.task_detail_task_id)) {
                                Text("#${task.id}", style = DispatchTypography.monoMedium)
                            }
                        }
                        ReadOnlyNotice()
                    }
                }
            }
        }
    }
}

@Composable
private fun Breadcrumb(projectName: String, projectId: Long, key: String) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.xs),
    ) {
        Text(
            text = projectName.ifBlank { stringResource(R.string.task_detail_project) + " $projectId" },
            style = MaterialTheme.typography.bodySmall,
            color = DispatchTheme.colors.textMuted,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Icon(
            DispatchIcons.ChevronRight,
            contentDescription = null,
            tint = DispatchTheme.colors.textFaint,
            modifier = Modifier.size(14.dp),
        )
        Text(key, style = DispatchTypography.monoSmall, color = DispatchTheme.colors.textFaint)
    }
}

@Composable
private fun DescriptionBody(text: String) {
    val paragraphs = remember(text) {
        text.trim().split(Regex("\\n\\s*\\n")).filter { it.isNotBlank() }
    }
    if (paragraphs.isEmpty()) {
        Text(
            stringResource(R.string.task_detail_no_description),
            style = MaterialTheme.typography.bodyMedium,
            color = DispatchTheme.colors.textFaint,
        )
    } else {
        Column(verticalArrangement = Arrangement.spacedBy(DispatchSpacing.md)) {
            paragraphs.forEach { paragraph ->
                Text(
                    text = paragraph.trim(),
                    style = MaterialTheme.typography.bodyMedium.copy(lineHeight = 22.sp),
                    color = MaterialTheme.colorScheme.onSurface,
                )
            }
        }
    }
}

@Composable
private fun SubtaskSection(task: TaskDetailView) {
    val colors = DispatchTheme.colors
    val fraction = if (task.subtaskTotal > 0) {
        task.subtaskDone.toFloat() / task.subtaskTotal
    } else {
        0f
    }
    Column(verticalArrangement = Arrangement.spacedBy(DispatchSpacing.sm)) {
        Text(stringResource(R.string.task_detail_subtasks), style = MaterialTheme.typography.titleMedium)
        val progressDescription = stringResource(R.string.task_detail_subtask_progress_label) + ": " +
            pluralStringResource(
                R.plurals.task_detail_subtask_progress,
                task.subtaskDone,
                task.subtaskDone,
                task.subtaskTotal,
            )
        LinearProgressIndicator(
            progress = { fraction },
            modifier = Modifier
                .fillMaxWidth()
                .height(6.dp)
                .clip(DispatchShapes.pill)
                .clearAndSetSemantics { contentDescription = progressDescription },
            color = colors.onSuccessContainer,
            trackColor = colors.surfaceMuted,
        )
        Text(
            pluralStringResource(
                R.plurals.task_detail_subtask_progress,
                task.subtaskDone,
                task.subtaskDone,
                task.subtaskTotal,
            ),
            style = MaterialTheme.typography.labelMedium,
            color = colors.textMuted,
        )
        task.subtasks.forEach { subtask ->
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = DispatchSpacing.sm),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
            ) {
                Icon(
                    if (subtask.done) DispatchIcons.CheckCircle else DispatchIcons.CircleOutline,
                    contentDescription = if (subtask.done) {
                        stringResource(R.string.task_detail_subtask_done)
                    } else {
                        stringResource(R.string.task_detail_subtask_open)
                    },
                    tint = if (subtask.done) colors.onSuccessContainer else colors.onNeutralContainer,
                    modifier = Modifier.size(18.dp),
                )
                Text(
                    subtask.title,
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.weight(1f),
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                KeyBadge(subtask.key)
            }
        }
    }
}

@Composable
private fun ReadOnlyNotice() {
    val colors = DispatchTheme.colors
    Surface(
        color = colors.surfaceMuted,
        contentColor = colors.textMuted,
        shape = DispatchShapes.card,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier.padding(DispatchSpacing.md),
            horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
            verticalAlignment = Alignment.Top,
        ) {
            Icon(DispatchIcons.Info, contentDescription = null, modifier = Modifier.size(18.dp))
            Text(
                stringResource(R.string.task_detail_read_only),
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

@Composable
private fun DetailSkeleton(modifier: Modifier = Modifier) {
    val label = stringResource(com.dispatch.mobile.core.R.string.common_loading_content)
    Column(
        modifier = modifier
            .fillMaxSize()
            .padding(DispatchSpacing.screenInset)
            .clearAndSetSemantics { contentDescription = label },
        verticalArrangement = Arrangement.spacedBy(DispatchSpacing.md),
    ) {
        SkeletonBar(widthFraction = 0.8f, height = 28)
        SkeletonBar(widthFraction = 0.4f, height = 14)
        Row(horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm)) {
            repeat(3) { SkeletonBar(widthFraction = 0f, height = 24, width = 80) }
        }
        HorizontalDivider(color = DispatchTheme.colors.hairline)
        repeat(4) {
            Row(horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.md)) {
                SkeletonBar(widthFraction = 0f, height = 12, width = 80)
                SkeletonBar(widthFraction = 1f, height = 12)
            }
        }
        HorizontalDivider(color = DispatchTheme.colors.hairline)
        SkeletonBar(widthFraction = 0.3f, height = 16)
        SkeletonBar(widthFraction = 1f, height = 12)
        SkeletonBar(widthFraction = 0.9f, height = 12)
        SkeletonBar(widthFraction = 0.6f, height = 12)
    }
}

@Composable
private fun SkeletonBar(
    widthFraction: Float,
    height: Int,
    width: Int = 0,
) {
    val size = if (width > 0) {
        Modifier.size(width.dp, height.dp)
    } else {
        Modifier.fillMaxWidth(widthFraction).height(height.dp)
    }
    Box(
        modifier = size
            .clip(RoundedCornerShape(4.dp))
            .background(DispatchTheme.colors.surfaceMuted),
    )
}

@Preview(name = "Dark", showBackground = true, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Preview(name = "Light", showBackground = true)
@Composable
private fun TaskDetailScreenPreview() {
    DispatchTheme {
        TaskDetailScreen(
            state = TaskDetailState(
                phase = TaskDetailState.Phase.Ready,
                task = TaskDetailView(
                    id = 9,
                    key = "DSP-123",
                    title = "Design the task detail screen",
                    description = "The detail view leads with the title, then status, priority " +
                        "and due chips.\n\nProperties align in a label column, and long " +
                        "descriptions keep paragraph spacing.",
                    status = "In progress",
                    statusCategory = "in_progress",
                    priority = "high",
                    dueDate = "2026-12-27",
                    projectId = 1,
                    version = 4,
                    tags = listOf(TagView("android", "#B35309"), TagView("design", null)),
                    subtaskTotal = 3,
                    subtaskDone = 1,
                    subtasks = listOf(
                        SubtaskView("DSP-130", "Write the layout", done = true),
                        SubtaskView("DSP-131", "Add previews", done = false),
                        SubtaskView("DSP-132", "Polish spacing", done = false),
                    ),
                    assigneeName = "Ada Lovelace",
                ),
            ),
            projectName = "Dispatch Android",
            onAction = {},
            onBack = {},
        )
    }
}
