package com.dispatch.mobile.core.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertHeightIsAtLeast
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertWidthIsAtLeast
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.design.DispatchIcons
import com.dispatch.mobile.core.design.DispatchTheme
import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * JVM Robolectric Compose coverage for Dispatch's domain composites: the
 * visible text carries meaning (status/priority/due/tag never rely on colour
 * or an unlabeled icon) and the shared a11y semantics are not duplicated by
 * custom color/font semantics.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], qualifiers = "w360dp-h780dp")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class DispatchDomainUiTest {
    @get:Rule
    val compose = createComposeRule()

    private fun setContent(content: @Composable () -> Unit) {
        compose.setContent {
            DispatchTheme(darkTheme = false, highContrast = false, reduceMotion = true) {
                content()
            }
        }
    }

    @Test
    fun `domain chips and labels expose visible text with decorative icons merged`() {
        setContent {
            Column {
                StatusChip(status = "In progress", category = StatusCategory.InProgress)
                PriorityBadge(priority = "urgent")
                DueLabel(dueDate = "2026-12-20", today = LocalDate.of(2026, 12, 27))
                TagChip(name = "android", color = "#B35309")
            }
        }

        val chip = compose.onNodeWithText("In progress")
        chip.assertIsDisplayed()
        assertEquals(
            listOf("In progress"),
            chip.fetchSemanticsNode().config[SemanticsProperties.Text].map { it.text },
        )
        compose.onAllNodesWithContentDescription("In progress", useUnmergedTree = true).assertCountEquals(0)

        val priority = compose.onNodeWithText("Urgent")
        priority.assertIsDisplayed()
        assertEquals(
            listOf("Urgent"),
            priority.fetchSemanticsNode().config[SemanticsProperties.Text].map { it.text },
        )

        compose.onNodeWithText("Overdue 7 days").assertIsDisplayed()
        compose.onNodeWithText("android").assertIsDisplayed()
    }

    @Test
    fun `status dot is decorative and does not replace the visible label`() {
        setContent {
            Row {
                StatusDot(color = Color.Red)
                androidx.compose.material3.Text("Connected")
            }
        }

        compose.onNodeWithText("Connected").assertIsDisplayed()
        // The dot clears its own semantics, so no extra node exposes its color.
        compose.onAllNodesWithContentDescription("Connected").assertCountEquals(0)
    }

    @Test
    fun `feature unavailable announces title, milestone note, planned items and back action`() {
        var backed = false
        setContent {
            FeatureUnavailable(
                title = "Inbox",
                purpose = "Mentions and approvals arrive in M1.",
                icon = DispatchIcons.Inbox,
                onBack = { backed = true },
                planned = listOf("Filters"),
            )
        }

        // Top bar title and body heading both show the screen name.
        compose.onAllNodesWithText("Inbox").assertCountEquals(2)
        compose.onNodeWithText("Mentions and approvals arrive in M1.").assertIsDisplayed()
        compose.onNodeWithText("Coming in M1").assertIsDisplayed()
        compose.onNodeWithText("\u2022 Filters").assertIsDisplayed()

        val back = compose.onNodeWithContentDescription("Back")
        back.assertHeightIsAtLeast(48.dp)
        back.assertWidthIsAtLeast(48.dp)
        back.performClick()
        assertTrue(backed)
    }
}
