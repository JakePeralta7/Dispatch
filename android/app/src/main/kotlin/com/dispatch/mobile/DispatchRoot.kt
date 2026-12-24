package com.dispatch.mobile

import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.viewmodel.compose.viewModel
import com.dispatch.mobile.feature.auth.ServerSessionSetupGateway
import com.dispatch.mobile.feature.auth.SetupRoute
import com.dispatch.mobile.navigation.EntryViewModelScope
import com.dispatch.mobile.navigation.EntryViewModelStoreHolder
import com.dispatch.mobile.server.storage.ServerEntry
import io.github.jakeperalta7.uicomponents.kit.EcosystemScaffold
import io.github.jakeperalta7.uicomponents.kit.EcosystemLoadingState

sealed interface ActiveServerState {
    data object Loading : ActiveServerState
    data object None : ActiveServerState
    data class Configured(val entry: ServerEntry) : ActiveServerState
}

/**
 * Root gate: wait for the saved-server metadata, then show either setup or the
 * navigation host. Sign-out runs here (outside the navigation composition):
 * it disconnects the server and clears every entry store only after the token
 * is gone, so no ViewModel or socket survives it.
 */
@Composable
fun DispatchRoot(container: AppContainer) {
    val session = container.session
    val holder: EntryViewModelStoreHolder = viewModel()
    var signingOut by remember { mutableStateOf(false) }
    LaunchedEffect(signingOut) {
        if (signingOut) {
            session.disconnect()
            holder.clearAll()
            signingOut = false
        }
    }
    val active by produceState<ActiveServerState>(ActiveServerState.Loading, session) {
        session.activeServer.collect { entry ->
            value = entry?.let { ActiveServerState.Configured(it) } ?: ActiveServerState.None
        }
    }
    when (val current = active) {
        ActiveServerState.Loading -> EcosystemScaffold { padding ->
            EcosystemLoadingState(
                modifier = Modifier.padding(padding),
                label = stringResource(R.string.app_starting),
            )
        }
        ActiveServerState.None -> EntryViewModelScope("setup", holder) {
            SetupRoute(
                gateway = ServerSessionSetupGateway(session),
                onSaved = {},
            )
        }
        is ActiveServerState.Configured -> DispatchNav(
            session = session,
            entry = current.entry,
            appVersion = BuildConfig.VERSION_NAME,
            onSignOut = { signingOut = true },
        )
    }
}
