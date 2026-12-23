package com.dispatch.mobile.core.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.design.DispatchShapes
import com.dispatch.mobile.core.design.DispatchSpacing
import com.dispatch.mobile.core.design.DispatchTheme
import com.dispatch.mobile.core.design.DispatchTypography

/**
 * The shared list row: optional leading slot, a title and subtitle, optional
 * trailing slot and a hairline divider. When clickable it is one merged
 * button node with a spoken action label.
 */
@Composable
fun ListRow(
    title: String,
    modifier: Modifier = Modifier,
    subtitle: String? = null,
    leading: (@Composable () -> Unit)? = null,
    trailing: (@Composable () -> Unit)? = null,
    onClick: (() -> Unit)? = null,
    onClickLabel: String? = null,
    minHeight: androidx.compose.ui.unit.Dp = DispatchSpacing.rowMinHeight,
    showDivider: Boolean = true,
    titleColor: Color = MaterialTheme.colorScheme.onSurface,
    titleMaxLines: Int = 1,
) {
    Column(modifier = modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .then(
                    if (onClick != null) {
                        Modifier.clickable(
                            onClickLabel = onClickLabel,
                            role = Role.Button,
                            onClick = onClick,
                        )
                    } else {
                        Modifier
                    },
                )
                .heightIn(min = minHeight)
                .padding(horizontal = DispatchSpacing.screenInset, vertical = DispatchSpacing.sm),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.md),
        ) {
            leading?.invoke()
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = title,
                    style = MaterialTheme.typography.titleSmall,
                    color = titleColor,
                    maxLines = titleMaxLines,
                    overflow = TextOverflow.Ellipsis,
                )
                if (subtitle != null) {
                    Text(
                        text = subtitle,
                        style = MaterialTheme.typography.bodySmall,
                        color = DispatchTheme.colors.textFaint,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            trailing?.invoke()
        }
        if (showDivider) {
            HorizontalDivider(color = DispatchTheme.colors.hairline)
        }
    }
}

/** Uppercase section label, optionally with a mono count. */
@Composable
fun SectionHeader(
    title: String,
    modifier: Modifier = Modifier,
    count: Int? = null,
    trailing: (@Composable () -> Unit)? = null,
) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .padding(horizontal = DispatchSpacing.screenInset, vertical = DispatchSpacing.sm),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.sm),
    ) {
        Text(
            text = title.uppercase(),
            style = MaterialTheme.typography.labelSmall,
            color = DispatchTheme.colors.textFaint,
            modifier = Modifier
                .weight(1f)
                .semantics { heading() },
        )
        if (count != null) {
            Text(
                text = count.toString(),
                style = DispatchTypography.monoSmall,
                color = DispatchTheme.colors.textFaint,
            )
        }
        trailing?.invoke()
    }
}

/** A grouped settings section: a titled, hairline-bordered card of rows. */
@Composable
fun GroupedSection(
    title: String,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    Column(modifier = modifier.fillMaxWidth()) {
        SectionHeader(title)
        Surface(
            color = DispatchTheme.colors.surface,
            shape = DispatchShapes.card,
            border = androidx.compose.foundation.BorderStroke(1.dp, DispatchTheme.colors.hairline),
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = DispatchSpacing.screenInset),
        ) {
            Column { content() }
        }
    }
}

/** A settings row with a leading icon, label, optional value and chevron. */
@Composable
fun SettingsRow(
    icon: ImageVector,
    title: String,
    modifier: Modifier = Modifier,
    value: String? = null,
    onClick: (() -> Unit)? = null,
    onClickLabel: String? = null,
    destructive: Boolean = false,
    showDivider: Boolean = true,
) {
    val colors = DispatchTheme.colors
    val contentColor = if (destructive) colors.danger else MaterialTheme.colorScheme.onSurface
    ListRow(
        title = title,
        modifier = modifier,
        subtitle = value,
        leading = {
            Icon(
                icon,
                contentDescription = null,
                modifier = Modifier.size(20.dp),
                tint = if (destructive) colors.danger else colors.textMuted,
            )
        },
        trailing = if (onClick != null && !destructive) {
            {
                Icon(
                    com.dispatch.mobile.core.design.DispatchIcons.ChevronRight,
                    contentDescription = null,
                    modifier = Modifier.size(18.dp),
                    tint = colors.textFaint,
                )
            }
        } else {
            null
        },
        onClick = onClick,
        onClickLabel = onClickLabel,
        minHeight = 56.dp,
        showDivider = showDivider,
        titleColor = contentColor,
    )
}

/**
 * One aligned label/value pair for the task detail property grid. The label
 * column is fixed so values line up; the value can be a chip or plain text.
 */
@Composable
fun PropertyRow(
    label: String,
    modifier: Modifier = Modifier,
    labelWidth: androidx.compose.ui.unit.Dp = 104.dp,
    value: @Composable () -> Unit,
) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .heightIn(min = DispatchSpacing.rowMinHeight),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(modifier = Modifier.width(labelWidth)) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelMedium,
                color = DispatchTheme.colors.textFaint,
            )
        }
        Box(modifier = Modifier.weight(1f)) { value() }
    }
}
