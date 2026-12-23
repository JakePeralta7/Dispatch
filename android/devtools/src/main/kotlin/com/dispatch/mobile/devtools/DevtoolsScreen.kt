package com.dispatch.mobile.devtools

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.server.ServerVersion

/**
 * Debug diagnostics for M0: what the app is pointed at and which server
 * version it requires. Shows only the host - never the token or full URL -
 * and offers no actions that could mutate a server.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DevtoolsScreen(
    serverHost: String?,
    appVersion: String,
    onBack: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Scaffold(
        modifier = modifier,
        topBar = {
            TopAppBar(
                title = { Text("Devtools") },
                navigationIcon = { TextButton(onClick = onBack) { Text("Back") } },
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text("Diagnostics", style = MaterialTheme.typography.titleMedium)
            Text("App version: $appVersion")
            Text("Server: ${serverHost ?: "none configured"}")
            Text("Minimum server version: ${ServerVersion.MIN_SERVER_VERSION}")
            Text(
                "Network policy: cleartext HTTP is allowed only for private/lab hosts " +
                    "(RFC1918, CGNAT 100.64/10, ULA/link-local, .local, .ts.net, .internal). " +
                    "Everything else requires HTTPS.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(
                "M1 adds: request timing, last error codes, WS reconnect counters and a " +
                    "redacted connection self-test. No token or task content is ever shown here.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}
