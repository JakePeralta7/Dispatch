package com.dispatch.mobile.feature.auth

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.dispatch.mobile.core.security.SecureScreen

/**
 * M0 manual setup: server URL + `dsp_` token. The token is created in the web
 * UI (session-only token management) and pasted here; this screen is secured
 * with FLAG_SECURE while visible.
 */
@Composable
fun SetupRoute(
    gateway: SetupGateway,
    onSaved: () -> Unit,
    viewModel: SetupViewModel = viewModel(
        factory = viewModelFactory { initializer { SetupViewModel(gateway) } },
    ),
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    LaunchedEffect(state.saved) {
        if (state.saved) onSaved()
    }
    SetupScreen(state = state, onAction = viewModel::onAction)
}

@Composable
fun SetupScreen(
    state: SetupState,
    onAction: (SetupAction) -> Unit,
    modifier: Modifier = Modifier,
) {
    SecureScreen()
    Scaffold(modifier = modifier) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState())
                .padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Text("Connect to Dispatch", style = MaterialTheme.typography.headlineMedium)
            Text(
                "Self-hosted Dispatch server. Create an API token in the web app under " +
                    "Settings \u2192 API tokens, then paste it here. The token is stored " +
                    "sealed by Android Keystore and is never logged.",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            OutlinedTextField(
                value = state.serverUrl,
                onValueChange = { onAction(SetupAction.ServerUrlChanged(it)) },
                label = { Text("Server URL") },
                placeholder = { Text("https://dispatch.example.com") },
                singleLine = true,
                enabled = state.inputsEnabled,
                isError = state.urlError != null,
                supportingText = state.urlError?.let { error -> { Text(error) } },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = state.token,
                onValueChange = { onAction(SetupAction.TokenChanged(it)) },
                label = { Text("API token") },
                placeholder = { Text("dsp_\u2026") },
                singleLine = true,
                enabled = state.inputsEnabled,
                isError = state.tokenError != null,
                supportingText = state.tokenError?.let { error -> { Text(error) } },
                visualTransformation = if (state.tokenVisible) {
                    VisualTransformation.None
                } else {
                    PasswordVisualTransformation()
                },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                trailingIcon = {
                    TextButton(
                        onClick = { onAction(SetupAction.ToggleTokenVisibility) },
                        enabled = state.inputsEnabled,
                    ) {
                        Text(if (state.tokenVisible) "Hide" else "Show")
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            )
            Row(
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Button(
                    onClick = { onAction(SetupAction.TestConnection) },
                    enabled = state.canTest,
                ) {
                    if (state.phase == SetupState.Phase.Testing) {
                        CircularProgressIndicator(
                            modifier = Modifier.padding(end = 8.dp),
                            strokeWidth = 2.dp,
                        )
                        Text("Testing\u2026")
                    } else {
                        Text("Test connection")
                    }
                }
            }
            state.error?.let { message ->
                Text(message, color = MaterialTheme.colorScheme.error)
            }
            if (state.phase == SetupState.Phase.Tested) {
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(
                        modifier = Modifier.padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Text("Connected", style = MaterialTheme.typography.titleMedium)
                        state.identity?.let { identity ->
                            Text(identity.displayName, style = MaterialTheme.typography.bodyLarge)
                            Text(
                                "@${identity.username}" +
                                    if (identity.isInstanceAdmin) " \u00b7 instance admin" else "",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        state.serverVersion?.let { version ->
                            Text(
                                "Server version $version",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Text(
                            "Token scopes are not exposed by /auth/me in M0; " +
                                "the web token page lists them.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                Button(
                    onClick = { onAction(SetupAction.Save) },
                    enabled = state.canSave,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text("Save and continue")
                }
            }
        }
    }
}
