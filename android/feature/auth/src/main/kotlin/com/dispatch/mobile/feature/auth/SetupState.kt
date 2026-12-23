package com.dispatch.mobile.feature.auth

import com.dispatch.mobile.core.security.TokenValidationError

/** Identity shown after a successful /auth/me probe. */
data class Identity(
    val displayName: String,
    val username: String,
    val isInstanceAdmin: Boolean,
)

/** The exact URL/token pair a successful probe tested; save uses only these. */
data class TestedCredentials(
    val serverUrl: String,
    val token: String,
)

/**
 * A setup failure that is safe to show. [ServerTooOld] and [SaveFailed] map to
 * string resources in the UI; [Message] is already-safe English from
 * `ApiError.userMessage()` (a documented M0 localisation exception).
 */
sealed interface SetupFailure {
    data class ServerTooOld(val serverVersion: String) : SetupFailure
    data class Message(val text: String) : SetupFailure
    data object SaveFailed : SetupFailure
}

/**
 * Setup screen state. A pure reducer owns every transition so the flow can be
 * exhaustively unit-tested; the ViewModel only performs IO and feeds results.
 *
 * [generation] invalidates late probe results: editing a field or starting a
 * new probe increments it, and a result carrying an older generation is
 * ignored. Edits also clear [tested], so Save can never persist credentials
 * that were not the ones just tested.
 */
data class SetupState(
    val serverUrl: String = "",
    val token: String = "",
    val tokenVisible: Boolean = false,
    val phase: Phase = Phase.Idle,
    val generation: Long = 0,
    val tested: TestedCredentials? = null,
    val serverVersion: String? = null,
    val identity: Identity? = null,
    val error: SetupFailure? = null,
    val urlError: String? = null,
    val tokenError: TokenValidationError? = null,
    val saved: Boolean = false,
) {
    sealed interface Phase {
        data object Idle : Phase
        data object Testing : Phase
        data object Tested : Phase
        data object Saving : Phase
    }

    /** Inputs are locked while a probe or save is in flight (no edit-during-test race). */
    val inputsEnabled: Boolean
        get() = phase == Phase.Idle || phase == Phase.Tested

    val canTest: Boolean
        get() = serverUrl.isNotBlank() && token.isNotBlank() && inputsEnabled

    val canSave: Boolean get() = phase == Phase.Tested && tested != null

    /**
     * The tested-identity card and Save action stay on screen while the save is
     * in flight, so a slow Keystore/DataStore write shows progress instead of
     * looking like a freeze.
     */
    val showsSaveAction: Boolean get() = phase == Phase.Tested || phase == Phase.Saving
}

sealed interface SetupAction {
    data class ServerUrlChanged(val value: String) : SetupAction
    data class TokenChanged(val value: String) : SetupAction
    data object ToggleTokenVisibility : SetupAction
    data object TestConnection : SetupAction
    data object Save : SetupAction
    data class TestSucceeded(
        val generation: Long,
        val serverVersion: String,
        val identity: Identity,
    ) : SetupAction

    data class TestFailed(val generation: Long, val failure: SetupFailure) : SetupAction
    data object Saved : SetupAction
    data class SaveFailed(val failure: SetupFailure) : SetupAction
}

fun reduce(state: SetupState, action: SetupAction): SetupState = when (action) {
    is SetupAction.ServerUrlChanged -> state.invalidate(
        state.copy(serverUrl = action.value, urlError = null),
    )
    is SetupAction.TokenChanged -> state.invalidate(
        state.copy(token = action.value, tokenError = null),
    )
    SetupAction.ToggleTokenVisibility -> state.copy(tokenVisible = !state.tokenVisible)
    SetupAction.TestConnection ->
        if (!state.canTest) {
            state
        } else {
            state.copy(
                phase = SetupState.Phase.Testing,
                generation = state.generation + 1,
                tested = null,
                identity = null,
                error = null,
            )
        }
    SetupAction.Save ->
        if (!state.canSave) state else state.copy(phase = SetupState.Phase.Saving)
    is SetupAction.TestSucceeded -> {
        if (state.phase != SetupState.Phase.Testing || action.generation != state.generation) {
            state
        } else {
            state.copy(
                phase = SetupState.Phase.Tested,
                tested = TestedCredentials(state.serverUrl.trim(), state.token.trim()),
                serverVersion = action.serverVersion,
                identity = action.identity,
                error = null,
                urlError = null,
                tokenError = null,
            )
        }
    }
    is SetupAction.TestFailed -> {
        if (state.phase != SetupState.Phase.Testing || action.generation != state.generation) {
            state
        } else {
            state.copy(
                phase = SetupState.Phase.Idle,
                tested = null,
                identity = null,
                error = action.failure,
            )
        }
    }
    SetupAction.Saved -> state.copy(saved = true, tested = null)
    is SetupAction.SaveFailed -> state.copy(
        phase = SetupState.Phase.Idle,
        tested = null,
        error = action.failure,
    )
}

/** Any edit invalidates the in-flight probe and the previously tested credentials. */
private fun SetupState.invalidate(edited: SetupState): SetupState = edited.copy(
    phase = SetupState.Phase.Idle,
    generation = generation + 1,
    tested = null,
    identity = null,
    serverVersion = null,
    error = null,
)
