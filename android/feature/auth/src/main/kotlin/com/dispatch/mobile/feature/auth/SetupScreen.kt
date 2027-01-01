package com.dispatch.mobile.feature.auth

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.dispatch.mobile.core.R as CoreR
import com.dispatch.mobile.core.design.DispatchTheme
import io.github.jakeperalta7.uicomponents.kit.EcosystemTheme
import com.dispatch.mobile.core.security.SecureScreen
import com.dispatch.mobile.core.security.TokenFormat
import com.dispatch.mobile.core.security.messageRes
import com.dispatch.mobile.server.ServerVersion
import com.dispatch.mobile.server.net.CleartextPolicy
import com.dispatch.mobile.server.net.ServerUrlResult
import com.dispatch.mobile.server.net.ServerUrls
import io.github.jakeperalta7.uicomponents.kit.EcosystemErrorBanner
import io.github.jakeperalta7.uicomponents.kit.EcosystemIcons
import io.github.jakeperalta7.uicomponents.kit.EcosystemPrimaryButton
import io.github.jakeperalta7.uicomponents.kit.EcosystemScaffold
import io.github.jakeperalta7.uicomponents.kit.EcosystemTextField
import com.dispatch.mobile.core.design.DispatchIcons

/** Android 17 is API 37; the permission constant exists but has no Build.VERSION_CODES name. */
private const val LOCAL_NETWORK_API = 37

