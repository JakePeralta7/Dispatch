package com.dispatch.mobile.core.security

import com.dispatch.mobile.core.R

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

    /**
     * The failed shape check, or null when the token is well formed. The enum
     * carries no token text, so it can never be echoed or logged; the UI maps
     * it to a string resource.
     */
    fun validationError(token: String): TokenValidationError? = when {
        token.isBlank() -> TokenValidationError.Blank
        !token.trim().startsWith(PREFIX) -> TokenValidationError.MissingPrefix
        !isValid(token) -> TokenValidationError.Malformed
        else -> null
    }
}

/** Which part of the `dsp_` shape failed. */
enum class TokenValidationError { Blank, MissingPrefix, Malformed }

/** The user-facing explanation for a [TokenValidationError] (English-only in M0). */
fun TokenValidationError.messageRes(): Int = when (this) {
    TokenValidationError.Blank -> R.string.token_error_blank
    TokenValidationError.MissingPrefix -> R.string.token_error_prefix
    TokenValidationError.Malformed -> R.string.token_error_malformed
}
