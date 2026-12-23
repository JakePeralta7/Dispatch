package com.dispatch.mobile.server.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RetryPolicyTest {
    private val policy = RetryPolicy(maxAttempts = 5, baseDelayMs = 1_000, maxDelayMs = 8_000, windowMs = 30_000)

    @Test
    fun `only 5xx and transport errors retry`() {
        assertTrue(policy.isRetryable(ApiError.Server(500, "x")))
        assertTrue(policy.isRetryable(ApiError.Server(503, "x")))
        assertTrue(policy.isRetryable(ApiError.Transport(RuntimeException("boom"))))
        assertFalse(policy.isRetryable(ApiError.Server(400, "x")))
        assertFalse(policy.isRetryable(ApiError.Unauthorized("unauthorized")))
        assertFalse(policy.isRetryable(ApiError.Conflict("version_conflict")))
        assertFalse(policy.isRetryable(ApiError.RateLimited(5)))
    }

    @Test
    fun `backoff grows exponentially and caps`() {
        assertEquals(500, policy.delayMs(1, jitter = 0.0))
        assertEquals(1_000, policy.delayMs(2, jitter = 0.0))
        assertEquals(2_000, policy.delayMs(3, jitter = 0.0))
        assertEquals(4_000, policy.delayMs(4, jitter = 0.0))
        assertEquals(4_000, policy.delayMs(5, jitter = 0.0))
        assertEquals(8_000, policy.delayMs(20, jitter = 1.0))
    }

    @Test
    fun `jitter stays inside the cap`() {
        for (attempt in 1..10) {
            val delay = policy.delayMs(attempt, jitter = 1.0)
            assertTrue(delay <= policy.maxDelayMs)
            assertTrue(delay >= policy.delayMs(attempt, jitter = 0.0))
        }
    }

    @Test
    fun `attempts and window bound retries`() {
        val serverError = ApiError.Server(500, "x")
        assertTrue(policy.shouldRetry(1, serverError, elapsedMs = 0))
        assertTrue(policy.shouldRetry(4, serverError, elapsedMs = 0))
        assertFalse(policy.shouldRetry(5, serverError, elapsedMs = 0))
        assertFalse(policy.shouldRetry(1, serverError, elapsedMs = 30_000))
        assertFalse(policy.shouldRetry(1, ApiError.Unauthorized("x"), elapsedMs = 0))
    }
}
