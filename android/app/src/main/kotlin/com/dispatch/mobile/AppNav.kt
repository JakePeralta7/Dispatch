package com.dispatch.mobile

import androidx.compose.runtime.Composable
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

@Composable
fun DispatchNav(
    session: ServerSession,
    entry: ServerEntry,
    appVersion: String,
) {
    val backStack = rememberNavBackStack(HomeKey)
    val back: () -> Unit = { backStack.removeLastOrNull() }
    NavDisplay(
        backStack = backStack,
        onBack = back,
        entryProvider = { route ->
            when (route) {
                HomeKey -> NavEntry(route) {
                    HomeRoute(
                        session = session,
                        onOpenProject = { id, name -> backStack.add(ProjectTasksKey(id, name)) },
                        onOpenInbox = { backStack.add(InboxKey) },
                        onOpenApprovals = { backStack.add(ApprovalsKey) },
                        onOpenSearch = { backStack.add(SearchKey) },
                        onOpenSettings = { backStack.add(SettingsKey) },
                        onOpenSystem = { backStack.add(SystemKey) },
                        onOpenDevtools = { backStack.add(DevtoolsKey) },
                    )
                }
                is ProjectTasksKey -> NavEntry(route) {
                    TaskListRoute(
                        session = session,
                        projectId = route.projectId,
                        projectName = route.projectName,
                        onBack = back,
                        onOpenTask = { taskId, projectName ->
                            backStack.add(TaskDetailKey(taskId, projectName))
                        },
                    )
                }
                is TaskDetailKey -> NavEntry(route) {
                    TaskDetailRoute(
                        session = session,
                        taskId = route.taskId,
                        projectName = route.projectName,
                        onBack = back,
                    )
                }
                InboxKey -> NavEntry(route) { InboxScreen(onBack = back) }
                ApprovalsKey -> NavEntry(route) { ApprovalsScreen(onBack = back) }
                SearchKey -> NavEntry(route) { SearchScreen(onBack = back) }
                SettingsKey -> NavEntry(route) { SettingsScreen(onBack = back) }
                SystemKey -> NavEntry(route) { SystemScreen(onBack = back) }
                DevtoolsKey -> NavEntry(route) {
                    DevtoolsScreen(serverHost = entry.host, appVersion = appVersion, onBack = back)
                }
                else -> NavEntry(route) { }
            }
        },
    )
}
