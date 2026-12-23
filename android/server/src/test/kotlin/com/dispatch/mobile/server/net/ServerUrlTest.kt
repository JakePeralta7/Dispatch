package com.dispatch.mobile.server.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerUrlTest {
    private fun valid(raw: String): ServerUrl =
        (ServerUrls.parse(raw) as? ServerUrlResult.Valid)?.url
            ?: error("expected a valid URL for a test input")

    private fun invalid(raw: String): String =
        (ServerUrls.parse(raw) as? ServerUrlResult.Invalid)?.reason
            ?: error("expected an invalid URL for a test input")

    @Test
    fun `emulator loopback parses and normalizes`() {
        val url = valid(" http://10.0.2.2:8888/ ")
        assertEquals("http", url.scheme)
        assertEquals("10.0.2.2", url.host)
        assertEquals(8888, url.port)
        assertEquals("", url.basePath)
        assertEquals("http://10.0.2.2:8888", url.origin)
        assertEquals("http://10.0.2.2:8888/api/v1/healthz", url.httpUrl("/api/v1/healthz"))
    }

    @Test
    fun `https default port is omitted from the origin`() {
        val url = valid("https://dispatch.example.com/")
        assertEquals(443, url.port)
        assertEquals("https://dispatch.example.com", url.origin)
    }

    @Test
    fun `explicit non-default port is kept`() {
        assertEquals("https://dispatch.example.com:8443", valid("https://dispatch.example.com:8443").origin)
    }

    @Test
    fun `base path is normalized and kept`() {
        val url = valid("https://dispatch.example.com/dispatch/")
        assertEquals("/dispatch", url.basePath)
        assertEquals("https://dispatch.example.com/dispatch/api/v1/auth/me", url.httpUrl("/api/v1/auth/me"))
    }

    @Test
    fun `missing scheme defaults to http for private hosts and https otherwise`() {
        assertEquals("http", valid("10.0.2.2:8888").scheme)
        assertEquals("http", valid("192.168.1.4:8080").scheme)
        assertEquals("https", valid("dispatch.example.com").scheme)
    }

    @Test
    fun `websocket url mirrors the scheme`() {
        assertEquals(
            "ws://10.0.2.2:8888/api/v1/ws?ticket=t",
            valid("http://10.0.2.2:8888").webSocketUrl("/api/v1/ws?ticket=t"),
        )
        assertEquals(
            "wss://dispatch.example.com/base/api/v1/ws?ticket=t",
            valid("https://dispatch.example.com/base").webSocketUrl("/api/v1/ws?ticket=t"),
        )
    }

    @Test
    fun `ipv6 private host keeps brackets`() {
        val url = valid("http://[fd00::1]:8080")
        assertEquals("fd00::1", url.host)
        assertEquals("http://[fd00::1]:8080", url.origin)
    }

    @Test
    fun `cleartext to a public host is rejected`() {
        assertTrue(invalid("http://dispatch.example.com").contains("https"))
        assertTrue(invalid("http://8.8.8.8").contains("https"))
    }

    @Test
    fun `userinfo query and fragment are rejected`() {
        assertTrue(invalid("https://user:pass@dispatch.example.com").contains("username"))
        assertTrue(invalid("https://dispatch.example.com/?x=1").contains("query"))
        assertTrue(invalid("https://dispatch.example.com/#frag").contains("query"))
    }

    @Test
    fun `unsupported schemes and malformed input are rejected`() {
        assertTrue(invalid("ftp://dispatch.example.com").contains("http"))
        assertTrue(invalid("").contains("Enter"))
        assertTrue(invalid("https://dispatch.example.com/a/../b").contains("base path"))
        assertTrue(invalid("https://dispatch.example.com/a b").contains("spaces") || invalid("https://dispatch.example.com/a b").contains("valid"))
    }
}