/**
 * M0 manual setup: server URL + `dsp_` token. The token is created in the web
 * UI (session-only token management) and pasted here; this screen is secured
 * with FLAG_SECURE while visible. The token value is never echoed, logged or
 * copied anywhere - only its shape is validated.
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
    val context = LocalContext.current
    val focusManager = LocalFocusManager.current
    val urlFocus = remember { FocusRequester() }
    val tokenFocus = remember { FocusRequester() }
    val errorSummary = remember { BringIntoViewRequester() }
    var urlTouched by remember { mutableStateOf(false) }
    var tokenTouched by remember { mutableStateOf(false) }
    val localNetwork = rememberLocalNetworkPermission(context)

    LaunchedEffect(state.error) {
        if (state.error != null) errorSummary.bringIntoView()
    }

    val localUrlError = remember(state.serverUrl) {
        if (state.serverUrl.isBlank()) {
            null
        } else {
            (ServerUrls.parse(state.serverUrl) as? ServerUrlResult.Invalid)?.reason
        }
    }
    val localTokenError = remember(state.token) {
        if (state.token.isBlank()) null else TokenFormat.validationError(state.token)
    }
    val showPermission = !localNetwork.granted && isLocalNetworkTarget(state.serverUrl)

    EcosystemScaffold(
        modifier = modifier,
    ) { padding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .consumeWindowInsets(padding)
                .imePadding(),
            contentAlignment = Alignment.TopCenter,
        ) {
            Column(
                modifier = Modifier
                    .widthIn(max = 560.dp)
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = EcosystemTheme.spacing.xxl, vertical = EcosystemTheme.spacing.xxl),
                verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.lg),
            ) {
                BrandMark()
                Text(
                    stringResource(R.string.setup_title),
                    style = EcosystemTheme.typography.headline,
                )
                Text(
                    stringResource(R.string.setup_description),
                    style = MaterialTheme.typography.bodyMedium,
                    color = EcosystemTheme.colors.textMuted,
                )
                SecureEntryNote()
                EcosystemTextField(
                    value = state.serverUrl,
                    onValueChange = { onAction(SetupAction.ServerUrlChanged(it)) },
                    label = stringResource(R.string.setup_server_url),
                    placeholder = stringResource(R.string.setup_server_url_placeholder),
                    enabled = state.inputsEnabled,
                    isError = state.urlError != null || (urlTouched && localUrlError != null),
                    supportingText = state.urlError
                        ?: (if (urlTouched) localUrlError else null)
                        ?: stringResource(R.string.setup_server_url_helper),
                    leadingIcon = DispatchIcons.Server,
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Uri,
                        imeAction = ImeAction.Next,
                    ),
                    keyboardActions = KeyboardActions(
                        onNext = {
                            urlTouched = true
                            tokenFocus.requestFocus()
                        },
                    ),
                    modifier = Modifier
                        .focusRequester(urlFocus)
                        .onFocusChanged { if (!it.isFocused) urlTouched = true },
                )
                EcosystemTextField(
                    value = state.token,
                    onValueChange = { onAction(SetupAction.TokenChanged(it)) },
                    label = stringResource(R.string.setup_api_token),
                    placeholder = stringResource(R.string.setup_api_token_placeholder),
                    enabled = state.inputsEnabled,
                    isError = state.tokenError != null || (tokenTouched && localTokenError != null),
                    supportingText = state.tokenError?.let { stringResource(it.messageRes()) }
                        ?: (if (tokenTouched) localTokenError?.let { stringResource(it.messageRes()) } else null)
                        ?: stringResource(R.string.setup_api_token_helper),
                    leadingIcon = EcosystemIcons.Key,
                    trailingIcon = {
                        IconButton(
                            onClick = { onAction(SetupAction.ToggleTokenVisibility) },
                            enabled = state.inputsEnabled,
                            modifier = Modifier.size(EcosystemTheme.spacing.touchTarget),
                        ) {
                            Icon(
                                if (state.tokenVisible) EcosystemIcons.VisibilityOff else EcosystemIcons.Visibility,
                                contentDescription = stringResource(
                                    if (state.tokenVisible) CoreR.string.common_hide_token else CoreR.string.common_show_token,
                                ),
                            )
                        }
                    },
                    visualTransformation = if (state.tokenVisible) {
                        VisualTransformation.None
                    } else {
                        PasswordVisualTransformation()
                    },
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Password,
                        imeAction = ImeAction.Done,
                    ),
                    keyboardActions = KeyboardActions(
                        onDone = {
                            tokenTouched = true
                            focusManager.clearFocus()
                            onAction(SetupAction.TestConnection)
                        },
                    ),
                    modifier = Modifier
                        .focusRequester(tokenFocus)
                        .onFocusChanged { if (!it.isFocused) tokenTouched = true },
                )
                if (showPermission) {
                    LocalNetworkCard(
                        denied = localNetwork.denied,
                        onAllow = localNetwork.request,
                    )
                }
                EcosystemPrimaryButton(
                    text = if (state.phase == SetupState.Phase.Testing) {
                        stringResource(R.string.setup_testing)
                    } else {
                        stringResource(R.string.setup_test_connection)
                    },
                    onClick = {
                        urlTouched = true
                        tokenTouched = true
                        focusManager.clearFocus()
                        onAction(SetupAction.TestConnection)
                    },
                    enabled = state.canTest,
                    loading = state.phase == SetupState.Phase.Testing,
                    modifier = Modifier.fillMaxWidth(),
                )
                state.error?.let { failure ->
                    EcosystemErrorBanner(
                        message = when (failure) {
                            is SetupFailure.ServerTooOld -> stringResource(
                                R.string.setup_server_too_old,
                                failure.serverVersion,
                                ServerVersion.MIN_SERVER_VERSION,
                            )
                            is SetupFailure.Message -> failure.text
                            SetupFailure.SaveFailed -> stringResource(R.string.setup_save_failed)
                        },
                        modifier = Modifier.bringIntoViewRequester(errorSummary),
                    )
                }
                SaveSection(state = state, onAction = onAction)
            }
        }
    }
}

/**
 * The tested-identity card and Save button, kept mounted while the save runs.
 * While [SetupState.Phase.Saving] the button shows progress and stays enabled
 * (the button itself ignores taps while loading).
 */
