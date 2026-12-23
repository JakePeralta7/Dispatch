package com.dispatch.mobile.feature.tasks

import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.design.DispatchIcons
import com.dispatch.mobile.core.design.DispatchTheme
import com.dispatch.mobile.core.ui.StatusCategory

/** The leading status glyph, always paired with the status chip's text. */
@Composable
fun StatusGlyph(category: StatusCategory, modifier: Modifier = Modifier) {
    val colors = DispatchTheme.colors
    val (icon, tint) = when (category) {
        StatusCategory.Done -> DispatchIcons.CheckCircle to colors.onSuccessContainer
        StatusCategory.InProgress -> DispatchIcons.Clock to colors.onWarningContainer
        StatusCategory.Todo -> DispatchIcons.CircleOutline to colors.onNeutralContainer
    }
    Icon(icon, contentDescription = null, tint = tint, modifier = modifier.size(20.dp))
}
