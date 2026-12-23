package com.dispatch.mobile.core.ui

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.R
import com.dispatch.mobile.core.design.DispatchIcons
import com.dispatch.mobile.core.design.DispatchShapes
import com.dispatch.mobile.core.design.DispatchSpacing
import com.dispatch.mobile.core.design.DispatchTheme
import com.dispatch.mobile.core.design.LocalReduceMotion

/**
 * Centred progress with exactly one spoken announcement (the label), not a
 * second stop for the spinner or its text.
 */
@Composable
fun LoadingState(modifier: Modifier = Modifier, label: String? = null) {
    val text = label ?: stringResource(R.string.common_loading_content)
    Box(
        modifier = modifier
            .fillMaxSize()
            .clearAndSetSemantics { contentDescription = text },
        contentAlignment = Alignment.Center,
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(DispatchSpacing.md),
        ) {
            CircularProgressIndicator()
            Text(text, style = MaterialTheme.typography.bodyMedium)
        }
    }
}

/**
 * A pane with nothing to show: a large quiet glyph, a title, one sentence and
 * an optional action. Wrap it with `Modifier.fillMaxSize()` when it owns the
 * whole pane.
 */
@Composable
fun ContentUnavailable(
    icon: ImageVector,
    title: String,
    description: String,
    modifier: Modifier = Modifier,
    actionLabel: String? = null,
    onAction: (() -> Unit)? = null,
) {
    Column(
        modifier = modifier.padding(DispatchSpacing.xxxl),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Surface(
            color = DispatchTheme.colors.surfaceMuted,
            contentColor = DispatchTheme.colors.textMuted,
            shape = CircleShape,
            modifier = Modifier.size(64.dp),
        ) {
            Box(contentAlignment = Alignment.Center) {
                Icon(icon, contentDescription = null, modifier = Modifier.size(28.dp))
            }
        }
        Text(
            text = title,
            style = MaterialTheme.typography.titleLarge,
            color = MaterialTheme.colorScheme.onSurface,
            textAlign = TextAlign.Center,
            modifier = Modifier.padding(top = DispatchSpacing.lg),
        )
        Text(
            text = description,
            style = MaterialTheme.typography.bodyMedium,
            color = DispatchTheme.colors.textMuted,
            textAlign = TextAlign.Center,
            modifier = Modifier.padding(top = DispatchSpacing.sm),
        )
        if (actionLabel != null && onAction != null) {
            DispatchSecondaryButton(
                text = actionLabel,
                onClick = onAction,
                modifier = Modifier.padding(top = DispatchSpacing.xl),
            )
        }
    }
}

/** Empty pane: the quiet folder state. */
@Composable
fun EmptyState(
    title: String,
    detail: String,
    modifier: Modifier = Modifier,
    actionLabel: String? = null,
    onAction: (() -> Unit)? = null,
) {
    ContentUnavailable(
        icon = DispatchIcons.Folder,
        title = title,
        description = detail,
        modifier = modifier.fillMaxSize(),
        actionLabel = actionLabel,
        onAction = onAction,
    )
}

/** Failed pane with a retry action. */
@Composable
fun ErrorState(
    message: String,
    modifier: Modifier = Modifier,
    onRetry: (() -> Unit)? = null,
) {
    ContentUnavailable(
        icon = DispatchIcons.ErrorCircle,
        title = stringResource(R.string.common_something_went_wrong),
        description = message,
        modifier = modifier.fillMaxSize(),
        actionLabel = if (onRetry != null) stringResource(R.string.common_retry) else null,
        onAction = onRetry,
    )
}

/**
 * Inline failure that keeps the loaded content visible. Announced assertively
 * so a failed refresh is not silent.
 */
