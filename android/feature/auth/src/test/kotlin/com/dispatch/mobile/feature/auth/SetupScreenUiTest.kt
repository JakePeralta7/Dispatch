package com.dispatch.mobile.feature.auth

import android.app.Activity
import android.view.WindowManager
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertHeightIsAtLeast
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertWidthIsAtLeast
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.design.DispatchTheme
import com.dispatch.mobile.core.security.findActivity
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * JVM Robolectric Compose gate for Setup: user-visible semantics, 48 dp touch
 * targets, FLAG_SECURE, error live region and 200% font scale. This runs in
 * JVM CI; the emulator test remains the device-level proof.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], qualifiers = "w360dp-h900dp")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class SetupScreenUiTest {
    @get:Rule
    val compose = createComposeRule()

    private val token = "dsp_faketoken123456"

    private fun idleState() = SetupState(serverUrl = "http://10.0.2.2:8888", token = token)

    private fun setContent(
        state: SetupState,
        onAction: (SetupAction) -> Unit = {},
    ) {
        compose.setContent {
            DispatchTheme(darkTheme = false, highContrast = false, reduceMotion = true) {
                SetupScreen(state = state, onAction = onAction)
            }
        }
    }

    @Test
    fun `idle form exposes guided fields and 48 dp actions without showing the token`() {
        var action: SetupAction? = null
        setContent(idleState(), onAction = { action = it })

        compose.onNodeWithText("Connect to your server").assertIsDisplayed()
        compose.onNodeWithText("Server URL").assertIsDisplayed()
        compose.onNodeWithText("API token").assertIsDisplayed()
        compose.onNodeWithText("Secure entry").assertIsDisplayed()
        val tokenField = compose.onNodeWithText("API token")
        val visibleToken = tokenField.fetchSemanticsNode().config[SemanticsProperties.EditableText].text
        assertFalse("token must stay masked on screen: $visibleToken", visibleToken.contains(token))
        assertTrue("masked token should be bullets: $visibleToken", visibleToken.all { it == '\u2022' })

        val test = compose.onNodeWithText("Test connection")
        test.assertHeightIsAtLeast(48.dp)
        test.performClick()
        assertEquals(SetupAction.TestConnection, action)

        val reveal = compose.onNodeWithContentDescription("Show API token")
        reveal.assertWidthIsAtLeast(48.dp)
        reveal.assertHeightIsAtLeast(48.dp)
    }

    @Test
    fun `tested state shows identity version and save action`() {
        val state = idleState().copy(
            phase = SetupState.Phase.Tested,
            tested = TestedCredentials("http://10.0.2.2:8888", token),
            serverVersion = "0.1.0",
            identity = Identity("Ada Lovelace", "ada", isInstanceAdmin = true),
        )
        var action: SetupAction? = null
        setContent(state, onAction = { action = it })

        compose.onNodeWithText("Connected").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Ada Lovelace").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Server version 0.1.0").performScrollTo().assertIsDisplayed()
        val save = compose.onNodeWithText("Save and continue").performScrollTo()
        save.assertIsDisplayed()
        save.assertHeightIsAtLeast(48.dp)
        save.performClick()
        assertEquals(SetupAction.Save, action)
    }

    @Test
    fun `setup failure is an assertive live region`() {
        val message = "Could not reach the server. Check the URL and network."
        setContent(idleState().copy(error = SetupFailure.Message(message)))

        val error = compose.onNodeWithText(message).performScrollTo()
        error.assertIsDisplayed()
        assertEquals(
            LiveRegionMode.Assertive,
            error.fetchSemanticsNode().config[SemanticsProperties.LiveRegion],
        )
    }

    @Test
    fun `setup keeps the hosting window secure while composed`() {
        var activity: Activity? = null
        compose.setContent {
            activity = LocalContext.current.findActivity()
            DispatchTheme(darkTheme = false, highContrast = false, reduceMotion = true) {
                SetupScreen(state = idleState(), onAction = {})
            }
        }
        compose.waitForIdle()
        assertNotNull("Robolectric test activity must be available", activity)
        compose.runOnIdle {
            val flags = activity!!.window.attributes.flags
            assertTrue(
                "SetupScreen must set FLAG_SECURE while visible",
                flags and WindowManager.LayoutParams.FLAG_SECURE != 0,
            )
        }
    }

    @Test
    fun `setup reflows at 200 percent font scale without horizontal clipping`() {
        var fontScale by mutableFloatStateOf(1f)
        compose.setContent {
            CompositionLocalProvider(LocalDensity provides Density(density = 1f, fontScale = fontScale)) {
                DispatchTheme(darkTheme = false, highContrast = false, reduceMotion = true) {
                    SetupScreen(state = idleState(), onAction = {})
                }
            }
        }

        val normalTitle = compose.onNodeWithText("Connect to your server").getUnclippedBoundsInRoot()
        compose.runOnIdle { fontScale = 2f }
        compose.waitForIdle()
        val root = compose.onRoot().getUnclippedBoundsInRoot()
        val scaledTitle = compose.onNodeWithText("Connect to your server").getUnclippedBoundsInRoot()
        val button = compose.onNodeWithText("Test connection").getUnclippedBoundsInRoot()

        assertTrue(
            "title height should grow with 200% font scale: normal=$normalTitle scaled=$scaledTitle",
            (scaledTitle.bottom - scaledTitle.top) > (normalTitle.bottom - normalTitle.top),
        )
        listOf("title" to scaledTitle, "button" to button).forEach { (label, bounds) ->
            assertTrue(
                "$label must stay inside the viewport horizontally: $bounds root=$root",
                bounds.left >= root.left - 0.5.dp && bounds.right <= root.right + 0.5.dp,
            )
        }
        compose.onAllNodesWithText("Server URL").assertCountEquals(1)
        compose.onAllNodesWithText("API token").assertCountEquals(1)
    }
}
