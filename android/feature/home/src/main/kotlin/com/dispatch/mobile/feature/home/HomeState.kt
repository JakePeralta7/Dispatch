package com.dispatch.mobile.feature.home

data class ProjectSummary(
    val id: Long,
    val name: String,
    val keyPrefix: String,
    val role: String,
)

/** What the connection strip reports: data state, not socket state. */
enum class HomeConnection { Connected, Connecting, Offline, Stale }

data class HomeState(
    val phase: Phase = Phase.Loading,
    val projects: List<ProjectSummary> = emptyList(),
    val error: String? = null,
    val serverHost: String = "",
    /** A refresh is in flight; existing rows stay visible. */
    val refreshing: Boolean = false,
) {
    sealed interface Phase {
        data object Loading : Phase
        data object Ready : Phase
        data object Failed : Phase
    }

    val isEmpty: Boolean get() = phase == Phase.Ready && projects.isEmpty()

    val connection: HomeConnection
        get() = when {
            phase == Phase.Loading -> HomeConnection.Connecting
            phase == Phase.Failed -> HomeConnection.Offline
            error != null -> HomeConnection.Stale
            else -> HomeConnection.Connected
        }
}

sealed interface HomeAction {
    data object Refresh : HomeAction
    data class ProjectsLoaded(val projects: List<ProjectSummary>) : HomeAction
    data class LoadFailed(val message: String) : HomeAction
    data class ServerHostKnown(val host: String) : HomeAction
}

fun reduce(state: HomeState, action: HomeAction): HomeState = when (action) {
    // Pull-to-refresh keeps the loaded rows; only an empty list falls back to
    // the initial loading state.
    HomeAction.Refresh -> state.copy(
        refreshing = state.projects.isNotEmpty(),
        error = null,
        phase = if (state.projects.isEmpty()) HomeState.Phase.Loading else state.phase,
    )
    is HomeAction.ProjectsLoaded -> state.copy(
        phase = HomeState.Phase.Ready,
        projects = action.projects,
        error = null,
        refreshing = false,
    )
    is HomeAction.LoadFailed -> state.copy(
        phase = if (state.projects.isEmpty()) HomeState.Phase.Failed else HomeState.Phase.Ready,
        error = action.message,
        refreshing = false,
    )
    is HomeAction.ServerHostKnown -> state.copy(serverHost = action.host)
}