@Composable
private fun SaveSection(state: SetupState, onAction: (SetupAction) -> Unit) {
    if (!state.showsSaveAction) return
    Column(verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.lg)) {
        if (state.identity != null) {
            ConnectedCard(state = state)
        }
        EcosystemPrimaryButton(
            text = if (state.phase == SetupState.Phase.Saving) {
                stringResource(R.string.setup_saving)
            } else {
                stringResource(R.string.setup_save_continue)
            },
            onClick = { onAction(SetupAction.Save) },
            enabled = state.canSave || state.phase == SetupState.Phase.Saving,
            loading = state.phase == SetupState.Phase.Saving,
            modifier = Modifier.fillMaxWidth(),
        )
    }
}

@Composable
private fun BrandMark() {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.md),
    ) {
        Surface(
            color = MaterialTheme.colorScheme.primary,
            contentColor = MaterialTheme.colorScheme.onPrimary,
            shape = RoundedCornerShape(12.dp),
            modifier = Modifier.size(44.dp),
        ) {
            Box(contentAlignment = Alignment.Center) {
                Icon(DispatchIcons.Projects, contentDescription = null, modifier = Modifier.size(22.dp))
            }
        }
        Text(
            stringResource(R.string.setup_brand),
            style = EcosystemTheme.typography.display,
            color = MaterialTheme.colorScheme.onSurface,
        )
    }
}

/** Lock chip + one line: the screen is FLAG_SECURE and the token never leaves memory unsealed. */
@Composable
private fun SecureEntryNote() {
    val colors = EcosystemTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.xs)) {
        Surface(
            color = colors.accentContainer,
            contentColor = colors.onAccentContainer,
            shape = EcosystemTheme.shapes.pill,
        ) {
            Row(
                modifier = Modifier.padding(horizontal = EcosystemTheme.spacing.md, vertical = EcosystemTheme.spacing.xs),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.xs),
            ) {
                Icon(EcosystemIcons.Lock, contentDescription = null, modifier = Modifier.size(14.dp))
                Text(stringResource(CoreR.string.common_secure_entry), style = MaterialTheme.typography.labelMedium)
            }
        }
        Text(
            stringResource(CoreR.string.common_secure_entry_detail),
            style = MaterialTheme.typography.bodySmall,
            color = colors.textMuted,
        )
    }
}

/** The Android 17 local-network permission rationale and request. */
@Composable
private fun LocalNetworkCard(denied: Boolean, onAllow: () -> Unit) {
    val colors = EcosystemTheme.colors
    Surface(
        color = colors.warningContainer,
        contentColor = colors.onWarningContainer,
        shape = EcosystemTheme.shapes.card,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(
            modifier = Modifier.padding(EcosystemTheme.spacing.lg),
            verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm),
            ) {
                Icon(EcosystemIcons.CloudOff, contentDescription = null, modifier = Modifier.size(18.dp))
                Text(
                    stringResource(R.string.setup_local_network_title),
                    style = MaterialTheme.typography.titleSmall,
                )
            }
            Text(
                stringResource(R.string.setup_local_network_body),
                style = MaterialTheme.typography.bodySmall,
            )
            if (denied) {
                Text(
                    stringResource(R.string.setup_local_network_denied),
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            TextButton(
                onClick = onAllow,
                colors = ButtonDefaults.textButtonColors(contentColor = colors.onWarningContainer),
            ) {
                Text(stringResource(R.string.setup_local_network_allow))
            }
        }
    }
}

