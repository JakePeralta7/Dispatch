package com.dispatch.mobile.core.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import com.dispatch.mobile.core.R
import io.github.jakeperalta7.uicomponents.kit.EcosystemBackButton
import io.github.jakeperalta7.uicomponents.kit.EcosystemContentUnavailable
import io.github.jakeperalta7.uicomponents.kit.EcosystemScaffold
import io.github.jakeperalta7.uicomponents.kit.EcosystemTextButton
import io.github.jakeperalta7.uicomponents.kit.EcosystemTheme
import io.github.jakeperalta7.uicomponents.kit.EcosystemTopAppBar
import io.github.jakeperalta7.uicomponents.kit.EcosystemTopBarTitle

/**
 * An honest, user-facing placeholder for a surface whose behavior lands in a
 * later milestone: what the area is for, a quiet "Coming in M1" note and a way
 * back. No developer phrasing ("not in M0") and no fake data or actions.
 */
@Composable
fun FeatureUnavailable(
    title: String,
    purpose: String,
    icon: ImageVector,
    modifier: Modifier = Modifier,
    onBack: (() -> Unit)? = null,
    onBackToProjects: (() -> Unit)? = null,
    planned: List<String> = emptyList(),
) {
    EcosystemScaffold(
        modifier = modifier,
        topBar = {
            EcosystemTopAppBar(
                title = { EcosystemTopBarTitle(title) },
                navigation = onBack?.let { back ->
                    {
                        EcosystemBackButton(
                            onClick = back,
                            contentDescription = stringResource(R.string.common_back),
                        )
                    }
                },
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState()),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            EcosystemContentUnavailable(
                icon = icon,
                title = title,
                description = purpose,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = EcosystemTheme.spacing.xxxl),
            )
            Surface(
                color = EcosystemTheme.colors.accentContainer,
                contentColor = EcosystemTheme.colors.onAccentContainer,
                shape = EcosystemTheme.shapes.pill,
            ) {
                Text(
                    text = stringResource(R.string.common_coming_m1),
                    style = MaterialTheme.typography.labelMedium,
                    modifier = Modifier.padding(
                        horizontal = EcosystemTheme.spacing.md,
                        vertical = EcosystemTheme.spacing.xs,
                    ),
                )
            }
            if (planned.isNotEmpty()) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(
                            horizontal = EcosystemTheme.spacing.xxxl,
                            vertical = EcosystemTheme.spacing.xl,
                        ),
                    verticalArrangement = Arrangement.spacedBy(EcosystemTheme.spacing.sm),
                ) {
                    planned.forEach { item ->
                        Text(
                            text = "\u2022 $item",
                            style = MaterialTheme.typography.bodySmall,
                            color = EcosystemTheme.colors.textMuted,
                            textAlign = TextAlign.Start,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }
            if (onBackToProjects != null) {
                EcosystemTextButton(
                    text = stringResource(R.string.common_back_to_projects),
                    onClick = onBackToProjects,
                    modifier = Modifier.padding(bottom = EcosystemTheme.spacing.xxl),
                )
            }
        }
    }
}
