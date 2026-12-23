package com.dispatch.mobile.server.net

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CleartextPolicyTest {
    @Test
    fun `private and lab hosts allow cleartext`() {
        val allowed = listOf(
            "10.0.2.2",
            "192.168.1.10",
            "172.16.0.1",
            "172.31.255.254",
            "127.0.0.1",
            "169.254.10.20",
            "100.64.0.1",
            "100.127.255.254",
            "localhost",
            "dispatch.local",
            "machine.ts.net",
            "dispatch.internal",
            "box.home.arpa",
            "fd00::1",
            "fe80::1",
            "::1",
        )
        allowed.forEach { assertTrue("$it should be private", CleartextPolicy.isPrivateHost(it)) }
    }

    @Test
    fun `public hosts refuse cleartext`() {
        val denied = listOf(
            "8.8.8.8",
            "172.32.0.1",
            "172.15.255.255",
            "100.63.0.1",
            "100.128.0.1",
            "dispatch.example.com",
            "example.ts.net.evil.com",
            "2001:db8::1",
        )
        denied.forEach { assertFalse("$it should be public", CleartextPolicy.isPrivateHost(it)) }
    }

    @Test
    fun `policy checks the url scheme`() {
        assertTrue(CleartextPolicy.allows(ServerUrl("http", "10.0.2.2", 8888)))
        assertFalse(CleartextPolicy.allows(ServerUrl("http", "8.8.8.8", 80)))
        assertTrue(CleartextPolicy.allows(ServerUrl("https", "8.8.8.8", 443)))
    }
}
