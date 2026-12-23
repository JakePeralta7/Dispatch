package com.dispatch.mobile.server.debug

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/**
 * A bounded, in-memory ring of safe connection events for the debug Devtools
 * screen. Callers pass fixed, user-safe labels only (status and activity ids),
 * never task text, tokens or URLs. Nothing is persisted and release builds
 * simply have no UI that reads it.
 */
class DebugEventLog(private val capacity: Int = DEFAULT_CAPACITY) {
    private val _events = MutableStateFlow<List<String>>(emptyList())
    val events: StateFlow<List<String>> = _events.asStateFlow()

    fun record(event: String) {
        val safe = event.trim().take(MAX_EVENT_LENGTH)
        if (safe.isEmpty()) return
        _events.update { current -> (listOf(safe) + current).take(capacity) }
    }

    fun clear() {
        _events.value = emptyList()
    }

    companion object {
        const val DEFAULT_CAPACITY = 12
        private const val MAX_EVENT_LENGTH = 120

        /** Process-wide log read by Devtools in debug builds. */
        val shared = DebugEventLog()
    }
}
