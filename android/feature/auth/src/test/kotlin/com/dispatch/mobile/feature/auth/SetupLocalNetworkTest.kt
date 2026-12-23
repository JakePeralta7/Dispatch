package com.dispatch.mobile.feature.auth

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The Android 17 local-network permission is contextual: loopback (adb
 * reverse) is exempt, while LAN and emulator host addresses are not.
 */
class SetupLocalNetworkTest {
    @Test
    fun `loopback never asks for local network permission`() {
        assertFalse(isLocalNetworkTarget("http://127.0.0.1:8888"))
        assertFalse(isLocalNetworkTarget("http://localhost:8888"))
        assertFalse(isLocalNetworkTarget("http://[::1]:8888"))
    }

    @Test
    fun `lan and emulator host addresses are local network targets`() {
        assertTrue(isLocalNetworkTarget("http://10.0.2.2:8888"))
        assertTrue(isLocalNetworkTarget("http://192.168.1.20:8080"))
        assertTrue(isLocalNetworkTarget("http://dispatch.local:8080"))
        assertTrue(isLocalNetworkTarget("http://100.101.102.103:8888"))
    }

    @Test
    fun `public and blank hosts are not`() {
        assertFalse(isLocalNetworkTarget("https://dispatch.example.com"))
        assertFalse(isLocalNetworkTarget(""))
        assertFalse(isLocalNetworkTarget("not a url"))
    }
}
