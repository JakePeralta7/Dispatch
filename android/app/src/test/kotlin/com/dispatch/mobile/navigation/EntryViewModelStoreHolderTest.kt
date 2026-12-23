package com.dispatch.mobile.navigation

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class EntryViewModelStoreHolderTest {
    private val dispatcher = StandardTestDispatcher()

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    class MarkerViewModel : ViewModel() {
        var cancelled = false

        init {
            viewModelScope.launch {
                try {
                    awaitCancellation()
                } finally {
                    cancelled = true
                }
            }
        }
    }

    private fun marker(holder: EntryViewModelStoreHolder, key: String): MarkerViewModel {
        val owner = object : androidx.lifecycle.ViewModelStoreOwner {
            override val viewModelStore = holder.store(key)
        }
        return ViewModelProvider(owner)[MarkerViewModel::class.java]
    }

    @Test
    fun `same key shares a store and different keys are isolated`() {
        val holder = EntryViewModelStoreHolder()
        assertSame(holder.store("tasks-1"), holder.store("tasks-1"))
        assertNotSame(holder.store("tasks-1"), holder.store("tasks-2"))
    }

    @Test
    fun `project and task entries get independent view models`() {
        val holder = EntryViewModelStoreHolder()
        val first = marker(holder, "tasks-1")
        val second = marker(holder, "tasks-2")
        assertNotSame(first, second)
        assertSame(first, marker(holder, "tasks-1"))
    }

    @Test
    fun `clearing one entry cancels only its view model scope`() = runTest(dispatcher) {
        val holder = EntryViewModelStoreHolder()
        val first = marker(holder, "tasks-1")
        val second = marker(holder, "tasks-2")
        runCurrent()

        holder.clear("tasks-1")
        advanceUntilIdle()

        assertTrue(first.cancelled)
        assertFalse(second.cancelled)
        assertEquals(false, holder.store("tasks-2") == holder.store("tasks-1"))
    }

    @Test
    fun `retain keeps live entries across forward navigation and rotation`() = runTest(dispatcher) {
        val holder = EntryViewModelStoreHolder()
        val home = marker(holder, "home")
        val tasks = marker(holder, "tasks-1")
        val detail = marker(holder, "task-9")
        runCurrent()

        // Forward navigation: all three keys stay in the back stack even
        // though NavDisplay stops composing the entries below the top.
        holder.retain(setOf("home", "tasks-1", "task-9"))
        advanceUntilIdle()
        assertFalse(home.cancelled)
        assertFalse(tasks.cancelled)
        assertFalse(detail.cancelled)

        // Rotation: the composition is recreated but the holder survives, so
        // re-resolving the same key returns the same ViewModel instance.
        assertSame(detail, marker(holder, "task-9"))

        // Popping task detail clears only its store.
        holder.retain(setOf("home", "tasks-1"))
        advanceUntilIdle()
        assertFalse(home.cancelled)
        assertFalse(tasks.cancelled)
        assertTrue(detail.cancelled)

        // Popping tasks keeps home.
        holder.retain(setOf("home"))
        advanceUntilIdle()
        assertFalse(home.cancelled)
        assertTrue(tasks.cancelled)

        holder.clearAll()
        advanceUntilIdle()
        assertTrue(home.cancelled)
    }

    @Test
    fun `a cleared entry starts fresh on re-entry`() = runTest(dispatcher) {
        val holder = EntryViewModelStoreHolder()
        val first = marker(holder, "task-9")
        holder.clear("task-9")
        advanceUntilIdle()
        val reentered = marker(holder, "task-9")
        assertNotSame(first, reentered)
        assertFalse(reentered.cancelled)
    }

    @Test
    fun `activity teardown cancels every entry`() = runTest(dispatcher) {
        val holderStore = androidx.lifecycle.ViewModelStore()
        val holderFactory = viewModelFactory { initializer { EntryViewModelStoreHolder() } }
        val holder = ViewModelProvider(holderStore, holderFactory)[EntryViewModelStoreHolder::class.java]
        val first = marker(holder, "home")
        val second = marker(holder, "setup")
        runCurrent()
        holderStore.clear()
        advanceUntilIdle()
        assertTrue(first.cancelled)
        assertTrue(second.cancelled)
    }
}
