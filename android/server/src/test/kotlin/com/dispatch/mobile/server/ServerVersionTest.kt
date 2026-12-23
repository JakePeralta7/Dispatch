package com.dispatch.mobile.server

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerVersionTest {
    @Test
    fun `equal and newer versions are supported`() {
        assertTrue(ServerVersion.isSupported("0.1.0"))
        assertTrue(ServerVersion.isSupported("0.1.1"))
        assertTrue(ServerVersion.isSupported("1.0.0"))
        assertTrue(ServerVersion.isSupported("0.10.0", minimum = "0.9.9"))
    }

    @Test
    fun `older versions are rejected`() {
        assertFalse(ServerVersion.isSupported("0.0.9"))
        assertFalse(ServerVersion.isSupported("0.1.0", minimum = "0.2.0"))
    }

    @Test
    fun `prerelease suffixes compare by their numeric core`() {
        assertTrue(ServerVersion.isSupported("1.2.3-rc.1"))
        assertTrue(ServerVersion.isSupported("1.2.3+build.7"))
    }

    @Test
    fun `unparseable versions fail closed`() {
        assertFalse(ServerVersion.isSupported(""))
        assertFalse(ServerVersion.isSupported("dev"))
        assertFalse(ServerVersion.isSupported("1.x.0"))
    }
}
