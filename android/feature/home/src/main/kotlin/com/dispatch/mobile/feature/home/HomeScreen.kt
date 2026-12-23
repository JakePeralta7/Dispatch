package com.dispatch.mobile.feature.home

import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Card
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
import com.dispatch.mobile.core.ui.EmptyState
import com.dispatch.mobile.core.ui.ErrorState
import com.dispatch.mobile.core.ui.LoadingState
import com.dispatch.mobile.server.ServerSession

/** M0 home: project list plus navigation to every feature surface. */
@Composable
fun HomeRoute(
    session: ServerSession,
    onOpenProject: (id: Long, name: String) -> Unit,
    onOpenInbox: () -> Unit,
    onOpenApprovals: () -> Unit,
    onOpenSearch: () -> Unit,
    onOpenSettings: () -> Unit,
    onOpenSystem: () -> Unit,
    onOpenDevtools: () -> Unit,
    onSignOut: () -> Unit,
    showDevtools: Boolean = false,
    viewModel: HomeViewModel = viewModel(
        factory = viewModelFactory { initializer { HomeViewModel(session) } },
    ),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    HomeScreen(
        state = state,
        onAction = viewModel::onAction,
        onOpenProject = onOpenProject,
        onOpenInbox = onOpenInbox,
        onOpenApprovals = onOpenApprovals,
        onOpenSearch = onOpenSearch,
        onOpenSettings = onOpenSettings,
        onOpenSystem = onOpenSystem,
        onOpenDevtools = onOpenDevtools,
        onSignOut = onSignOut,
        showDevtools = showDevtools,
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeScreen(
    state: HomeState,
    onAction: (HomeAction) -> Unit,
    onOpenProject: (id: Long, name: String) -> Unit,
    onOpenInbox: () -> Unit,
    onOpenApprovals: () -> Unit,
    onOpenSearch: () -> Unit,
    onOpenSettings: () -> Unit,
    onOpenSystem: () -> Unit,
    onOpenDevtools: () -> Unit,
    onSignOut: () -> Unit,
    showDevtools: Boolean = false,
    modifier: Modifier = Modifier,
) {
    Scaffold(
        modifier = modifier,
        topBar = {
            TopAppBar(
                title = { Text("Dispatch") },
                actions = {
                    TextButton(onClick = onSignOut) { Text("Sign out") }
                },
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
        ) {
            if (state.serverHost.isNotBlank()) {
                Text(
                    state.serverHost,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
                )
            }
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState())
                    .padding(horizontal = 12.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                AssistChip(onClick = onOpenInbox, label = { Text("Inbox") })
                AssistChip(onClick = onOpenApprovals, label = { Text("Approvals") })
                AssistChip(onClick = onOpenSearch, label = { Text("Search") })
                AssistChip(onClick = onOpenSettings, label = { Text("Settings") })
                AssistChip(onClick = onOpenSystem, label = { Text("System") })
                if (showDevtools) {
                    AssistChip(onClick = onOpenDevtools, label = { Text("Devtools") })
                }
            }
            HorizontalDivider(modifier = Modifier.padding(top = 8.dp))
            Text(
                "Projects",
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.padding(horizontal = 16.dp, vertical = 12.dp),
            )
            when (state.phase) {
                HomeState.Phase.Loading -> LoadingState("Loading projects")
                HomeState.Phase.Failed -> ErrorState(
                    message = state.error ?: "Could not load projects.",
                    onRetry = { onAction(HomeAction.Refresh) },
                )
                HomeState.Phase.Ready ->
                    if (state.isEmpty) {
                        EmptyState(
                            title = "No projects",
                            detail = "This account is not a member of any project yet.",
                        )
                    } else {
                        LazyColumn(modifier = Modifier.fillMaxSize()) {
                            items(state.projects, key = { it.id }) { project ->
                                Card(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(horizontal = 16.dp, vertical = 4.dp)
                                        .clickable { onOpenProject(project.id, project.name) },
                                ) {
                                    Column(modifier = Modifier.padding(16.dp)) {
                                        Text(project.name, style = MaterialTheme.typography.titleSmall)
                                        Text(
                                            "${project.keyPrefix} \u00b7 ${project.role}",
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
