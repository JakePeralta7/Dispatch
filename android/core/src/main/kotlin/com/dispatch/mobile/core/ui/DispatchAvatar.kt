package com.dispatch.mobile.core.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.design.DispatchTheme

/** Up to two initials from a display name or username. */
fun initialsOf(name: String?): String {
    val words = name?.trim()?.split(Regex("\\s+"))?.filter { it.isNotEmpty() }.orEmpty()
    if (words.isEmpty()) return "?"
    return words.take(2).map { it.first().uppercaseChar() }.joinToString("")
}

/**
 * A deterministic initials avatar. Decorative: it clears its own semantics so a
 * surrounding row announces the assignee once, not twice.
 */
@Composable
fun Avatar(
    name: String?,
    modifier: Modifier = Modifier,
    size: Dp = 32.dp,
    contentDescription: String? = null,
) {
    val colors = DispatchTheme.colors
    val palette = listOf(
        colors.accentContainer to colors.onAccentContainer,
        colors.neutralContainer to colors.onNeutralContainer,
        colors.successContainer to colors.onSuccessContainer,
        colors.warningContainer to colors.onWarningContainer,
    )
    val (container, content) = if (name.isNullOrBlank()) {
        colors.neutralContainer to colors.textFaint
    } else {
        palette[(name.hashCode() and Int.MAX_VALUE) % palette.size]
    }
    val semantics = if (contentDescription != null) {
        Modifier.semantics { this.contentDescription = contentDescription }
    } else {
        Modifier.clearAndSetSemantics {}
    }
    Surface(
        color = container,
        contentColor = content,
        shape = CircleShape,
        modifier = modifier
            .size(size)
            .then(semantics),
    ) {
        Box(contentAlignment = Alignment.Center) {
            Text(
                text = if (name.isNullOrBlank()) "\u2013" else initialsOf(name),
                style = MaterialTheme.typography.labelMedium,
                fontWeight = FontWeight.SemiBold,
            )
        }
    }
}