@Composable
fun ErrorBanner(
    message: String,
    modifier: Modifier = Modifier,
    onRetry: (() -> Unit)? = null,
) {
    val colors = DispatchTheme.colors
    Surface(
        color = colors.dangerContainer,
        contentColor = colors.onDangerContainer,
        shape = DispatchShapes.card,
        modifier = modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier.padding(start = DispatchSpacing.md, end = DispatchSpacing.xs, top = DispatchSpacing.xs, bottom = DispatchSpacing.xs),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
        ) {
            Icon(DispatchIcons.ErrorCircle, contentDescription = null, modifier = Modifier.size(18.dp))
            Text(
                text = message,
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier
                    .weight(1f)
                    // The live region belongs to the node that carries the
                    // text; an unmerged Surface would announce nothing.
                    .semantics { liveRegion = LiveRegionMode.Assertive },
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
            )
            if (onRetry != null) {
                TextButton(onClick = onRetry) {
                    Text(stringResource(R.string.common_retry), style = MaterialTheme.typography.labelLarge)
                }
            }
        }
    }
}

/** A thin connection notice, shown only when the live channel is down. */
@Composable
fun OfflineBanner(text: String, modifier: Modifier = Modifier) {
    val colors = DispatchTheme.colors
    Surface(
        color = colors.warningContainer,
        contentColor = colors.onWarningContainer,
        modifier = modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = DispatchSpacing.screenInset, vertical = DispatchSpacing.xs),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
        ) {
            Icon(DispatchIcons.Offline, contentDescription = null, modifier = Modifier.size(16.dp))
            Text(text, style = MaterialTheme.typography.labelMedium)
        }
    }
}

/**
 * Placeholder rows while a list loads: a pulse (disabled under reduce motion)
 * and one "Loading" announcement for the whole block.
 */
@Composable
fun SkeletonList(modifier: Modifier = Modifier, rows: Int = 6) {
    val reduceMotion = LocalReduceMotion.current
    // Infinite decoration is the one animation the platform's animator scale
    // does not stop, so it is skipped entirely under reduce motion.
    val alpha = if (reduceMotion) {
        0.5f
    } else {
        val transition = rememberInfiniteTransition(label = "skeleton")
        val pulsing by transition.animateFloat(
            initialValue = 0.35f,
            targetValue = 0.75f,
            animationSpec = infiniteRepeatable(tween(durationMillis = 900), RepeatMode.Reverse),
            label = "skeleton-alpha",
        )
        pulsing
    }
    val label = stringResource(R.string.common_loading_content)
    Column(
        modifier = modifier
            .fillMaxWidth()
            .clearAndSetSemantics { contentDescription = label },
    ) {
        repeat(rows) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(64.dp)
                    .padding(horizontal = DispatchSpacing.screenInset),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.md),
            ) {
                Box(
                    Modifier
                        .size(28.dp)
                        .background(DispatchTheme.colors.surfaceMuted.copy(alpha = alpha), CircleShape),
                )
                Column(
                    modifier = Modifier.weight(1f),
                    verticalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
                ) {
                    Box(
                        Modifier
                            .fillMaxWidth(0.62f)
                            .height(12.dp)
                            .background(DispatchTheme.colors.surfaceMuted.copy(alpha = alpha), RoundedCornerShape(4.dp)),
                    )
                    Box(
                        Modifier
                            .fillMaxWidth(0.38f)
                            .height(10.dp)
                            .background(DispatchTheme.colors.surfaceMuted.copy(alpha = alpha), RoundedCornerShape(4.dp)),
                    )
                }
            }
            HorizontalDivider(color = DispatchTheme.colors.hairline)
        }
    }
}

/** A small circular status dot; always paired with a text label by callers. */
@Composable
fun StatusDot(color: androidx.compose.ui.graphics.Color, modifier: Modifier = Modifier) {
    Box(
        modifier = modifier
            .size(8.dp)
            .background(color, CircleShape)
            .clearAndSetSemantics {},
    )
}

/** A hairline-separated key/value strip used in Devtools and success cards. */
@Composable
fun DiagnosticRow(label: String, value: String, modifier: Modifier = Modifier) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .padding(vertical = DispatchSpacing.sm),
        horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.md),
        verticalAlignment = Alignment.Top,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.labelMedium,
            color = DispatchTheme.colors.textFaint,
            modifier = Modifier.width(120.dp),
        )
        Text(
            text = value,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurface,
            modifier = Modifier.weight(1f),
        )
    }
}
