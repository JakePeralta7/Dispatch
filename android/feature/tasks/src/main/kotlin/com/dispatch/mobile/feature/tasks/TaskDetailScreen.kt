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
import com.dispatch.mobile.core.design.DispatchTheme
import io.github.jakeperalta7.uicomponents.kit.EcosystemTheme
import com.dispatch.mobile.core.R as CoreR
import com.dispatch.mobile.core.ui.DueLabel
import com.dispatch.mobile.core.ui.PriorityBadge
import com.dispatch.mobile.core.ui.StatusChip
import com.dispatch.mobile.core.ui.StatusCategory
import com.dispatch.mobile.core.ui.TagChip
import com.dispatch.mobile.server.ServerSession
import io.github.jakeperalta7.uicomponents.kit.EcosystemAvatar
import io.github.jakeperalta7.uicomponents.kit.EcosystemBackButton
import io.github.jakeperalta7.uicomponents.kit.EcosystemErrorBanner
import io.github.jakeperalta7.uicomponents.kit.EcosystemErrorState
import io.github.jakeperalta7.uicomponents.kit.EcosystemIconButton
import io.github.jakeperalta7.uicomponents.kit.EcosystemIcons
import io.github.jakeperalta7.uicomponents.kit.EcosystemKeyBadge
import io.github.jakeperalta7.uicomponents.kit.EcosystemPropertyRow
import io.github.jakeperalta7.uicomponents.kit.EcosystemScaffold
import io.github.jakeperalta7.uicomponents.kit.EcosystemTopAppBar
import com.dispatch.mobile.core.design.DispatchIcons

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
    val colors = EcosystemTheme.colors
    EcosystemScaffold(
        modifier = modifier,
        topBar = {
            EcosystemTopAppBar(
                title = {
                    Text(
                        text = state.task?.key ?: stringResource(R.string.task_detail_title),
                        style = EcosystemTheme.typography.monoLarge,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                },
                navigation = { EcosystemBackButton(onClick = onBack, contentDescription = stringResource(CoreR.string.common_back)) },
                actions = {
                    Box {
                        EcosystemIconButton(
                            icon = EcosystemIcons.MoreVert,
                            contentDescription = stringResource(R.string.task_detail_actions),
                            onClick = { menu = true },
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                            DropdownMenuItem(
                                text = { Text(stringResource(R.string.task_detail_refresh)) },
                                leadingIcon = { Icon(EcosystemIcons.Refresh, contentDescription = null) },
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
            state.phase == TaskDetailState.Phase.Failed && state.task == null -> EcosystemErrorState(
                title = stringResource(CoreR.string.common_something_went_wrong),
                message = state.error ?: stringResource(R.string.task_detail_error_default),
                modifier = Modifier.padding(padding),
                retryLabel = stringResource(CoreR.string.common_retry),
                onRetry = { onAction(TaskDetailAction.Refresh) },
            )
            state.task != null -> {
                val task = state.task ?: return@EcosystemScaffold
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(padding),
                    contentAlignment = Alignment.TopCenter,
                ) {
                    Column(
                        modifier = Modifier
                            .widthIn(max = EcosystemTheme.spacing.contentMaxWidth)
                            .fillMaxSize()
                            .verticalScroll(rememberScrollState())
                            .padding(horizontal = EcosystemTheme.spacing.screenInset, vertical = EcosystemTheme.spacing.lg),
                        verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.lg),
                    ) {
                        state.error?.let { message ->
                            EcosystemErrorBanner(
                                message = message,
                                retryLabel = stringResource(CoreR.string.common_retry),
                                onRetry = { onAction(TaskDetailAction.Refresh) },
                            )
                        }
                        Text(
                            text = task.title,
                            style = EcosystemTheme.typography.headline,
                            color = MaterialTheme.colorScheme.onSurface,
                        )
                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm),
                            verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.xs),
                        ) {
                            StatusChip(task.status, StatusCategory.from(task.statusCategory))
                            PriorityBadge(task.priority)
                            DueLabel(task.dueDate)
                        }
                        Breadcrumb(projectName = projectName, projectId = task.projectId, key = task.key)
                        HorizontalDivider(color = colors.hairline)
                        EcosystemPropertyRow(label = stringResource(R.string.task_detail_assignee)) {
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
                                    horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm),
                                ) {
                                    EcosystemAvatar(name = assignee, size = 20.dp)
                                    Text(assignee, style = MaterialTheme.typography.bodyMedium)
                                }
                            }
                        }
                        EcosystemPropertyRow(label = stringResource(R.string.task_detail_due)) {
                            DueLabel(task.dueDate)
                        }
                        EcosystemPropertyRow(label = stringResource(R.string.task_detail_subtasks)) {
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
                        Column(verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm)) {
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
                            Column(verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm)) {
                                Text(
                                    stringResource(R.string.task_detail_tags),
                                    style = MaterialTheme.typography.titleMedium,
                                )
                                FlowRow(
                                    horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm),
                                    verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.xs),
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
                                modifier = Modifier.padding(bottom = EcosystemTheme.spacing.sm),
                            )
                            EcosystemPropertyRow(label = stringResource(R.string.task_detail_version)) {
                                Text("v${task.version}", style = EcosystemTheme.typography.monoMedium)
                            }
                            EcosystemPropertyRow(label = stringResource(R.string.task_detail_task_id)) {
                                Text("#${task.id}", style = EcosystemTheme.typography.monoMedium)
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
        horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.xs),
    ) {
        Text(
            text = projectName.ifBlank { stringResource(R.string.task_detail_project) + " $projectId" },
            style = MaterialTheme.typography.bodySmall,
            color = EcosystemTheme.colors.textMuted,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Icon(
            EcosystemIcons.ChevronRight,
            contentDescription = null,
            tint = EcosystemTheme.colors.textFaint,
            modifier = Modifier.size(14.dp),
        )
        Text(key, style = EcosystemTheme.typography.monoSmall, color = EcosystemTheme.colors.textFaint)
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
            color = EcosystemTheme.colors.textFaint,
        )
    } else {
        Column(verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.md)) {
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
    val colors = EcosystemTheme.colors
    val fraction = if (task.subtaskTotal > 0) {
        task.subtaskDone.toFloat() / task.subtaskTotal
    } else {
        0f
    }
    Column(verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm)) {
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
                .clip(EcosystemTheme.shapes.pill)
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
                    .padding(vertical = EcosystemTheme.spacing.sm),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm),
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
                EcosystemKeyBadge(subtask.key)
            }
        }
    }
}

