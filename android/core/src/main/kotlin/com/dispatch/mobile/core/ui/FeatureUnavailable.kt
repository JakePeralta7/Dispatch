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
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.R
import com.dispatch.mobile.core.design.DispatchShapes
import com.dispatch.mobile.core.design.DispatchSpacing
import com.dispatch.mobile.core.design.DispatchTheme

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
    DispatchScaffold(
        modifier = modifier,
        topBar = {
            DispatchTopAppBar(
                title = { TopBarTitle(title) },
                navigation = onBack?.let { back -> { DispatchBackButton(back) } },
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
            ContentUnavailable(
                icon = icon,
                title = title,
                description = purpose,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = DispatchSpacing.xxxl),
            )
            Surface(
                color = DispatchTheme.colors.accentContainer,
                contentColor = DispatchTheme.colors.onAccentContainer,
                shape = DispatchShapes.pill,
            ) {
                Text(
                    text = stringResource(R.string.common_coming_m1),
                    style = MaterialTheme.typography.labelMedium,
                    modifier = Modifier.padding(horizontal = DispatchSpacing.md, vertical = DispatchSpacing.xs),
                )
            }
            if (planned.isNotEmpty()) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = DispatchSpacing.xxxl, vertical = DispatchSpacing.xl),
                    verticalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
                ) {
                    planned.forEach { item ->
                        Text(
                            text = "\u2022 $item",
                            style = MaterialTheme.typography.bodySmall,
                            color = DispatchTheme.colors.textMuted,
                            textAlign = TextAlign.Start,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }
            if (onBackToProjects != null) {
                DispatchTextButton(
                    text = stringResource(R.string.common_back_to_projects),
                    onClick = onBackToProjects,
                    modifier = Modifier.padding(bottom = DispatchSpacing.xxl),
                )
            }
        }
    }
}
