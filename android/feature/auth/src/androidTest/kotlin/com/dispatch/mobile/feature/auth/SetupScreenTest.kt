package com.dispatch.mobile.feature.auth

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.dispatch.mobile.core.design.DispatchTheme
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Setup is FLAG_SECURE (no screenshots), so its semantics are asserted here on
 * an emulator instead. The token is a fake; the real value is never rendered.
 */
@RunWith(AndroidJUnit4::class)
class SetupScreenTest {
    @get:Rule
    val compose = createComposeRule()

    private val token = "dsp_faketoken123456"

    @Test
    fun idleFormShowsGuidedFields() {
        compose.setContent {
            DispatchTheme {
                SetupScreen(
                    state = SetupState(serverUrl = "http://10.0.2.2:8888", token = token),
                    onAction = {},
                )
            }
        }
        compose.onNodeWithText("Connect to your server").assertIsDisplayed()
        compose.onNodeWithText("Server URL").assertIsDisplayed()
        compose.onNodeWithText("API token").assertIsDisplayed()
        compose.onNodeWithText("Test connection").assertIsDisplayed()
        compose.onNodeWithText("Secure entry").assertIsDisplayed()
    }

    @Test
    fun testedStateShowsIdentityVersionAndSave() {
        val state = SetupState(
            serverUrl = "http://10.0.2.2:8888",
            token = token,
            phase = SetupState.Phase.Tested,
            tested = TestedCredentials("http://10.0.2.2:8888", token),
            serverVersion = "0.1.0",
            identity = Identity("Ada Lovelace", "ada", isInstanceAdmin = false),
        )
        compose.setContent {
            DispatchTheme {
                SetupScreen(state = state, onAction = {})
            }
        }
        compose.onNodeWithText("Connected").assertIsDisplayed()
        compose.onNodeWithText("Ada Lovelace").assertIsDisplayed()
        compose.onNodeWithText("Server version 0.1.0").assertIsDisplayed()
        compose.onNodeWithText("Save and continue").assertIsDisplayed()
    }

    @Test
    fun failureShowsInlineError() {
        val message = "Could not reach the server. Check the URL and network."
        compose.setContent {
            DispatchTheme {
                SetupScreen(
                    state = SetupState(
                        serverUrl = "http://10.0.2.2:8888",
                        token = token,
                        error = SetupFailure.Message(message),
                    ),
                    onAction = {},
                )
            }
        }
        compose.onNodeWithText(message).assertIsDisplayed()
    }
}
