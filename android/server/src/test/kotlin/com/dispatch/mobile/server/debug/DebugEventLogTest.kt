package com.dispatch.mobile.server.debug

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class DebugEventLogTest {
    @Test
    fun `keeps newest events first and bounded`() {
        val log = DebugEventLog(capacity = 3)
        repeat(5) { index -> log.record("event $index") }
        assertEquals(listOf("event 4", "event 3", "event 2"), log.events.value)
    }

    @Test
    fun `blank events are ignored and long events are truncated`() {
        val log = DebugEventLog(capacity = 2)
        log.record("   ")
        assertTrue(log.events.value.isEmpty())
        log.record("x".repeat(500))
        assertEquals(120, log.events.value.single().length)
    }

    @Test
    fun `clear empties the log`() {
        val log = DebugEventLog()
        log.record("Realtime connected")
        log.clear()
        assertTrue(log.events.value.isEmpty())
    }
}
