package com.dispatch.mobile.feature.home

data class ProjectSummary(
    val id: Long,
    val name: String,
    val keyPrefix: String,
    val role: String,
)

data class HomeState(
    val phase: Phase = Phase.Loading,
    val projects: List<ProjectSummary> = emptyList(),
    val error: String? = null,
    val serverHost: String = "",
) {
    sealed interface Phase {
        data object Loading : Phase
        data object Ready : Phase
        data object Failed : Phase
    }

    val isEmpty: Boolean get() = phase == Phase.Ready && projects.isEmpty()
}

sealed interface HomeAction {
    data object Refresh : HomeAction
    data class ProjectsLoaded(val projects: List<ProjectSummary>) : HomeAction
    data class LoadFailed(val message: String) : HomeAction
    data class ServerHostKnown(val host: String) : HomeAction
    data object SignOut : HomeAction
}

fun reduce(state: HomeState, action: HomeAction): HomeState = when (action) {
    HomeAction.Refresh -> state.copy(phase = HomeState.Phase.Loading, error = null)
    is HomeAction.ProjectsLoaded -> state.copy(
        phase = HomeState.Phase.Ready,
        projects = action.projects,
        error = null,
    )
    is HomeAction.LoadFailed -> state.copy(
        phase = HomeState.Phase.Failed,
        error = action.message,
    )
    is HomeAction.ServerHostKnown -> state.copy(serverHost = action.host)
    HomeAction.SignOut -> state
}
