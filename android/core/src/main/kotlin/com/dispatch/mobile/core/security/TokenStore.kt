package com.dispatch.mobile.core.security

/**
 * Sealed storage for `dsp_` API tokens.
 *
 * Every operation is suspend and must do its work off the main thread (the
 * Android implementation dispatches Keystore crypto and file I/O to
 * `Dispatchers.IO`). Implementations must never expose a token through
 * `toString`, logging or a backup. The Android implementation is
 * [SealedTokenStore]; JVM tests use the in-memory fake from `testFixtures`.
 */
interface TokenStore {
    suspend fun put(serverId: String, token: String)
    suspend fun get(serverId: String): String?
    suspend fun delete(serverId: String)
    suspend fun has(serverId: String): Boolean
}

/** Shape checks for a Dispatch API token; the value itself is never logged. */
object TokenFormat {
    const val PREFIX = "dsp_"
    private const val MIN_LENGTH = 12
    private const val MAX_LENGTH = 256
    private val BODY = Regex("[A-Za-z0-9_-]+")

    fun isValid(token: String): Boolean {
        val trimmed = token.trim()
        if (!trimmed.startsWith(PREFIX)) return false
        if (trimmed.length !in MIN_LENGTH..MAX_LENGTH) return false
        return BODY.matches(trimmed.removePrefix(PREFIX))
    }

    /** A safe, token-free explanation for the setup screen. */
    fun validationMessage(token: String): String? = when {
        token.isBlank() -> "Paste an API token created in Dispatch web settings."
        !token.trim().startsWith(PREFIX) -> "Dispatch API tokens start with dsp_."
        !isValid(token) -> "That does not look like a Dispatch API token."
        else -> null
    }
}
