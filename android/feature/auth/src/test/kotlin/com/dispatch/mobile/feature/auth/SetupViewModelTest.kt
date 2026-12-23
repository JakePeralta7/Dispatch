package com.dispatch.mobile.feature.auth

import com.dispatch.mobile.server.model.Health
import com.dispatch.mobile.server.model.Project
import com.dispatch.mobile.server.model.Task
import com.dispatch.mobile.server.model.TaskDetail
import com.dispatch.mobile.server.model.Ticket
import com.dispatch.mobile.server.model.User
import com.dispatch.mobile.server.net.ApiError
import com.dispatch.mobile.server.net.DispatchApi
import com.dispatch.mobile.server.net.ServerUrl
import com.dispatch.mobile.server.storage.ServerEntry
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class SetupViewModelTest {
    private val dispatcher = StandardTestDispatcher()

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private class FakeGateway(
        val apis: ArrayDeque<DispatchApi> = ArrayDeque(),
        var saveError: Exception? = null,
    ) : SetupGateway {
        val saved = mutableListOf<TestedCredentials>()

        override fun api(url: ServerUrl, token: String): DispatchApi = apis.removeFirst()

        override suspend fun save(url: ServerUrl, label: String, token: String): ServerEntry {
            saveError?.let { throw it }
            saved += TestedCredentials(url.toString(), token)
            return ServerEntry.create(url, label, now = 0)
        }
    }

    private fun api(
        gate: CompletableDeferred<Unit>? = null,
        version: String = "0.1.0",
    ): DispatchApi = object : DispatchApi {
        override suspend fun health(): Health {
            gate?.await()
            return Health("ok", version)
        }

        override suspend fun me(): User = User(1, "admin", null, "Admin", true, false)
        override suspend fun projects(): List<Project> = emptyList()
        override suspend fun tasks(projectId: Long): List<Task> = emptyList()
        override suspend fun task(taskId: Long): TaskDetail = error("unused")
        override suspend fun mintWsTicket(): Ticket = error("unused")
    }

    private fun SetupViewModel.enter(
        url: String = "http://10.0.2.2:8888",
        token: String = "dsp_abcdefghijkl",
    ) {
        onAction(SetupAction.ServerUrlChanged(url))
        onAction(SetupAction.TokenChanged(token))
    }

    @Test
    fun `successful probe enables save and saves the tested credentials`() = runTest(dispatcher) {
        val gateway = FakeGateway(ArrayDeque(listOf(api())))
        val viewModel = SetupViewModel(gateway)
        viewModel.enter()
        viewModel.onAction(SetupAction.TestConnection)
        advanceUntilIdle()
        assertEquals(SetupState.Phase.Tested, viewModel.state.value.phase)

        viewModel.onAction(SetupAction.Save)
        advanceUntilIdle()
        assertTrue(viewModel.state.value.saved)
        assertEquals(
            listOf(TestedCredentials("http://10.0.2.2:8888", "dsp_abcdefghijkl")),
            gateway.saved,
        )
    }

    @Test
    fun `editing during a probe cancels it and keeps the new fields`() = runTest(dispatcher) {
        val gate = CompletableDeferred<Unit>()
        val gateway = FakeGateway(ArrayDeque(listOf(api(gate))))
        val viewModel = SetupViewModel(gateway)
        viewModel.enter()
        viewModel.onAction(SetupAction.TestConnection)
        runCurrent()

        viewModel.onAction(SetupAction.TokenChanged("dsp_newtoken1234"))
        gate.complete(Unit)
        advanceUntilIdle()

        assertEquals(SetupState.Phase.Idle, viewModel.state.value.phase)
        assertEquals("dsp_newtoken1234", viewModel.state.value.token)
        assertNull(viewModel.state.value.identity)
        assertTrue(gateway.saved.isEmpty())
    }

    @Test
    fun `a slower older probe never overwrites the newer result`() = runTest(dispatcher) {
        val gate = CompletableDeferred<Unit>()
        val gateway = FakeGateway(ArrayDeque(listOf(api(gate, "0.0.1"), api(version = "0.1.0"))))
        val viewModel = SetupViewModel(gateway)
        viewModel.enter()
        viewModel.onAction(SetupAction.TestConnection)
        runCurrent()

        viewModel.onAction(SetupAction.TokenChanged("dsp_secondtoken12"))
        viewModel.onAction(SetupAction.TestConnection)
        advanceUntilIdle()
        gate.complete(Unit)
        advanceUntilIdle()

        assertEquals(SetupState.Phase.Tested, viewModel.state.value.phase)
        assertEquals("0.1.0", viewModel.state.value.serverVersion)
    }

    @Test
    fun `a second test tap while testing does not cancel the running probe`() = runTest(dispatcher) {
        val gate = CompletableDeferred<Unit>()
        val gateway = FakeGateway(ArrayDeque(listOf(api(gate))))
        val viewModel = SetupViewModel(gateway)
        viewModel.enter()
        viewModel.onAction(SetupAction.TestConnection)
        runCurrent()

        // Ignored: canTest is false while Testing. If it cancelled the probe
        // the state would stay Testing forever and the gate would never apply.
        viewModel.onAction(SetupAction.TestConnection)
        gate.complete(Unit)
        advanceUntilIdle()

        assertEquals(SetupState.Phase.Tested, viewModel.state.value.phase)
    }

    @Test
    fun `save failure returns to idle with a safe message`() = runTest(dispatcher) {
        val gateway = FakeGateway(ArrayDeque(listOf(api())))
        gateway.saveError = ApiError.Transport(RuntimeException("boom"))
        val viewModel = SetupViewModel(gateway)
        viewModel.enter()
        viewModel.onAction(SetupAction.TestConnection)
        advanceUntilIdle()
        viewModel.onAction(SetupAction.Save)
        advanceUntilIdle()

        assertEquals(SetupState.Phase.Idle, viewModel.state.value.phase)
        assertEquals(
            SetupFailure.Message("Could not reach the server. Check the URL and network."),
            viewModel.state.value.error,
        )
        assertTrue(gateway.saved.isEmpty())
    }

    @Test
    fun `an invalid url is rejected before any network call`() = runTest(dispatcher) {
        val gateway = FakeGateway()
        val viewModel = SetupViewModel(gateway)
        viewModel.enter(url = "ftp://dispatch.example.com")
        viewModel.onAction(SetupAction.TestConnection)
        advanceUntilIdle()

        assertEquals(SetupState.Phase.Idle, viewModel.state.value.phase)
        assertTrue(viewModel.state.value.urlError != null)
    }
}
