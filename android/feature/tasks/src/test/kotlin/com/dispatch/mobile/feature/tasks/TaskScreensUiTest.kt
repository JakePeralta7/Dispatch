package com.dispatch.mobile.feature.tasks

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.toPixelMap
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertHeightIsAtLeast
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertWidthIsAtLeast
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.design.DispatchTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * JVM Robolectric Compose gate for task list/detail: merged row and progress
 * semantics, live subtask state, 48 dp filter targets, 200% font-scale reflow
 * and a minimal rendered screenshot smoke check (light vs dark).
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], qualifiers = "w360dp-h780dp")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class TaskScreensUiTest {
    @get:Rule
    val compose = createComposeRule()

    private val tasks = listOf(
        TaskSummary(1, "DSP-101", "Add optimistic updates to the board", "In progress", "in_progress", "high", "2026-12-27", 3, "Ada Lovelace"),
        TaskSummary(2, "DSP-102", "Document the setup flow", "Todo", "todo", "medium", null, 1, null),
        TaskSummary(3, "DSP-103", "Fix the token refresh race", "Done", "done", "urgent", "2026-12-20", 2, "Grace Hopper"),
    )

    private fun readyState() = TaskListState(
        phase = TaskListState.Phase.Ready,
        projectName = "Dispatch Android",
        realtime = RealtimeStatus.Connected,
        tasks = tasks,
    )

    private fun detailView() = TaskDetailView(
        id = 9,
        key = "DSP-123",
        title = "Design the task detail screen",
        description = "The detail view leads with the title.\n\nProperties stay aligned.",
        status = "In progress",
        statusCategory = "in_progress",
        priority = "high",
        dueDate = null,
        projectId = 1,
        version = 4,
        tags = listOf(TagView("android", "#B35309"), TagView("design", null)),
        subtaskTotal = 3,
        subtaskDone = 1,
        subtasks = listOf(
            SubtaskView("DSP-130", "Write the layout", done = true),
            SubtaskView("DSP-131", "Add previews", done = false),
            SubtaskView("DSP-132", "Polish spacing", done = false),
        ),
        assigneeName = "Ada Lovelace",
    )

    private fun readyDetailState() = TaskDetailState(
        phase = TaskDetailState.Phase.Ready,
        task = detailView(),
    )

    @Test
    fun `task list rows merge visible content and expose spoken open actions`() {
        var opened: Long? = null
        compose.setContent {
            DispatchTheme(darkTheme = false, highContrast = false, reduceMotion = true) {
                TaskListScreen(
                    state = readyState(),
                    onAction = {},
                    onBack = {},
                    onOpenTask = { opened = it },
                )
            }
        }

        compose.onNodeWithText("Dispatch Android").assertIsDisplayed()
        compose.onNodeWithContentDescription("3 tasks").assertIsDisplayed()
        compose.onNodeWithText("High").assertIsDisplayed()
        compose.onNodeWithText("No due date").assertIsDisplayed()
        compose.onNodeWithContentDescription("Assigned to Ada Lovelace", useUnmergedTree = true).assertExists()

        listOf("Back", "Sort tasks", "Refresh").forEach { description ->
            val button = compose.onNodeWithContentDescription(description)
            button.assertWidthIsAtLeast(48.dp)
            button.assertHeightIsAtLeast(48.dp)
        }
        compose.onNodeWithText("All").assertHeightIsAtLeast(48.dp)

        val row = compose.onNodeWithText("Add optimistic updates to the board")
        val config = row.fetchSemanticsNode().config
        assertEquals(Role.Button, config[SemanticsProperties.Role])
        assertEquals("Open Add optimistic updates to the board", config[SemanticsActions.OnClick].label)
        val texts = config[SemanticsProperties.Text].map { it.text }
        assertTrue(
            "merged task row should carry title and key text: $texts",
            texts.containsAll(listOf("Add optimistic updates to the board", "DSP-101")),
        )
        row.assertHeightIsAtLeast(48.dp)
        row.performClick()
        assertEquals(1L, opened)
    }

    @Test
    fun `task detail exposes progress, subtask state and read-only content`() {
        compose.setContent {
            DispatchTheme(darkTheme = false, highContrast = false, reduceMotion = true) {
                TaskDetailScreen(
                    state = readyDetailState(),
                    projectName = "Dispatch Android",
                    onAction = {},
                    onBack = {},
                )
            }
        }

        compose.onNodeWithText("Design the task detail screen").assertIsDisplayed()
        compose.onNodeWithText("The detail view leads with the title.").assertIsDisplayed()
        compose.onNodeWithText("Properties stay aligned.").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Ada Lovelace").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("android").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("design").performScrollTo().assertIsDisplayed()
        compose.onAllNodesWithText("1 of 3 done").assertCountEquals(2)

        val progress = compose.onNodeWithContentDescription("Subtask progress: 1 of 3 done")
        progress.performScrollTo().assertIsDisplayed()
        assertEquals(
            listOf("Subtask progress: 1 of 3 done"),
            progress.fetchSemanticsNode().config[SemanticsProperties.ContentDescription],
        )
        compose.onAllNodesWithContentDescription("Done", useUnmergedTree = true).assertCountEquals(1)
        compose.onAllNodesWithContentDescription("Open", useUnmergedTree = true).assertCountEquals(2)
        compose.onNodeWithText("Read-only in M0. Editing, comments and attachments arrive in M1.")
            .performScrollTo()
            .assertIsDisplayed()
    }

    @Test
    fun `task row reflows at 200 percent font scale inside the viewport`() {
        var fontScale by mutableFloatStateOf(1f)
        val narrowTasks = listOf(tasks.first().copy(dueDate = null))
        compose.setContent {
            CompositionLocalProvider(LocalDensity provides Density(density = 1f, fontScale = fontScale)) {
                DispatchTheme(darkTheme = false, highContrast = false, reduceMotion = true) {
                    TaskListScreen(
                        state = readyState().copy(tasks = narrowTasks),
                        onAction = {},
                        onBack = {},
                        onOpenTask = {},
                    )
                }
            }
        }

        val normalRow = compose.onNodeWithText("Add optimistic updates to the board").getUnclippedBoundsInRoot()
        compose.runOnIdle { fontScale = 2f }
        compose.waitForIdle()
        val root = compose.onRoot().getUnclippedBoundsInRoot()
        val scaledRow = compose.onNodeWithText("Add optimistic updates to the board").getUnclippedBoundsInRoot()

        assertTrue(
            "row should grow/wrap at 200% font scale: normal=$normalRow scaled=$scaledRow",
            (scaledRow.bottom - scaledRow.top) > (normalRow.bottom - normalRow.top),
        )
        listOf("Add optimistic updates to the board", "High", "No due date").forEach { label ->
            val bounds = compose.onNodeWithText(label, useUnmergedTree = true).getUnclippedBoundsInRoot()
            assertTrue(
                "$label must not be clipped horizontally at 200%: $bounds root=$root",
                bounds.left >= root.left - 0.5.dp && bounds.right <= root.right + 0.5.dp,
            )
        }
    }

    @Test
    fun `detail screenshot smoke differs between light and dark theme`() {
        val dark = mutableStateOf(false)
        compose.setContent {
            DispatchTheme(darkTheme = dark.value, highContrast = false, reduceMotion = true) {
                TaskDetailScreen(
                    state = readyDetailState(),
                    projectName = "Dispatch Android",
                    onAction = {},
                    onBack = {},
                )
            }
        }

        compose.waitForIdle()
        val light = compose.onRoot().captureToImage()
        compose.runOnIdle { dark.value = true }
        compose.waitForIdle()
        val darkImage = compose.onRoot().captureToImage()

        assertTrue("screenshot has content", light.width > 0 && light.height > 0)
        assertFalse(
            "dark theme must produce a visibly different render",
            imagesEqual(light, darkImage),
        )
    }

    private fun imagesEqual(first: ImageBitmap, second: ImageBitmap): Boolean {
        if (first.width != second.width || first.height != second.height) return false
        val firstPixels = first.toPixelMap()
        val secondPixels = second.toPixelMap()
        for (y in 0 until first.height) {
            for (x in 0 until first.width) {
                if (firstPixels[x, y] != secondPixels[x, y]) return false
            }
        }
        return true
    }
}
