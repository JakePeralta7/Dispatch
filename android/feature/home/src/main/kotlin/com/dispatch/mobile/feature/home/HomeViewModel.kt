package com.dispatch.mobile.feature.home

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.dispatch.mobile.server.ServerSession
import com.dispatch.mobile.server.net.userMessage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

class HomeViewModel(private val session: ServerSession) : ViewModel() {
    private val _state = MutableStateFlow(HomeState())
    val state: StateFlow<HomeState> = _state.asStateFlow()

    init {
        load()
    }

    fun onAction(action: HomeAction) {
        when (action) {
            HomeAction.Refresh -> load()
            HomeAction.SignOut -> signOut()
            else -> _state.update { reduce(it, action) }
        }
    }

    private fun load() {
        _state.update { reduce(it, HomeAction.Refresh) }
        viewModelScope.launch {
            val entry = session.activeEntry()
            entry?.let { _state.update { state -> reduce(state, HomeAction.ServerHostKnown(it.host)) } }
            val api = session.activeApi()
            if (api == null) {
                _state.update { reduce(it, HomeAction.LoadFailed("No saved token. Connect again.")) }
                return@launch
            }
            try {
                val projects = api.projects().map { project ->
                    ProjectSummary(project.id, project.name, project.keyPrefix, project.role)
                }
                _state.update { reduce(it, HomeAction.ProjectsLoaded(projects)) }
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                val message = (error as? com.dispatch.mobile.server.net.ApiError)?.userMessage()
                    ?: "Could not load projects."
                _state.update { reduce(it, HomeAction.LoadFailed(message)) }
            }
        }
    }

    private fun signOut() {
        viewModelScope.launch { session.disconnect() }
    }
}
