package com.dispatch.mobile.feature.settings

import android.content.res.Configuration
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.design.DispatchTheme
import io.github.jakeperalta7.uicomponents.kit.EcosystemTheme
import com.dispatch.mobile.server.ServerVersion
import io.github.jakeperalta7.uicomponents.kit.EcosystemGroupedSection
import io.github.jakeperalta7.uicomponents.kit.EcosystemIcons
import io.github.jakeperalta7.uicomponents.kit.EcosystemScaffold
import io.github.jakeperalta7.uicomponents.kit.EcosystemSettingsRow
import io.github.jakeperalta7.uicomponents.kit.EcosystemTopAppBar
import io.github.jakeperalta7.uicomponents.kit.EcosystemTopBarTitle
import com.dispatch.mobile.core.design.DispatchIcons

/**
 * The real Settings tab: server identity, app/build facts, sign out (the only
 * place it lives), debug-only diagnostics and the system surface. Grouped rows
 * on hairline cards, no placeholder copy.
 */
@Composable
fun SettingsScreen(
    serverHost: String,
    appVersion: String,
    showDevtools: Boolean,
    onOpenDevtools: () -> Unit,
    onOpenSystem: () -> Unit,
    onSignOut: () -> Unit,
    modifier: Modifier = Modifier,
) {
    var confirmSignOut by remember { mutableStateOf(false) }
    EcosystemScaffold(
        modifier = modifier,
        topBar = { EcosystemTopAppBar(title = { EcosystemTopBarTitle(stringResource(R.string.settings_title)) }) },
    ) { padding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
            contentAlignment = Alignment.TopCenter,
        ) {
            Column(
                modifier = Modifier
                    .widthIn(max = EcosystemTheme.spacing.contentMaxWidth)
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState())
                    .padding(vertical = EcosystemTheme.spacing.sm),
                verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.xl),
            ) {
                EcosystemGroupedSection(title = stringResource(R.string.settings_section_server).uppercase()) {
                    EcosystemSettingsRow(
                        icon = DispatchIcons.Server,
                        title = stringResource(R.string.settings_server_host),
                        value = serverHost.ifBlank { stringResource(R.string.settings_server_none) },
                        showDivider = false,
                    )
                }
                EcosystemGroupedSection(title = stringResource(R.string.settings_section_app).uppercase()) {
                    EcosystemSettingsRow(
                        icon = EcosystemIcons.Info,
                        title = stringResource(R.string.settings_app_version),
                        value = appVersion,
                    )
                    EcosystemSettingsRow(
                        icon = DispatchIcons.Server,
                        title = stringResource(R.string.settings_min_server_version),
                        value = ServerVersion.MIN_SERVER_VERSION,
                        showDivider = false,
                    )
                }
                EcosystemGroupedSection(title = stringResource(R.string.settings_section_session).uppercase()) {
                    EcosystemSettingsRow(
                        icon = DispatchIcons.SignOut,
                        title = stringResource(R.string.settings_sign_out),
                        destructive = true,
                        onClick = { confirmSignOut = true },
                        onClickLabel = stringResource(R.string.settings_sign_out_action),
                        showDivider = false,
                    )
                }
                if (showDevtools) {
                    EcosystemGroupedSection(title = stringResource(R.string.settings_section_diagnostics).uppercase()) {
                        EcosystemSettingsRow(
                            icon = EcosystemIcons.Key,
                            title = stringResource(R.string.settings_devtools),
                            value = stringResource(R.string.settings_devtools_detail),
                            onClick = onOpenDevtools,
                            showDivider = false,
                        )
                    }
                }
                EcosystemGroupedSection(title = stringResource(R.string.settings_section_system).uppercase()) {
                    EcosystemSettingsRow(
                        icon = EcosystemIcons.Info,
                        title = stringResource(R.string.settings_system),
                        value = stringResource(R.string.settings_system_detail),
                        onClick = onOpenSystem,
                        showDivider = false,
                    )
                }
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = EcosystemTheme.spacing.screenInset, vertical = EcosystemTheme.spacing.sm),
                    verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.xs),
                ) {
                    Text(
                        stringResource(R.string.settings_about_title),
                        style = MaterialTheme.typography.labelLarge,
                    )
                    Text(
                        stringResource(R.string.settings_about_body),
                        style = MaterialTheme.typography.bodySmall,
                        color = EcosystemTheme.colors.textFaint,
                    )
                    Text(
                        stringResource(R.string.settings_about_version, appVersion),
                        style = EcosystemTheme.typography.monoSmall,
                        color = EcosystemTheme.colors.textFaint,
                    )
                }
            }
        }
    }
    if (confirmSignOut) {
        AlertDialog(
            onDismissRequest = { confirmSignOut = false },
            title = { Text(stringResource(R.string.settings_sign_out_title)) },
            text = { Text(stringResource(R.string.settings_sign_out_body)) },
            confirmButton = {
                TextButton(
                    onClick = {
                        confirmSignOut = false
                        onSignOut()
                    },
                ) {
                    Text(
                        stringResource(R.string.settings_sign_out_confirm),
                        color = MaterialTheme.colorScheme.error,
                    )
                }
            },
            dismissButton = {
                TextButton(onClick = { confirmSignOut = false }) {
                    Text(stringResource(com.dispatch.mobile.core.R.string.common_cancel))
                }
            },
        )
    }
}

@Preview(name = "Dark", showBackground = true, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Preview(name = "Light", showBackground = true)
@Composable
private fun SettingsScreenPreview() {
    DispatchTheme {
        SettingsScreen(
            serverHost = "10.0.2.2",
            appVersion = "0.1.0",
            showDevtools = true,
            onOpenDevtools = {},
            onOpenSystem = {},
            onSignOut = {},
        )
    }
}
