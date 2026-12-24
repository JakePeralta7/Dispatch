package com.dispatch.mobile.core.ui

import io.github.jakeperalta7.uicomponents.kit.initialsOf
import org.junit.Assert.assertEquals
import org.junit.Test

class DispatchAvatarTest {
    @Test
    fun `initials take the first letter of up to two words`() {
        assertEquals("AL", initialsOf("Ada Lovelace"))
        assertEquals("A", initialsOf("ada"))
        assertEquals("JW", initialsOf("  John   Wick "))
        assertEquals("E\u00c1", initialsOf("Emmett \u00c1lvarez"))
    }

    @Test
    fun `blank or missing names degrade to a dash placeholder`() {
        assertEquals("?", initialsOf(null))
        assertEquals("?", initialsOf(""))
        assertEquals("?", initialsOf("   "))
    }
}
