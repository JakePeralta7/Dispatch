package com.dispatch.mobile.feature.auth

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.dispatch.mobile.core.security.TokenFormat
import com.dispatch.mobile.server.ProbeResult
import com.dispatch.mobile.server.ServerSession
import com.dispatch.mobile.server.ServerVersion
import com.dispatch.mobile.server.net.DispatchApi
import com.dispatch.mobile.server.net.ApiError
import com.dispatch.mobile.server.net.ServerUrl
import com.dispatch.mobile.server.net.ServerUrlResult
import com.dispatch.mobile.server.net.ServerUrls
import com.dispatch.mobile.server.net.userMessage
import com.dispatch.mobile.server.probe
import com.dispatch.mobile.server.storage.ServerEntry
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** The narrow port the setup flow needs, so the ViewModel is testable without DataStore/Keystore. */
interface SetupGateway {
    fun api(url: ServerUrl, token: String): DispatchApi
    suspend fun save(url: ServerUrl, label: String, token: String): ServerEntry
}

/** Production gateway over the app's single [ServerSession]. */
class ServerSessionSetupGateway(private val session: ServerSession) : SetupGateway {
    override fun api(url: ServerUrl, token: String): DispatchApi = session.api(url, token)
    override suspend fun save(url: ServerUrl, label: String, token: String): ServerEntry =
        session.save(url, label, token)
}

class SetupViewModel(private val gateway: SetupGateway) : ViewModel() {
    private val _state = MutableStateFlow(SetupState())
    val state: StateFlow<SetupState> = _state.asStateFlow()

    private var probeJob: Job? = null

    fun onAction(action: SetupAction) {
        when (action) {
            SetupAction.TestConnection -> testConnection()
            SetupAction.Save -> save()
            is SetupAction.ServerUrlChanged, is SetupAction.TokenChanged -> {
                // Cancel the in-flight probe; the reducer also bumps the generation.
                probeJob?.cancel()
                _state.update { reduce(it, action) }
            }
            else -> _state.update { reduce(it, action) }
        }
    }

    private fun testConnection() {
        // Ignore a second tap while a probe is in flight: cancelling here
        // would leave the state stuck in Testing.
        if (!_state.value.canTest) return
        probeJob?.cancel()
        _state.update { reduce(it, SetupAction.TestConnection) }
        val snapshot = _state.value
        if (snapshot.phase != SetupState.Phase.Testing) return
        val url = when (val parsed = ServerUrls.parse(snapshot.serverUrl)) {
            is ServerUrlResult.Valid -> parsed.url
            is ServerUrlResult.Invalid -> {
                _state.update { it.copy(phase = SetupState.Phase.Idle, urlError = parsed.reason) }
                return
            }
        }
        val token = snapshot.token.trim()
        TokenFormat.validationMessage(token)?.let { message ->
            _state.update { it.copy(phase = SetupState.Phase.Idle, tokenError = message) }
            return
        }
        val generation = snapshot.generation
        probeJob = viewModelScope.launch {
            when (val result = gateway.api(url, token).probe()) {
                is ProbeResult.Success -> _state.update {
                    reduce(
                        it,
                        SetupAction.TestSucceeded(
                            generation = generation,
                            serverVersion = result.serverVersion,
                            identity = Identity(
                                displayName = result.user.displayName,
                                username = result.user.username,
                                isInstanceAdmin = result.user.isInstanceAdmin,
                            ),
                        ),
                    )
                }
                is ProbeResult.UnsupportedServer -> _state.update {
                    reduce(
                        it,
                        SetupAction.TestFailed(
                            generation,
                            "Server ${result.serverVersion} is older than the minimum this app supports " +
                                "(${ServerVersion.MIN_SERVER_VERSION}).",
                        ),
                    )
                }
                is ProbeResult.Failure -> _state.update {
                    reduce(it, SetupAction.TestFailed(generation, result.error.userMessage()))
                }
            }
        }
    }

    private fun save() {
        val snapshot = _state.value
        val tested = snapshot.tested ?: return
        if (!snapshot.canSave) return
        _state.update { reduce(it, SetupAction.Save) }
        viewModelScope.launch {
            try {
                val url = (ServerUrls.parse(tested.serverUrl) as? ServerUrlResult.Valid)?.url
                    ?: error("stored credentials are no longer a valid URL")
                gateway.save(url, url.host, tested.token)
                _state.update { reduce(it, SetupAction.Saved) }
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                val message = (error as? ApiError)?.userMessage()
                    ?: "Could not save the server. Try again."
                _state.update { reduce(it, SetupAction.SaveFailed(message)) }
            }
        }
    }
}
