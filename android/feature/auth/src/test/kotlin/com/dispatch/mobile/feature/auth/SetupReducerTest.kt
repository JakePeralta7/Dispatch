package com.dispatch.mobile.feature.auth

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SetupReducerTest {
    private val identity = Identity("Admin", "admin", isInstanceAdmin = true)

    @Test
    fun `editing the url resets a previous successful test`() {
        val tested = reduce(
            SetupState(serverUrl = "http://10.0.2.2:8888", token = "dsp_abcdefghijkl"),
            SetupAction.TestSucceeded("0.1.0", identity),
        )
        assertTrue(tested.canSave)
        val edited = reduce(tested, SetupAction.ServerUrlChanged("http://10.0.2.2:9999"))
        assertEquals(SetupState.Phase.Idle, edited.phase)
        assertNull(edited.identity)
        assertNull(edited.serverVersion)
        assertFalse(edited.canSave)
    }

    @Test
    fun `editing the token resets the test but keeps the url`() {
        val tested = reduce(
            SetupState(serverUrl = "http://10.0.2.2:8888", token = "dsp_abcdefghijkl"),
            SetupAction.TestSucceeded("0.1.0", identity),
        )
        val edited = reduce(tested, SetupAction.TokenChanged("dsp_zzzzzzzzzzzz"))
        assertEquals(SetupState.Phase.Idle, edited.phase)
        assertEquals("http://10.0.2.2:8888", edited.serverUrl)
    }

    @Test
    fun `test requires both fields and ignores duplicates while testing`() {
        assertFalse(reduce(SetupState(), SetupAction.TestConnection).phase is SetupState.Phase.Testing)
        val testing = reduce(
            SetupState(serverUrl = "http://10.0.2.2:8888", token = "dsp_abcdefghijkl"),
            SetupAction.TestConnection,
        )
        assertEquals(SetupState.Phase.Testing, testing.phase)
        assertEquals(testing, reduce(testing, SetupAction.TestConnection))
    }

    @Test
    fun `failure clears identity and returns to idle`() {
        val failed = reduce(
            SetupState(phase = SetupState.Phase.Testing, identity = identity),
            SetupAction.TestFailed("The token was rejected."),
        )
        assertEquals(SetupState.Phase.Idle, failed.phase)
        assertNull(failed.identity)
        assertEquals("The token was rejected.", failed.error)
    }

    @Test
    fun `save is only accepted after a successful test`() {
        val untested = SetupState(serverUrl = "http://10.0.2.2:8888", token = "dsp_abcdefghijkl")
        assertEquals(untested, reduce(untested, SetupAction.Save))
        val tested = reduce(untested, SetupAction.TestSucceeded("0.1.0", identity))
        assertEquals(SetupState.Phase.Saving, reduce(tested, SetupAction.Save).phase)
        assertTrue(reduce(tested, SetupAction.Saved).saved)
    }

    @Test
    fun `token visibility toggles`() {
        assertTrue(reduce(SetupState(), SetupAction.ToggleTokenVisibility).tokenVisible)
        assertFalse(
            reduce(
                SetupState(tokenVisible = true),
                SetupAction.ToggleTokenVisibility,
            ).tokenVisible,
        )
    }
}
