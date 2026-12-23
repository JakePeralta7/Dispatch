package com.dispatch.mobile.core.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.R
import com.dispatch.mobile.core.design.DispatchIcons
import com.dispatch.mobile.core.design.DispatchShapes
import com.dispatch.mobile.core.design.DispatchSpacing
import com.dispatch.mobile.core.design.DispatchTheme
import com.dispatch.mobile.core.design.DispatchTypography
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale

/** The three server status categories, as the API spells them. */
enum class StatusCategory(val wire: String) {
    Todo("todo"),
    InProgress("in_progress"),
    Done("done");

    companion object {
        fun from(raw: String?): StatusCategory = when (raw?.lowercase(Locale.ROOT)) {
            "done", "completed" -> Done
            "in_progress", "doing", "started" -> InProgress
            else -> Todo
        }
    }
}

/** Status as tinted text + icon: never colour alone. */
@Composable
fun StatusChip(
    status: String,
    category: StatusCategory,
    modifier: Modifier = Modifier,
) {
    val colors = DispatchTheme.colors
    val (container, content, icon) = when (category) {
        StatusCategory.Done -> Triple(colors.successContainer, colors.onSuccessContainer, DispatchIcons.CheckCircle)
        StatusCategory.InProgress -> Triple(colors.warningContainer, colors.onWarningContainer, DispatchIcons.Clock)
        StatusCategory.Todo -> Triple(colors.neutralContainer, colors.onNeutralContainer, DispatchIcons.CircleOutline)
    }
    Chip(container = container, content = content, modifier = modifier) {
        Icon(icon, contentDescription = null, modifier = Modifier.size(14.dp))
        Text(status, style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** Priority as flag + label: urgent danger, high amber, medium neutral outline, low muted. */
@Composable
fun PriorityBadge(priority: String, modifier: Modifier = Modifier) {
    val colors = DispatchTheme.colors
    val normalized = priority.lowercase(Locale.ROOT)
    val label = when (normalized) {
        "urgent" -> stringResource(R.string.common_priority_urgent)
        "high" -> stringResource(R.string.common_priority_high)
        "medium" -> stringResource(R.string.common_priority_medium)
        "low" -> stringResource(R.string.common_priority_low)
        else -> stringResource(R.string.common_priority_none)
    }
    val (container, content) = when (normalized) {
        "urgent" -> colors.dangerContainer to colors.onDangerContainer
        "high" -> colors.warningContainer to colors.onWarningContainer
        "medium" -> colors.neutralContainer to colors.onNeutralContainer
        else -> colors.neutralContainer to colors.textFaint
    }
    Chip(container = container, content = content, modifier = modifier) {
        Icon(DispatchIcons.Flag, contentDescription = null, modifier = Modifier.size(14.dp))
        Text(label, style = MaterialTheme.typography.labelMedium)
    }
}

/**
 * Due date as a short human label. Red only when actually overdue; the date is
 * parsed from the API's ISO `YYYY-MM-DD`; [today] is injectable for tests.
 */
@Composable
fun DueLabel(
    dueDate: String?,
    modifier: Modifier = Modifier,
    today: LocalDate = LocalDate.now(),
) {
    val colors = DispatchTheme.colors
    val parsed = remember(dueDate) {
        dueDate?.let { raw -> runCatching { LocalDate.parse(raw.take(10)) }.getOrNull() }
    }
    val (label, color) = when {
        parsed == null -> stringResource(R.string.common_no_due_date) to colors.textFaint
        parsed.isBefore(today) -> {
            val days = ChronoUnit.DAYS.between(parsed, today).toInt()
            pluralStringResource(R.plurals.common_overdue_days, days, days) to colors.onDangerContainer
        }
        parsed == today -> stringResource(R.string.common_due_today) to colors.onWarningContainer
        parsed == today.plusDays(1) -> stringResource(R.string.common_tomorrow) to colors.textMuted
        else -> {
            val pattern = if (ChronoUnit.DAYS.between(today, parsed) <= 7) "EEE" else "MMM d"
            stringResource(
                R.string.common_due_on,
                parsed.format(DateTimeFormatter.ofPattern(pattern, Locale.getDefault())),
            ) to colors.textMuted
        }
    }
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.xs),
        modifier = modifier,
    ) {
        Icon(DispatchIcons.Calendar, contentDescription = null, modifier = Modifier.size(14.dp), tint = color)
        Text(label, style = MaterialTheme.typography.labelMedium, color = color, maxLines = 1)
    }
}

/** A project tag with its server colour (falling back to the neutral tint). */
@Composable
fun TagChip(name: String, color: String?, modifier: Modifier = Modifier) {
    val dot = remember(color) { parseHexColor(color) } ?: DispatchTheme.colors.accent
    Chip(
        container = DispatchTheme.colors.neutralContainer,
        content = DispatchTheme.colors.onNeutralContainer,
        modifier = modifier,
    ) {
        Surface(color = dot, shape = DispatchShapes.dot, modifier = Modifier.size(8.dp)) {}
        Text(name, style = MaterialTheme.typography.labelMedium)
    }
}

/** The mono key badge: `DSP-123` in a tight tinted rectangle. */
@Composable
fun KeyBadge(key: String, modifier: Modifier = Modifier) {
    Surface(
        color = DispatchTheme.colors.surfaceMuted,
        contentColor = DispatchTheme.colors.textMuted,
        shape = DispatchShapes.chip,
        modifier = modifier,
    ) {
        Text(
            text = key,
            style = DispatchTypography.monoSmall,
            maxLines = 1,
            modifier = Modifier.padding(horizontal = DispatchSpacing.xs, vertical = 2.dp),
        )
    }
}

/** Filter pill for status filters; selected reads as filled accent, unselected as outline. */
@Composable
fun FilterPill(
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    FilterChip(
        selected = selected,
        onClick = onClick,
        label = { Text(label, maxLines = 1) },
        shape = DispatchShapes.pill,
        colors = FilterChipDefaults.filterChipColors(
            selectedContainerColor = MaterialTheme.colorScheme.primaryContainer,
            selectedLabelColor = MaterialTheme.colorScheme.onPrimaryContainer,
        ),
        modifier = modifier,
    )
}

@Composable
private fun Chip(
    container: Color,
    content: Color,
    modifier: Modifier = Modifier,
    body: @Composable () -> Unit,
) {
    Surface(color = container, contentColor = content, shape = DispatchShapes.pill, modifier = modifier) {
        Row(
            modifier = Modifier
                .padding(horizontal = DispatchSpacing.sm, vertical = 3.dp)
                .semantics(mergeDescendants = true) { },
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.xs),
        ) {
            body()
        }
    }
}

/** Parses `#rrggbb` / `rrggbb` / `#rgb`; anything else is null. */
fun parseHexColor(raw: String?): Color? {
    val value = raw?.trim()?.removePrefix("#") ?: return null
    val expanded = when (value.length) {
        3 -> value.map { "$it$it" }.joinToString("")
        6 -> value
        else -> return null
    }
    return expanded.toLongOrNull(16)?.let { Color(0xFF000000 or it) }
}
