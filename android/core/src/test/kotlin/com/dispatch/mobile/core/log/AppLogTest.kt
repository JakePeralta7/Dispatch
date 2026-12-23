package com.dispatch.mobile.core.log

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AppLogTest {
    @Test
    fun `numbers booleans and short statuses pass through`() {
        assertEquals("42", redactLogValue(42))
        assertEquals("true", redactLogValue(true))
        assertEquals("task.updated", redactLogValue("task.updated"))
        assertEquals("null", redactLogValue(null))
    }

    @Test
    fun `tokens are redacted`() {
        assertEquals("<redacted>", redactLogValue("dsp_abc123DEF"))
        assertEquals("<redacted>", redactLogValue("Bearer dsp_abc123DEF"))
    }

    @Test
    fun `server urls are redacted`() {
        assertEquals("<redacted>", redactLogValue("http://10.0.2.2:8888"))
        assertEquals("<redacted>", redactLogValue("wss://dispatch.example.com/api/v1/ws"))
    }

    @Test
    fun `task text and long values are redacted`() {
        assertEquals("<redacted>", redactLogValue("Fix the login bug"))
        assertEquals("<redacted>", redactLogValue("x".repeat(65)))
    }

    @Test
    fun `event formatting keeps keys and safe values`() {
        val line = formatEvent("ws.frame", listOf("type" to "activity", "project_id" to 7, "token" to "dsp_secret"))
        assertEquals("ws.frame type=activity project_id=7 token=<redacted>", line)
    }

    @Test
    fun `sensitive detection never keeps the original value`() {
        val values = listOf("dsp_x", "https://host", "two words", "y".repeat(100))
        assertTrue(values.all { redactLogValue(it) == "<redacted>" })
        assertFalse(redactLogValue("ok") == "<redacted>")
    }
}
