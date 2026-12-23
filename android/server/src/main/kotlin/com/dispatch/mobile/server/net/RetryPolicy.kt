package com.dispatch.mobile.server.net

import kotlin.math.min
import kotlin.math.pow

/**
 * Bounded retry with equal-jitter exponential backoff.
 *
 * Only 5xx and transport failures retry (EAB-132). 401/403 stop immediately
 * (the credential is wrong or under-scoped), 409/422 are caller mistakes and
 * 429 surfaces with Retry-After so the UI can say when. The window bounds the
 * total time spent retrying one request.
 */
class RetryPolicy(
    val maxAttempts: Int = 5,
    val baseDelayMs: Long = 1_000,
    val maxDelayMs: Long = 8_000,
    val windowMs: Long = 30_000,
) {
    init {
        require(maxAttempts >= 1)
        require(baseDelayMs > 0 && maxDelayMs >= baseDelayMs && windowMs >= 0)
    }

    fun isRetryable(error: ApiError): Boolean = when (error) {
        is ApiError.Server -> error.status in 500..599
        is ApiError.Transport -> true
        else -> false
    }

    /** Equal jitter: half the exponential delay plus [jitter] (0..1) of the other half. */
    fun delayMs(attempt: Int, jitter: Double = 0.5): Long {
        require(attempt >= 1)
        require(jitter in 0.0..1.0)
        val exponential = baseDelayMs.toDouble() * 2.0.pow(attempt - 1)
        val capped = min(exponential, maxDelayMs.toDouble())
        return (capped / 2 + (capped / 2) * jitter).toLong().coerceAtLeast(1)
    }

    fun shouldRetry(attempt: Int, error: ApiError, elapsedMs: Long): Boolean =
        attempt < maxAttempts && isRetryable(error) && elapsedMs < windowMs
}
