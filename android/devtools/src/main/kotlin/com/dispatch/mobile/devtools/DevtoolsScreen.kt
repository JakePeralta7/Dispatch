package com.dispatch.mobile.devtools

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.dispatch.mobile.core.design.DispatchSpacing
import com.dispatch.mobile.core.design.DispatchTheme
import com.dispatch.mobile.core.design.DispatchTypography
import com.dispatch.mobile.core.ui.CenteredContent
import com.dispatch.mobile.core.ui.DispatchBackButton
import com.dispatch.mobile.core.ui.DispatchScaffold
import com.dispatch.mobile.core.ui.DispatchTextButton
import com.dispatch.mobile.core.ui.DispatchTopAppBar
import com.dispatch.mobile.core.ui.TopBarTitle
import com.dispatch.mobile.server.ServerVersion
import com.dispatch.mobile.server.debug.DebugEventLog

/**
 * Debug diagnostics: what the app is pointed at, which server version it
 * requires and the last safe realtime events. Shows only the host - never the
 * token or full URL - and offers no action that could mutate a server.
 */
@Composable
fun DevtoolsScreen(
    serverHost: String?,
    appVersion: String,
    onBack: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val events by DebugEventLog.shared.events.collectAsStateWithLifecycle()
    DispatchScaffold(
        modifier = modifier,
        topBar = {
            DispatchTopAppBar(
                title = { TopBarTitle(stringResource(R.string.devtools_title)) },
                navigation = { DispatchBackButton(onBack) },
            )
        },
    ) { padding ->
        CenteredContent(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
        ) {
            Text(
                stringResource(R.string.devtools_section_build),
                style = MaterialTheme.typography.labelSmall,
                color = DispatchTheme.colors.textFaint,
            )
            DiagnosticLine(stringResource(R.string.devtools_app_version), appVersion)
            DiagnosticLine(stringResource(R.string.devtools_min_server), ServerVersion.MIN_SERVER_VERSION)
            DiagnosticLine(
                stringResource(R.string.devtools_server),
                serverHost ?: stringResource(R.string.devtools_server_none),
            )
            DiagnosticLine(
                stringResource(R.string.devtools_network_policy),
                stringResource(R.string.devtools_network_policy_value),
            )
            HorizontalDivider(
                color = DispatchTheme.colors.hairline,
                modifier = Modifier.padding(vertical = DispatchSpacing.sm),
            )
            Text(
                stringResource(R.string.devtools_section_connection),
                style = MaterialTheme.typography.labelSmall,
                color = DispatchTheme.colors.textFaint,
            )
            if (events.isEmpty()) {
                Text(
                    stringResource(R.string.devtools_connection_empty),
                    style = MaterialTheme.typography.bodySmall,
                    color = DispatchTheme.colors.textMuted,
                )
            } else {
                events.forEach { event ->
                    Text(
                        text = event,
                        style = DispatchTypography.monoSmall,
                        color = DispatchTheme.colors.textMuted,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                DispatchTextButton(
                    text = stringResource(R.string.devtools_clear),
                    onClick = { DebugEventLog.shared.clear() },
                )
            }
            Text(
                stringResource(R.string.devtools_privacy_note),
                style = MaterialTheme.typography.bodySmall,
                color = DispatchTheme.colors.textFaint,
                modifier = Modifier.padding(top = DispatchSpacing.md),
            )
        }
    }
}

@Composable
private fun DiagnosticLine(label: String, value: String) {
    Column(modifier = Modifier.fillMaxWidth()) {
        Text(
            label,
            style = MaterialTheme.typography.labelMedium,
            color = DispatchTheme.colors.textFaint,
        )
        Text(
            value,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurface,
        )
    }
}