@Composable
private fun ConnectedCard(state: SetupState) {
    val colors = EcosystemTheme.colors
    Surface(
        color = colors.successContainer,
        contentColor = colors.onSuccessContainer,
        shape = EcosystemTheme.shapes.card,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(
            modifier = Modifier.padding(EcosystemTheme.spacing.lg),
            verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.xs),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm),
            ) {
                Icon(DispatchIcons.CheckCircle, contentDescription = null, modifier = Modifier.size(18.dp))
                Text(
                    stringResource(R.string.setup_connected_title),
                    style = MaterialTheme.typography.titleMedium,
                )
            }
            state.identity?.let { identity ->
                Text(identity.displayName, style = MaterialTheme.typography.bodyLarge)
                Text(
                    stringResource(R.string.setup_username, identity.username) +
                        if (identity.isInstanceAdmin) {
                            " \u00b7 " + stringResource(R.string.setup_connected_admin)
                        } else {
                            ""
                        },
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            state.serverVersion?.let { version ->
                Text(
                    stringResource(R.string.setup_server_version, version),
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            Text(
                stringResource(R.string.setup_scopes_note),
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

private class LocalNetworkPermissionState(
    val granted: Boolean,
    val denied: Boolean,
    val request: () -> Unit,
)

/**
 * Reads and requests ACCESS_LOCAL_NETWORK on Android 17+. Below API 37 the
 * permission does not exist and access is always considered granted.
 */
@Composable
private fun rememberLocalNetworkPermission(context: Context): LocalNetworkPermissionState {
    var granted by remember(context) { mutableStateOf(hasLocalNetworkPermission(context)) }
    var denied by remember(context) { mutableStateOf(false) }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { result ->
        granted = result
        denied = !result
    }
    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner, context) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                granted = hasLocalNetworkPermission(context)
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }
    return LocalNetworkPermissionState(granted, denied) { launcher.launch(localNetworkPermission) }
}

// A compile-time String constant, safe on every API level. Lint flags the field
// as API 37 because it cannot see that the value is inlined; the runtime use is
// guarded by LOCAL_NETWORK_API.
@SuppressLint("InlinedApi")
private val localNetworkPermission: String = Manifest.permission.ACCESS_LOCAL_NETWORK
private fun hasLocalNetworkPermission(context: Context): Boolean =
    Build.VERSION.SDK_INT < LOCAL_NETWORK_API ||
        ContextCompat.checkSelfPermission(context, localNetworkPermission) == PackageManager.PERMISSION_GRANTED

/**
 * True when the typed URL points at a private/LAN host that is not loopback.
 * Loopback (adb reverse) never needs the local-network permission.
 */
internal fun isLocalNetworkTarget(urlText: String): Boolean {
    val host = (ServerUrls.parse(urlText.trim()) as? ServerUrlResult.Valid)?.url?.host ?: return false
    val loopback = host == "localhost" ||
        host.endsWith(".localhost") ||
        host == "::1" ||
        host.startsWith("127.")
    return !loopback && CleartextPolicy.isPrivateHost(host)
}

@Preview(name = "Connected card dark", showBackground = true, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Preview(name = "Connected card light", showBackground = true)
@Composable
private fun ConnectedCardPreview() {
    DispatchTheme {
        Surface(color = MaterialTheme.colorScheme.background) {
            Column(Modifier.padding(EcosystemTheme.spacing.xxl)) {
                ConnectedCard(
                    SetupState(
                        phase = SetupState.Phase.Tested,
                        identity = Identity("Ada Lovelace", "ada", isInstanceAdmin = true),
                        serverVersion = "0.1.0",
                    ),
                )
            }
        }
    }
}

@Preview(name = "Saving progress", showBackground = true)
@Composable
private fun SaveSectionSavingPreview() {
    DispatchTheme {
        Surface(color = MaterialTheme.colorScheme.background) {
            Column(Modifier.padding(EcosystemTheme.spacing.xxl)) {
                SaveSection(
                    state = SetupState(
                        phase = SetupState.Phase.Saving,
                        identity = Identity("Ada Lovelace", "ada", isInstanceAdmin = false),
                        serverVersion = "0.1.0",
                        tested = TestedCredentials("http://10.0.2.2:8888", "dsp_faketoken123456"),
                    ),
                    onAction = {},
                )
            }
        }
    }
}
