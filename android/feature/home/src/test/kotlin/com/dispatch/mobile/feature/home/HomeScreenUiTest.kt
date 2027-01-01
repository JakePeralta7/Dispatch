package com.dispatch.mobile.feature.home

import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.assertHeightIsAtLeast
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertWidthIsAtLeast
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.unit.dp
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
 * JVM Robolectric Compose gate for the Projects home: merged row semantics,
 * spoken action labels, 48 dp icon actions, live-region refresh errors and the
 * project count description.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], qualifiers = "w360dp-h900dp")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class HomeScreenUiTest {
    @get:Rule
    val compose = createComposeRule()

    private val projects = listOf(
        ProjectSummary(1, "Ecosystem Architecture Backlog", "EAB", "owner"),
        ProjectSummary(2, "Dispatch", "DSP", "admin"),
        ProjectSummary(3, "Ampy3", "AMPY3", "member"),
    )

    private fun setContent(
        state: HomeState,
        onOpenProject: (Long, String) -> Unit = { _, _ -> },
        onOpenSearch: () -> Unit = {},
        onOpenSettings: () -> Unit = {},
    ) {
        compose.setContent {
            DispatchTheme(darkTheme = false, highContrast = false, reduceMotion = true) {
                HomeScreen(
                    state = state,
                    onAction = {},
                    onOpenProject = onOpenProject,
                    onOpenSearch = onOpenSearch,
                    onOpenSettings = onOpenSettings,
                )
            }
        }
    }

    @Test
    fun `project rows merge visible text and expose a spoken open action`() {
        var opened: Pair<Long, String>? = null
        setContent(
            HomeState(
                phase = HomeState.Phase.Ready,
                projects = projects,
                serverHost = "10.0.2.2",
            ),
            onOpenProject = { id, name -> opened = id to name },
        )

        compose.onNodeWithText("Connected").assertIsDisplayed()
        compose.onNodeWithText("10.0.2.2").assertIsDisplayed()
        compose.onNodeWithContentDescription("3 projects").assertIsDisplayed()
        compose.onNodeWithText("EAB \u00b7 Owner").assertIsDisplayed()

        val row = compose.onNodeWithText("Ecosystem Architecture Backlog")
        val config = row.fetchSemanticsNode().config
        assertEquals(Role.Button, config[SemanticsProperties.Role])
        assertEquals("Open Ecosystem Architecture Backlog", config[SemanticsActions.OnClick].label)
        val rowTexts = config[SemanticsProperties.Text].map { it.text }
        assertTrue(
            "merged row should carry title and metadata: $rowTexts",
            rowTexts.containsAll(listOf("Ecosystem Architecture Backlog", "EAB \u00b7 Owner")),
        )
        row.assertHeightIsAtLeast(64.dp)
        row.performClick()
        assertEquals(1L to "Ecosystem Architecture Backlog", opened)
    }

    @Test
    fun `search and server actions are 48 dp labelled targets`() {
        var search = false
        var settings = false
        setContent(
            HomeState(
                phase = HomeState.Phase.Ready,
                projects = projects,
                serverHost = "10.0.2.2",
            ),
            onOpenSearch = { search = true },
            onOpenSettings = { settings = true },
        )

        val searchButton = compose.onNodeWithContentDescription("Search")
        searchButton.assertWidthIsAtLeast(48.dp)
        searchButton.assertHeightIsAtLeast(48.dp)
        searchButton.performClick()
        assertTrue(search)

        val menu = compose.onNodeWithContentDescription("Server actions")
        menu.assertWidthIsAtLeast(48.dp)
        menu.assertHeightIsAtLeast(48.dp)
        menu.performClick()
        compose.onNodeWithText("Server settings").assertIsDisplayed().performClick()
        assertTrue(settings)
    }

    @Test
    fun `refresh failure banner is an assertive live region while rows stay visible`() {
        setContent(
            HomeState(
                phase = HomeState.Phase.Ready,
                projects = projects,
                error = "Could not load projects.",
                serverHost = "10.0.2.2",
            ),
        )

        compose.onNodeWithText("Showing saved results").assertIsDisplayed()
        val error = compose.onNodeWithText("Could not load projects.")
        error.assertIsDisplayed()
        assertEquals(
            LiveRegionMode.Assertive,
            error.fetchSemanticsNode().config[SemanticsProperties.LiveRegion],
        )
        compose.onNodeWithText("Ecosystem Architecture Backlog").assertIsDisplayed()
    }
}
