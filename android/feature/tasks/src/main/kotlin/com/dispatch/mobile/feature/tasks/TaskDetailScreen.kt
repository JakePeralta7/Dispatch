package com.dispatch.mobile.feature.tasks

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.dispatch.mobile.core.ui.ErrorState
import com.dispatch.mobile.core.ui.LoadingState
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
    Scaffold(
        modifier = modifier,
        topBar = {
            TopAppBar(
                title = { Text(state.task?.key ?: "Task") },
                navigationIcon = { TextButton(onClick = onBack) { Text("Back") } },
            )
        },
    ) { padding ->
        when (state.phase) {
            TaskDetailState.Phase.Loading -> LoadingState("Loading task")
            TaskDetailState.Phase.Failed -> ErrorState(
                message = state.error ?: "Could not load the task.",
                onRetry = { onAction(TaskDetailAction.Refresh) },
            )
            TaskDetailState.Phase.Ready -> {
                val task = state.task ?: return@Scaffold
                Column(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(padding)
                        .verticalScroll(rememberScrollState())
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text(task.title, style = MaterialTheme.typography.headlineSmall)
                    Text(
                        "${task.key} \u00b7 ${projectName.ifBlank { "Project ${task.projectId}" }}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    HorizontalDivider()
                    Field("Status", task.status)
                    Field("Priority", task.priority)
                    Field("Due", task.dueDate ?: "None")
                    Field("Subtasks", "${task.subtaskDone}/${task.subtaskTotal}")
                    Field("Version", task.version.toString())
                    if (task.tags.isNotEmpty()) Field("Tags", task.tags.joinToString(", "))
                    HorizontalDivider()
                    Text("Description", style = MaterialTheme.typography.titleSmall)
                    Text(
                        task.description.ifBlank { "No description." },
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    Text(
                        "Read-only in M0. Editing (version-checked status/priority/due) and comments are M1.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(top = 8.dp),
                    )
                }
            }
        }
    }
}

@Composable
private fun Field(label: String, value: String) {
    Row(modifier = Modifier.fillMaxWidth()) {
        Text(
            label,
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(end = 12.dp),
        )
        Text(value, style = MaterialTheme.typography.bodyMedium)
    }
}
