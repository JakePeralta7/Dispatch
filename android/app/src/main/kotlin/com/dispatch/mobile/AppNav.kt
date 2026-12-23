package com.dispatch.mobile

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation3.runtime.NavEntry
import androidx.navigation3.runtime.NavKey
import androidx.navigation3.runtime.rememberNavBackStack
import androidx.navigation3.ui.NavDisplay
import com.dispatch.mobile.devtools.DevtoolsScreen
import com.dispatch.mobile.feature.approvals.ApprovalsScreen
import com.dispatch.mobile.feature.home.HomeRoute
import com.dispatch.mobile.feature.inbox.InboxScreen
import com.dispatch.mobile.feature.search.SearchScreen
import com.dispatch.mobile.feature.settings.SettingsScreen
import com.dispatch.mobile.feature.system.SystemScreen
import com.dispatch.mobile.feature.tasks.TaskDetailRoute
import com.dispatch.mobile.feature.tasks.TaskListRoute
import com.dispatch.mobile.navigation.EntryViewModelScope
import com.dispatch.mobile.navigation.EntryViewModelStoreHolder
import com.dispatch.mobile.server.ServerSession
import com.dispatch.mobile.server.storage.ServerEntry
import kotlinx.serialization.Serializable

/** Every destination in M0. Feature modules never navigate themselves; :app wires these. */
@Serializable
sealed interface AppRoute : NavKey

@Serializable
data object HomeKey : AppRoute

@Serializable
data class ProjectTasksKey(val projectId: Long, val projectName: String) : AppRoute

@Serializable
data class TaskDetailKey(val taskId: Long, val projectName: String) : AppRoute

@Serializable
data object InboxKey : AppRoute

@Serializable
data object ApprovalsKey : AppRoute

@Serializable
data object SearchKey : AppRoute

@Serializable
data object SettingsKey : AppRoute

@Serializable
data object SystemKey : AppRoute

@Serializable
data object DevtoolsKey : AppRoute

/** Stable per-live-entry key for the entry-scoped ViewModel stores. */
internal fun routeKey(route: AppRoute): String = when (route) {
    HomeKey -> "home"
    is ProjectTasksKey -> "tasks-${route.projectId}"
    is TaskDetailKey -> "task-${route.taskId}"
    InboxKey -> "inbox"
    ApprovalsKey -> "approvals"
    SearchKey -> "search"
    SettingsKey -> "settings"
    SystemKey -> "system"
    DevtoolsKey -> "devtools"
}

@Composable
fun DispatchNav(
    session: ServerSession,
    entry: ServerEntry,
    appVersion: String,
    onSignOut: () -> Unit,
) {
    val backStack = rememberNavBackStack(HomeKey)
    // Activity-scoped holder; each NavEntry below gets its own store from it.
    val holder: EntryViewModelStoreHolder = viewModel()
    // Keep stores for entries still in the back stack. NavDisplay stops
    // composing entries below the top on forward navigation and the whole
    // tree on rotation, so disposal alone must never clear a store.
    val routeKeys = backStack.mapNotNull { route -> (route as? AppRoute)?.let(::routeKey) }.toSet()
    LaunchedEffect(routeKeys) { holder.retain(routeKeys) }
    val back: () -> Unit = { backStack.removeLastOrNull() }
    fun push(route: AppRoute) {
        // Guard against double taps pushing two entries that would share a key.
        if (backStack.lastOrNull() != route) backStack.add(route)
    }
    NavDisplay(
        backStack = backStack,
        onBack = back,
        entryProvider = { route ->
            when (route) {
                HomeKey -> NavEntry(route) {
                    EntryViewModelScope(routeKey(HomeKey), holder) {
                        HomeRoute(
                            session = session,
                            showDevtools = BuildConfig.DEBUG,
                            onSignOut = onSignOut,
                            onOpenProject = { id, name -> push(ProjectTasksKey(id, name)) },
                            onOpenInbox = { push(InboxKey) },
                            onOpenApprovals = { push(ApprovalsKey) },
                            onOpenSearch = { push(SearchKey) },
                            onOpenSettings = { push(SettingsKey) },
                            onOpenSystem = { push(SystemKey) },
                            onOpenDevtools = { push(DevtoolsKey) },
                        )
                    }
                }
                is ProjectTasksKey -> NavEntry(route) {
                    EntryViewModelScope(routeKey(route), holder) {
                        TaskListRoute(
                            session = session,
                            projectId = route.projectId,
                            projectName = route.projectName,
                            onBack = back,
                            onOpenTask = { taskId, projectName -> push(TaskDetailKey(taskId, projectName)) },
                        )
                    }
                }
                is TaskDetailKey -> NavEntry(route) {
                    EntryViewModelScope(routeKey(route), holder) {
                        TaskDetailRoute(
                            session = session,
                            taskId = route.taskId,
                            projectName = route.projectName,
                            onBack = back,
                        )
                    }
                }
                InboxKey -> NavEntry(route) {
                    EntryViewModelScope(routeKey(InboxKey), holder) { InboxScreen(onBack = back) }
                }
                ApprovalsKey -> NavEntry(route) {
                    EntryViewModelScope(routeKey(ApprovalsKey), holder) { ApprovalsScreen(onBack = back) }
                }
                SearchKey -> NavEntry(route) {
                    EntryViewModelScope(routeKey(SearchKey), holder) { SearchScreen(onBack = back) }
                }
                SettingsKey -> NavEntry(route) {
                    EntryViewModelScope(routeKey(SettingsKey), holder) { SettingsScreen(onBack = back) }
                }
                SystemKey -> NavEntry(route) {
                    EntryViewModelScope(routeKey(SystemKey), holder) { SystemScreen(onBack = back) }
                }
                DevtoolsKey -> NavEntry(route) {
                    EntryViewModelScope(routeKey(DevtoolsKey), holder) {
                        // Debug builds only; nothing links here in release.
                        if (BuildConfig.DEBUG) {
                            DevtoolsScreen(
                                serverHost = entry.host,
                                appVersion = appVersion,
                                onBack = back,
                            )
                        }
                    }
                }
                else -> NavEntry(route) { }
            }
        },
    )
}
