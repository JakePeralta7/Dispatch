package com.dispatch.mobile

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.jakeperalta7.uicomponents.kit.EcosystemTheme
import com.dispatch.mobile.core.design.DispatchIcons

/**
 * Adaptive navigation around the Navigation3 host: bottom bar on compact and
 * medium windows, a rail from 840 dp. The content keeps its own insets; when a
 * bottom bar is present its navigation-bar inset is consumed so a screen's
 * scaffold does not pad it twice.
 */
@Composable
internal fun AdaptiveShell(
    showNavigation: Boolean,
    selected: TopLevelDestination?,
    onSelect: (TopLevelDestination) -> Unit,
    content: @Composable () -> Unit,
) {
    BoxWithConstraints(modifier = Modifier.fillMaxSize()) {
        val expanded = maxWidth >= EXPANDED_WIDTH
        when {
            showNavigation && expanded -> Row(modifier = Modifier.fillMaxSize()) {
                DispatchNavigationRail(selected = selected, onSelect = onSelect)
                Box(modifier = Modifier.weight(1f)) { content() }
            }
            showNavigation -> Column(modifier = Modifier.fillMaxSize()) {
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .consumeWindowInsets(WindowInsets.navigationBars),
                ) {
                    content()
                }
                DispatchNavigationBar(selected = selected, onSelect = onSelect)
            }
            else -> content()
        }
    }
}

/** The compact/medium navigation bar. */
@Composable
private fun DispatchNavigationBar(
    selected: TopLevelDestination?,
    onSelect: (TopLevelDestination) -> Unit,
) {
    NavigationBar(containerColor = EcosystemTheme.colors.surface) {
        TopLevelDestination.entries.forEach { destination ->
            val label = stringResource(destination.labelRes)
            NavigationBarItem(
                selected = selected == destination,
                onClick = { onSelect(destination) },
                icon = { Icon(destination.icon, contentDescription = null) },
                label = { Text(label) },
            )
        }
    }
}

/** The expanded navigation rail, with a small brand mark above the items. */
@Composable
private fun DispatchNavigationRail(
    selected: TopLevelDestination?,
    onSelect: (TopLevelDestination) -> Unit,
) {
    NavigationRail(
        containerColor = EcosystemTheme.colors.surface,
        header = {
            Surface(
                color = MaterialTheme.colorScheme.primary,
                contentColor = MaterialTheme.colorScheme.onPrimary,
                shape = RoundedCornerShape(10.dp),
                modifier = Modifier
                    .padding(vertical = EcosystemTheme.spacing.md)
                    .size(40.dp),
            ) {
                Box(contentAlignment = Alignment.Center) {
                    Icon(DispatchIcons.Projects, contentDescription = null, modifier = Modifier.size(20.dp))
                }
            }
            Spacer(Modifier.height(EcosystemTheme.spacing.sm))
        },
    ) {
        TopLevelDestination.entries.forEach { destination ->
            val label = stringResource(destination.labelRes)
            NavigationRailItem(
                selected = selected == destination,
                onClick = { onSelect(destination) },
                icon = { Icon(destination.icon, contentDescription = null) },
                label = { Text(label) },
            )
        }
    }
}

/** Material's expanded breakpoint for a navigation rail. */
internal val EXPANDED_WIDTH = 840.dp
