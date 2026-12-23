package com.dispatch.mobile.server.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ProblemMapperTest {
    private fun map(status: Int, body: String?, retryAfter: String? = null): ApiError =
        ProblemMapper.map(status, body, retryAfter)

    @Test
    fun `401 maps to unauthorized with the server code`() {
        val error = map(401, """{"title":"Unauthorized","status":401,"detail":"bad token","code":"unauthorized"}""")
        assertTrue(error is ApiError.Unauthorized)
        assertEquals("unauthorized", (error as ApiError.Unauthorized).code)
        assertFalse(error.userMessage().contains("dsp_"))
    }

    @Test
    fun `403 scope error maps to forbidden`() {
        val error = map(403, """{"title":"Forbidden","status":403,"detail":"no","code":"insufficient_scope"}""")
        assertTrue(error is ApiError.Forbidden)
        assertEquals("insufficient_scope", (error as ApiError.Forbidden).code)
    }

    @Test
    fun `404 is uniformly not found`() {
        assertTrue(map(404, null) is ApiError.NotFound)
        assertEquals("http_404", (map(404, null) as ApiError.NotFound).code)
    }

    @Test
    fun `409 maps to conflict`() {
        val error = map(409, """{"title":"Conflict","status":409,"detail":"stale","code":"version_conflict"}""")
        assertTrue(error is ApiError.Conflict)
        assertEquals("version_conflict", (error as ApiError.Conflict).code)
    }

    @Test
    fun `422 maps field errors`() {
        val body = """{"title":"Invalid","status":422,"detail":"bad","code":"validation_error",
            "errors":[{"field":"title","code":"too_long","detail":"max 500"}]}"""
        val error = map(422, body) as ApiError.Validation
        assertEquals(1, error.fields.size)
        assertEquals("title", error.fields.first().field)
        assertTrue(error.userMessage().contains("title"))
    }

    @Test
    fun `429 keeps Retry-After seconds`() {
        val error = map(429, """{"title":"Slow down","status":429,"detail":"rate","code":"rate_limited"}""", "17")
        assertEquals(17L, (error as ApiError.RateLimited).retryAfterSeconds)
        assertTrue(error.userMessage().contains("17"))
    }

    @Test
    fun `429 without Retry-After is still rate limited`() {
        assertEquals(null, (map(429, null) as ApiError.RateLimited).retryAfterSeconds)
    }

    @Test
    fun `5xx maps to a retryable server error`() {
        val error = map(503, """{"title":"Down","status":503,"detail":"later","code":"unavailable"}""")
        assertTrue(error is ApiError.Server)
        assertEquals(503, (error as ApiError.Server).status)
        assertTrue(RetryPolicy().isRetryable(error))
    }

    @Test
    fun `malformed and empty bodies still produce a typed error`() {
        assertTrue(map(500, "<html>boom</html>") is ApiError.Server)
        assertTrue(map(401, "") is ApiError.Unauthorized)
        assertTrue(map(418, null) is ApiError.Server)
    }
}