@Composable
private fun ReadOnlyNotice() {
    val colors = EcosystemTheme.colors
    Surface(
        color = colors.surfaceMuted,
        contentColor = colors.textMuted,
        shape = EcosystemTheme.shapes.card,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier.padding(EcosystemTheme.spacing.md),
            horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm),
            verticalAlignment = Alignment.Top,
        ) {
            Icon(EcosystemIcons.Info, contentDescription = null, modifier = Modifier.size(18.dp))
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
            .padding(EcosystemTheme.spacing.screenInset)
            .clearAndSetSemantics { contentDescription = label },
        verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.md),
    ) {
        SkeletonBar(widthFraction = 0.8f, height = 28)
        SkeletonBar(widthFraction = 0.4f, height = 14)
        Row(horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm)) {
            repeat(3) { SkeletonBar(widthFraction = 0f, height = 24, width = 80) }
        }
        HorizontalDivider(color = EcosystemTheme.colors.hairline)
        repeat(4) {
            Row(horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.md)) {
                SkeletonBar(widthFraction = 0f, height = 12, width = 80)
                SkeletonBar(widthFraction = 1f, height = 12)
            }
        }
        HorizontalDivider(color = EcosystemTheme.colors.hairline)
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
            .background(EcosystemTheme.colors.surfaceMuted),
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
