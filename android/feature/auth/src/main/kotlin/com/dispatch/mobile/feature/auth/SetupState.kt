package com.dispatch.mobile.feature.auth

/** Identity shown after a successful /auth/me probe. */
data class Identity(
    val displayName: String,
    val username: String,
    val isInstanceAdmin: Boolean,
)

/**
 * Setup screen state. A pure reducer owns every transition so the flow can be
 * exhaustively unit-tested; the ViewModel only performs IO and feeds results.
 */
data class SetupState(
    val serverUrl: String = "",
    val token: String = "",
    val tokenVisible: Boolean = false,
    val phase: Phase = Phase.Idle,
    val serverVersion: String? = null,
    val identity: Identity? = null,
    val error: String? = null,
    val urlError: String? = null,
    val tokenError: String? = null,
    val saved: Boolean = false,
) {
    sealed interface Phase {
        data object Idle : Phase
        data object Testing : Phase
        data object Tested : Phase
        data object Saving : Phase
    }

    val canTest: Boolean
        get() = serverUrl.isNotBlank() && token.isNotBlank() &&
            phase != Phase.Testing && phase != Phase.Saving

    val canSave: Boolean get() = phase == Phase.Tested
}

sealed interface SetupAction {
    data class ServerUrlChanged(val value: String) : SetupAction
    data class TokenChanged(val value: String) : SetupAction
    data object ToggleTokenVisibility : SetupAction
    data object TestConnection : SetupAction
    data object Save : SetupAction
    data class TestSucceeded(val serverVersion: String, val identity: Identity) : SetupAction
    data class TestFailed(val message: String) : SetupAction
    data object Saved : SetupAction
}

fun reduce(state: SetupState, action: SetupAction): SetupState = when (action) {
    is SetupAction.ServerUrlChanged -> state.copy(
        serverUrl = action.value,
        phase = SetupState.Phase.Idle,
        error = null,
        urlError = null,
        identity = null,
        serverVersion = null,
    )
    is SetupAction.TokenChanged -> state.copy(
        token = action.value,
        phase = SetupState.Phase.Idle,
        error = null,
        tokenError = null,
        identity = null,
    )
    SetupAction.ToggleTokenVisibility -> state.copy(tokenVisible = !state.tokenVisible)
    SetupAction.TestConnection ->
        if (!state.canTest) state else state.copy(phase = SetupState.Phase.Testing, error = null)
    SetupAction.Save ->
        if (!state.canSave) state else state.copy(phase = SetupState.Phase.Saving)
    is SetupAction.TestSucceeded -> state.copy(
        phase = SetupState.Phase.Tested,
        serverVersion = action.serverVersion,
        identity = action.identity,
        error = null,
        urlError = null,
        tokenError = null,
    )
    is SetupAction.TestFailed -> state.copy(
        phase = SetupState.Phase.Idle,
        error = action.message,
        identity = null,
    )
    SetupAction.Saved -> state.copy(saved = true)
}
