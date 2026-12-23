package com.dispatch.mobile.core.security

import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TokenStoreTest {
    @Test
    fun `in-memory store round-trips and deletes`() = runTest {
        val store = InMemoryTokenStore()
        assertFalse(store.has("srv"))
        store.put("srv", "dsp_token")
        assertTrue(store.has("srv"))
        assertEquals("dsp_token", store.get("srv"))
        store.delete("srv")
        assertNull(store.get("srv"))
        assertFalse(store.has("srv"))
    }

    @Test
    fun `token format accepts dispatch shaped tokens`() {
        assertTrue(TokenFormat.isValid("dsp_abcdefghijkl"))
        assertTrue(TokenFormat.isValid("dsp_A-b_9LongEnough"))
        assertFalse(TokenFormat.isValid(""))
        assertFalse(TokenFormat.isValid("abc"))
        assertFalse(TokenFormat.isValid("dsp_"))
        assertFalse(TokenFormat.isValid("dsp_has spaces"))
        assertFalse(TokenFormat.isValid("Bearer dsp_abcdefghijkl"))
    }

    @Test
    fun `validation classifies tokens without carrying their value`() {
        assertNull(TokenFormat.validationError("dsp_abcdefghijkl"))
        assertEquals(TokenValidationError.Blank, TokenFormat.validationError(""))
        assertEquals(TokenValidationError.MissingPrefix, TokenFormat.validationError("secret-value"))
        assertEquals(TokenValidationError.Malformed, TokenFormat.validationError("dsp_has spaces"))
        // The error is an enum with no payload: it cannot echo the token.
        val bad = "secret-value"
        assertFalse(TokenFormat.validationError(bad).toString().contains(bad))
    }
}
