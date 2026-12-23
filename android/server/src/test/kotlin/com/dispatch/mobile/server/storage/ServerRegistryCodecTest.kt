package com.dispatch.mobile.server.storage

import com.dispatch.mobile.server.net.ServerUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerRegistryCodecTest {
    private val first = ServerEntry.create(ServerUrl("http", "10.0.2.2", 8888), "Emulator", now = 1)
    private val second = ServerEntry.create(ServerUrl("https", "dispatch.example.com", 443), "Prod", now = 2)

    @Test
    fun `round-trips state`() {
        val state = ServerRegistryState(activeServerId = first.id, servers = listOf(first, second))
        assertEquals(state, ServerRegistryCodec.decode(ServerRegistryCodec.encode(state)))
    }

    @Test
    fun `corrupt metadata degrades to empty`() {
        assertEquals(ServerRegistryState(), ServerRegistryCodec.decode("{not json"))
        assertEquals(ServerRegistryState(), ServerRegistryCodec.decode(null))
    }

    @Test
    fun `active id must reference a stored server`() {
        val state = ServerRegistryState(activeServerId = "missing", servers = listOf(first))
        assertNull(ServerRegistryCodec.decode(ServerRegistryCodec.encode(state)).activeServerId)
    }

    @Test
    fun `upsert replaces by id and remove clears the active pointer`() {
        var state = ServerRegistryCodec.upsert(ServerRegistryState(), first)
        state = ServerRegistryCodec.setActive(state, first.id)
        state = ServerRegistryCodec.upsert(state, first.copy(label = "Renamed"))
        assertEquals(1, state.servers.size)
        assertEquals("Renamed", state.servers.single().label)
        state = ServerRegistryCodec.remove(state, first.id)
        assertTrue(state.servers.isEmpty())
        assertNull(state.activeServerId)
    }

    @Test
    fun `id is stable per origin and base path`() {
        val a = ServerEntry.idFor(ServerUrl("http", "10.0.2.2", 8888))
        val b = ServerEntry.idFor(ServerUrl("http", "10.0.2.2", 8888, "/base"))
        val c = ServerEntry.idFor(ServerUrl("http", "10.0.2.2", 8888))
        assertEquals(a, c)
        assertTrue(a != b)
    }

    @Test
    fun `setActive ignores unknown ids`() {
        val state = ServerRegistryCodec.setActive(ServerRegistryState(servers = listOf(first)), "nope")
        assertNull(state.activeServerId)
    }
}
