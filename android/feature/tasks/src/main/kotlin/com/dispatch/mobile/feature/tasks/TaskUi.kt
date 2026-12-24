package com.dispatch.mobile.feature.tasks

import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.jakeperalta7.uicomponents.kit.EcosystemTheme
import com.dispatch.mobile.core.ui.StatusCategory
import com.dispatch.mobile.core.design.DispatchIcons

/** The leading status glyph, always paired with the status chip's text. */
@Composable
fun StatusGlyph(category: StatusCategory, modifier: Modifier = Modifier) {
    val colors = EcosystemTheme.colors
    val (icon, tint) = when (category) {
        StatusCategory.Done -> DispatchIcons.CheckCircle to colors.onSuccessContainer
        StatusCategory.InProgress -> DispatchIcons.Clock to colors.onWarningContainer
        StatusCategory.Todo -> DispatchIcons.CircleOutline to colors.onNeutralContainer
    }
    Icon(icon, contentDescription = null, tint = tint, modifier = modifier.size(20.dp))
}
