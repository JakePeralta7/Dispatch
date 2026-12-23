package com.dispatch.mobile.feature.auth

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.dispatch.mobile.core.security.TokenFormat
import com.dispatch.mobile.server.ProbeResult
import com.dispatch.mobile.server.ServerSession
import com.dispatch.mobile.server.ServerVersion
import com.dispatch.mobile.server.net.ServerUrlResult
import com.dispatch.mobile.server.net.ServerUrls
import com.dispatch.mobile.server.net.userMessage
import com.dispatch.mobile.server.probe
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

class SetupViewModel(private val session: ServerSession) : ViewModel() {
    private val _state = MutableStateFlow(SetupState())
    val state: StateFlow<SetupState> = _state.asStateFlow()

    fun onAction(action: SetupAction) {
        when (action) {
            SetupAction.TestConnection -> testConnection()
            SetupAction.Save -> save()
            else -> _state.update { reduce(it, action) }
        }
    }

    private fun testConnection() {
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
        viewModelScope.launch {
            when (val result = session.api(url, token).probe()) {
                is ProbeResult.Success -> _state.update {
                    reduce(
                        it,
                        SetupAction.TestSucceeded(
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
                            "Server ${result.serverVersion} is older than the minimum this app supports " +
                                "(${ServerVersion.MIN_SERVER_VERSION}).",
                        ),
                    )
                }
                is ProbeResult.Failure -> _state.update {
                    reduce(it, SetupAction.TestFailed(result.error.userMessage()))
                }
            }
        }
    }

    private fun save() {
        val snapshot = _state.value
        if (!snapshot.canSave) return
        val url = when (val parsed = ServerUrls.parse(snapshot.serverUrl)) {
            is ServerUrlResult.Valid -> parsed.url
            is ServerUrlResult.Invalid -> return
        }
        _state.update { reduce(it, SetupAction.Save) }
        viewModelScope.launch {
            session.save(url, label = url.host, token = snapshot.token.trim())
            _state.update { reduce(it, SetupAction.Saved) }
        }
    }
}
