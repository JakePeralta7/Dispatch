package com.dispatch.mobile.server.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WsFramesTest {
    @Test
    fun `subscribed frame`() {
        val frame = WsFrames.parse("""{"type":"subscribed","project_id":7}""")
        assertEquals(WsFrame.Subscribed(7), frame)
    }

    @Test
    fun `activity frame keeps only ids and a verb`() {
        val frame = WsFrames.parse(
            """{"type":"activity","project_id":7,"activity_id":42,"task_id":9,"verb":"task.updated","at":"2026-12-23T00:00:00Z"}""",
        )
        assertEquals(WsFrame.Activity(7, 42, 9, "task.updated", "2026-12-23T00:00:00Z"), frame)
    }

    @Test
    fun `activity frame tolerates null task`() {
        val frame = WsFrames.parse(
            """{"type":"activity","project_id":7,"activity_id":42,"task_id":null,"verb":"project.updated","at":"x"}""",
        )
        assertEquals(WsFrame.Activity(7, 42, null, "project.updated", "x"), frame)
    }

    @Test
    fun `resync unsubscribed error and pong frames`() {
        assertEquals(
            WsFrame.ResyncRequired(7),
            WsFrames.parse("""{"type":"resync_required","project_id":7}"""),
        )
        assertEquals(
            WsFrame.Unsubscribed(7, "access_revoked"),
            WsFrames.parse("""{"type":"unsubscribed","project_id":7,"reason":"access_revoked"}"""),
        )
        assertEquals(
            WsFrame.ServerError("not_found", "Project not found."),
            WsFrames.parse("""{"type":"error","code":"not_found","message":"Project not found."}"""),
        )
        assertEquals(WsFrame.Pong, WsFrames.parse("""{"type":"pong"}"""))
        assertEquals(WsFrame.Unknown("future"), WsFrames.parse("""{"type":"future","x":1}"""))
    }

    @Test
    fun `malformed frames return null instead of throwing`() {
        assertNull(WsFrames.parse("not json"))
        assertNull(WsFrames.parse("[]"))
        assertNull(WsFrames.parse(""))
        assertTrue(WsFrames.parse("""{"no_type":true}""") is WsFrame.Unknown)
    }
}
