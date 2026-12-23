package com.dispatch.mobile.feature.auth

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SetupReducerTest {
    private val identity = Identity("Admin", "admin", isInstanceAdmin = true)
    private val fields = SetupState(serverUrl = "http://10.0.2.2:8888", token = "dsp_abcdefghijkl")

    private fun testing(state: SetupState = fields): SetupState =
        reduce(state, SetupAction.TestConnection)

    private fun tested(state: SetupState = testing()): SetupState =
        reduce(state, SetupAction.TestSucceeded(state.generation, "0.1.0", identity))

    @Test
    fun `editing the url resets a previous successful test`() {
        val success = tested()
        assertTrue(success.canSave)
        val edited = reduce(success, SetupAction.ServerUrlChanged("http://10.0.2.2:9999"))
        assertEquals(SetupState.Phase.Idle, edited.phase)
        assertNull(edited.identity)
        assertNull(edited.serverVersion)
        assertNull(edited.tested)
        assertFalse(edited.canSave)
    }

    @Test
    fun `editing the token resets the test but keeps the url`() {
        val edited = reduce(tested(), SetupAction.TokenChanged("dsp_zzzzzzzzzzzz"))
        assertEquals(SetupState.Phase.Idle, edited.phase)
        assertEquals("http://10.0.2.2:8888", edited.serverUrl)
        assertNull(edited.tested)
    }

    @Test
    fun `test requires both fields and locks inputs while testing`() {
        assertEquals(SetupState.Phase.Idle, reduce(SetupState(), SetupAction.TestConnection).phase)
        val inFlight = testing()
        assertEquals(SetupState.Phase.Testing, inFlight.phase)
        assertFalse(inFlight.inputsEnabled)
        assertFalse(inFlight.canTest)
        assertEquals(inFlight, reduce(inFlight, SetupAction.TestConnection))
    }

    @Test
    fun `a late probe result from an older generation is ignored`() {
        val inFlight = testing()
        val edited = reduce(inFlight, SetupAction.TokenChanged("dsp_newtoken1234"))
        val late = reduce(
            edited,
            SetupAction.TestSucceeded(inFlight.generation, "0.1.0", identity),
        )
        assertEquals(edited, late)
        assertNull(late.identity)
        assertFalse(late.canSave)
    }

    @Test
    fun `a late failure from an older generation is ignored`() {
        val inFlight = testing()
        val edited = reduce(inFlight, SetupAction.ServerUrlChanged("http://10.0.2.2:9999"))
        val late = reduce(edited, SetupAction.TestFailed(inFlight.generation, SetupFailure.Message("stale")))
        assertEquals(edited, late)
        assertNull(late.error)
    }

    @Test
    fun `concurrent probes keep only the newest result`() {
        val first = testing()
        val second = testing(reduce(first, SetupAction.TokenChanged("dsp_secondtoken12")))
        assertTrue(second.generation > first.generation)
        val stale = reduce(second, SetupAction.TestSucceeded(first.generation, "0.0.1", identity))
        assertEquals(second, stale)
        val fresh = reduce(second, SetupAction.TestSucceeded(second.generation, "0.1.0", identity))
        assertEquals(SetupState.Phase.Tested, fresh.phase)
        assertEquals("0.1.0", fresh.serverVersion)
    }

    @Test
    fun `save uses only tested credentials and cannot run after an edit`() {
        val success = tested()
        assertEquals(TestedCredentials("http://10.0.2.2:8888", "dsp_abcdefghijkl"), success.tested)
        val saving = reduce(success, SetupAction.Save)
        assertEquals(SetupState.Phase.Saving, saving.phase)
        val edited = reduce(success, SetupAction.TokenChanged("dsp_othertoken123"))
        assertEquals(edited, reduce(edited, SetupAction.Save))
        assertNull(edited.tested)
    }

    @Test
    fun `save failure returns to idle with a message and no tested credentials`() {
        val failed = reduce(
            tested(),
            SetupAction.SaveFailed(SetupFailure.Message("Could not save the server.")),
        )
        assertEquals(SetupState.Phase.Idle, failed.phase)
        assertEquals(SetupFailure.Message("Could not save the server."), failed.error)
        assertNull(failed.tested)
        assertFalse(failed.canSave)
    }

    @Test
    fun `saved marks completion and clears tested credentials`() {
        val saved = reduce(reduce(tested(), SetupAction.Save), SetupAction.Saved)
        assertTrue(saved.saved)
        assertNull(saved.tested)
    }

    @Test
    fun `failure clears identity and returns to idle`() {
        val failed = reduce(
            SetupState(phase = SetupState.Phase.Testing, identity = identity),
            SetupAction.TestFailed(0, SetupFailure.Message("The token was rejected.")),
        )
        assertEquals(SetupState.Phase.Idle, failed.phase)
        assertNull(failed.identity)
        assertEquals(SetupFailure.Message("The token was rejected."), failed.error)
    }

    @Test
    fun `save action stays visible while saving`() {
        val tested = tested()
        assertTrue(tested.showsSaveAction)
        val saving = reduce(tested, SetupAction.Save)
        assertEquals(SetupState.Phase.Saving, saving.phase)
        assertTrue(saving.showsSaveAction)
        assertFalse(SetupState().showsSaveAction)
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
