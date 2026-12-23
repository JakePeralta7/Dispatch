package com.dispatch.mobile.server.storage

import com.dispatch.mobile.server.net.ServerUrl
import java.io.File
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

    @Test
    fun `corrupt entries are dropped on decode`() {
        val state = ServerRegistryState(
            activeServerId = "bad",
            servers = listOf(
                first,
                first.copy(id = "short"),
                first.copy(id = "Z".repeat(24)),
                first.copy(host = "bad host"),
                first.copy(host = ""),
                first.copy(scheme = "ftp"),
                first.copy(port = 0),
                first.copy(basePath = "/a/../b"),
                first.copy(basePath = "/bad\u0001path"),
                first.copy(host = "bad host"),
                first.copy(label = "x".repeat(101)),
            ),
        )
        val decoded = ServerRegistryCodec.decode(ServerRegistryCodec.encode(state))
        assertEquals(listOf(first), decoded.servers)
        assertNull(decoded.activeServerId)
    }

    @Test
    fun `toServerUrlOrNull never throws on corrupt metadata`() {
        assertEquals(first.toServerUrl(), first.toServerUrlOrNull())
        assertNull(first.copy(port = 0).toServerUrlOrNull())
        assertNull(first.copy(basePath = "no-slash").toServerUrlOrNull())
    }

    @Test
    fun `namespace file is hashed and stays inside the base directory`() {
        val base = File("build/tmp/namespace-test")
        val hostile = ServerScopedDataStores.namespaceFile(base, "../../evil")
        val normal = ServerScopedDataStores.namespaceFile(base, "server-1")
        assertEquals(File(base, "servers"), hostile.parentFile)
        assertTrue(hostile.name.matches(Regex("[a-f0-9]{32}\\.preferences_pb")))
        assertTrue(hostile != normal)
        assertEquals(hostile, ServerScopedDataStores.namespaceFile(base, "../../evil"))
    }
}
