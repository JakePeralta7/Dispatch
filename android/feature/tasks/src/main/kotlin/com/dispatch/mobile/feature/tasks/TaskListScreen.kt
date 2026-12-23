package com.dispatch.mobile.feature.tasks

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Card
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.dispatch.mobile.core.design.DispatchColors
import com.dispatch.mobile.core.ui.EmptyState
import com.dispatch.mobile.core.ui.ErrorState
import com.dispatch.mobile.core.ui.LoadingState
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
    Scaffold(
        modifier = modifier,
        topBar = {
            TopAppBar(
                title = { Text(state.projectName.ifBlank { "Tasks" }) },
                navigationIcon = { TextButton(onClick = onBack) { Text("Back") } },
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
        ) {
            RealtimeBar(state)
            HorizontalDivider()
            when (state.phase) {
                TaskListState.Phase.Loading -> LoadingState("Loading tasks")
                TaskListState.Phase.Failed -> ErrorState(
                    message = state.error ?: "Could not load tasks.",
                    onRetry = { onAction(TaskListAction.Refresh) },
                )
                TaskListState.Phase.Ready ->
                    if (state.isEmpty) {
                        EmptyState(
                            title = "No tasks",
                            detail = "This project has no visible tasks.",
                        )
                    } else {
                        LazyColumn(modifier = Modifier.fillMaxSize()) {
                            items(state.tasks, key = { it.id }) { task ->
                                Card(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(horizontal = 16.dp, vertical = 4.dp)
                                        .clickable { onOpenTask(task.id) },
                                ) {
                                    Column(modifier = Modifier.padding(16.dp)) {
                                        Text(task.title, style = MaterialTheme.typography.titleSmall)
                                        Text(
                                            "${task.key} \u00b7 ${task.status} \u00b7 ${task.priority}" +
                                                (task.dueDate?.let { " \u00b7 due $it" } ?: ""),
                                            style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                    }
                                }
                            }
                        }
                    }
            }
        }
    }
}

@Composable
private fun RealtimeBar(state: TaskListState) {
    val (label, color) = when (state.realtime) {
        RealtimeStatus.Connected -> "Live" to DispatchColors.Success
        RealtimeStatus.Connecting -> "Connecting" to DispatchColors.Amber
        RealtimeStatus.Disconnected -> "Offline" to MaterialTheme.colorScheme.outline
    }
    Column(modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Surface(color = color, shape = CircleShape, modifier = Modifier.size(8.dp)) {}
            Text("Realtime: $label", style = MaterialTheme.typography.labelMedium)
        }
        state.realtimeError?.let { message ->
            Text(
                message,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
                modifier = Modifier.padding(top = 4.dp),
            )
        }
        if (state.activityLog.isNotEmpty()) {
            Text(
                "Recent activity hints (ids and verbs only)",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = 4.dp),
            )
            state.activityLog.forEach { hint ->
                Text(
                    hint,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}
