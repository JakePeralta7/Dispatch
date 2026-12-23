package com.dispatch.mobile.feature.home

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HomeReducerTest {
    private val project = ProjectSummary(1, "EAB", "EAB", "admin")

    @Test
    fun `starts loading and becomes ready with projects`() {
        val initial = HomeState()
        assertEquals(HomeState.Phase.Loading, initial.phase)
        val ready = reduce(initial, HomeAction.ProjectsLoaded(listOf(project)))
        assertEquals(HomeState.Phase.Ready, ready.phase)
        assertEquals(1, ready.projects.size)
        assertFalse(ready.isEmpty)
    }

    @Test
    fun `ready with no projects is empty not failed`() {
        val ready = reduce(HomeState(), HomeAction.ProjectsLoaded(emptyList()))
        assertTrue(ready.isEmpty)
        assertEquals(HomeState.Phase.Ready, ready.phase)
    }

    @Test
    fun `failure keeps the message for the error state`() {
        val failed = reduce(HomeState(), HomeAction.LoadFailed("Could not reach the server."))
        assertEquals(HomeState.Phase.Failed, failed.phase)
        assertEquals("Could not reach the server.", failed.error)
    }

    @Test
    fun `refresh clears the previous error`() {
        val failed = reduce(HomeState(), HomeAction.LoadFailed("boom"))
        val refreshed = reduce(failed, HomeAction.Refresh)
        assertEquals(HomeState.Phase.Loading, refreshed.phase)
        assertEquals(null, refreshed.error)
    }

    @Test
    fun `server host is displayed without a scheme`() {
        val state = reduce(HomeState(), HomeAction.ServerHostKnown("10.0.2.2"))
        assertEquals("10.0.2.2", state.serverHost)
    }
}
