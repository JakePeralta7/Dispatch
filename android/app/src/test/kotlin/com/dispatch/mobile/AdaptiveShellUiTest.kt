package com.dispatch.mobile

import androidx.compose.material3.Text
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import com.dispatch.mobile.core.design.DispatchTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * JVM Robolectric layout gate for the adaptive shell: compact windows get the
 * bottom bar, wide windows get the rail, and both select top-level tabs.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], qualifiers = "w411dp-h891dp")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class AdaptiveShellUiTest {
    @get:Rule
    val compose = createComposeRule()

    private fun setContent(
        selected: TopLevelDestination,
        onSelect: (TopLevelDestination) -> Unit,
    ) {
        compose.setContent {
            DispatchTheme(darkTheme = false, highContrast = false, reduceMotion = true) {
                AdaptiveShell(
                    showNavigation = true,
                    selected = selected,
                    onSelect = onSelect,
                ) {
                    Text("Shell content")
                }
            }
        }
    }

    @Test
    fun `compact shell places labelled navigation at the bottom and selects tabs`() {
        var selected: TopLevelDestination? = null
        setContent(TopLevelDestination.Projects) { selected = it }

        compose.onNodeWithText("Shell content").assertIsDisplayed()
        val root = compose.onRoot().getUnclippedBoundsInRoot()
        val projects = compose.onNodeWithText("Projects")
        projects.assertIsDisplayed()
        val bounds = projects.getUnclippedBoundsInRoot()
        assertTrue(
            "compact navigation must sit in the lower half: $bounds root=$root",
            bounds.top > (root.bottom / 2),
        )

        compose.onNodeWithText("Inbox").performClick()
        assertEquals(TopLevelDestination.Inbox, selected)
    }

    @Test
    @Config(sdk = [34], qualifiers = "w1000dp-h800dp")
    fun `expanded shell places labelled navigation on the rail and selects tabs`() {
        var selected: TopLevelDestination? = null
        setContent(TopLevelDestination.Projects) { selected = it }

        compose.onNodeWithText("Shell content").assertIsDisplayed()
        val root = compose.onRoot().getUnclippedBoundsInRoot()
        val projects = compose.onNodeWithText("Projects")
        projects.assertIsDisplayed()
        val bounds = projects.getUnclippedBoundsInRoot()
        assertTrue(
            "expanded rail must sit in the leading upper region: $bounds root=$root",
            bounds.left < (root.right / 2) && bounds.top < (root.bottom / 2),
        )

        compose.onNodeWithText("Settings").performClick()
        assertEquals(TopLevelDestination.Settings, selected)
    }
}
