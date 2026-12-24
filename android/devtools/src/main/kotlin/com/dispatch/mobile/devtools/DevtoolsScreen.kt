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
import io.github.jakeperalta7.uicomponents.kit.EcosystemTheme
import com.dispatch.mobile.core.R as CoreR
import com.dispatch.mobile.server.ServerVersion
import com.dispatch.mobile.server.debug.DebugEventLog
import io.github.jakeperalta7.uicomponents.kit.EcosystemBackButton
import io.github.jakeperalta7.uicomponents.kit.EcosystemContent
import io.github.jakeperalta7.uicomponents.kit.EcosystemScaffold
import io.github.jakeperalta7.uicomponents.kit.EcosystemTextButton
import io.github.jakeperalta7.uicomponents.kit.EcosystemTopAppBar
import io.github.jakeperalta7.uicomponents.kit.EcosystemTopBarTitle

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
    EcosystemScaffold(
        modifier = modifier,
        topBar = {
            EcosystemTopAppBar(
                title = { EcosystemTopBarTitle(stringResource(R.string.devtools_title)) },
                navigation = { EcosystemBackButton(onClick = onBack, contentDescription = stringResource(CoreR.string.common_back)) },
            )
        },
    ) { padding ->
        EcosystemContent(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm),
        ) {
            Text(
                stringResource(R.string.devtools_section_build),
                style = MaterialTheme.typography.labelSmall,
                color = EcosystemTheme.colors.textFaint,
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
                color = EcosystemTheme.colors.hairline,
                modifier = Modifier.padding(vertical = EcosystemTheme.spacing.sm),
            )
            Text(
                stringResource(R.string.devtools_section_connection),
                style = MaterialTheme.typography.labelSmall,
                color = EcosystemTheme.colors.textFaint,
            )
            if (events.isEmpty()) {
                Text(
                    stringResource(R.string.devtools_connection_empty),
                    style = MaterialTheme.typography.bodySmall,
                    color = EcosystemTheme.colors.textMuted,
                )
            } else {
                events.forEach { event ->
                    Text(
                        text = event,
                        style = EcosystemTheme.typography.monoSmall,
                        color = EcosystemTheme.colors.textMuted,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                EcosystemTextButton(
                    text = stringResource(R.string.devtools_clear),
                    onClick = { DebugEventLog.shared.clear() },
                )
            }
            Text(
                stringResource(R.string.devtools_privacy_note),
                style = MaterialTheme.typography.bodySmall,
                color = EcosystemTheme.colors.textFaint,
                modifier = Modifier.padding(top = EcosystemTheme.spacing.md),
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
            color = EcosystemTheme.colors.textFaint,
        )
        Text(
            value,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurface,
        )
    }
}
