package com.dispatch.mobile

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.lifecycle.viewmodel.compose.viewModel
import com.dispatch.mobile.core.design.DispatchTheme
import com.dispatch.mobile.core.ui.LoadingState
import com.dispatch.mobile.feature.auth.ServerSessionSetupGateway
import com.dispatch.mobile.feature.auth.SetupRoute
import com.dispatch.mobile.navigation.EntryViewModelScope
import com.dispatch.mobile.navigation.EntryViewModelStoreHolder
import com.dispatch.mobile.server.storage.ServerEntry

sealed interface ActiveServerState {
    data object Loading : ActiveServerState
    data object None : ActiveServerState
    data class Configured(val entry: ServerEntry) : ActiveServerState
}

/**
 * Root gate: wait for the saved-server metadata, then show either setup or the
 * navigation host. Signing out flips the flow back to setup automatically and
 * disposes the navigation entry ViewModel stores (closing sockets and wiping
 * in-memory tokens).
 */
@Composable
fun DispatchRoot(container: AppContainer) {
    DispatchTheme {
        val session = container.session
        val active by produceState<ActiveServerState>(ActiveServerState.Loading, session) {
            session.activeServer.collect { entry ->
                value = entry?.let { ActiveServerState.Configured(it) } ?: ActiveServerState.None
            }
        }
        when (val current = active) {
            ActiveServerState.Loading -> LoadingState("Starting Dispatch")
            ActiveServerState.None -> {
                val holder: EntryViewModelStoreHolder = viewModel()
                EntryViewModelScope("setup", holder) {
                    SetupRoute(
                        gateway = ServerSessionSetupGateway(session),
                        onSaved = {},
                    )
                }
            }
            is ActiveServerState.Configured -> DispatchNav(
                session = session,
                entry = current.entry,
                appVersion = BuildConfig.VERSION_NAME,
            )
        }
    }
}
