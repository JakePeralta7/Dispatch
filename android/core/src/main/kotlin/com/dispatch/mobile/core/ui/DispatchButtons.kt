package com.dispatch.mobile.core.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.design.DispatchSpacing

/**
 * The primary action: a 48 dp Material button with an optional in-place
 * progress indicator. While [loading] the button is disabled (no double tap)
 * and only its label is announced.
 */
@Composable
fun DispatchPrimaryButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    loading: Boolean = false,
) {
    Button(
        onClick = onClick,
        modifier = modifier.heightIn(min = DispatchSpacing.touchTarget),
        enabled = enabled && !loading,
        shape = MaterialTheme.shapes.small,
    ) {
        ButtonContent(text = text, loading = loading)
    }
}

/** The secondary action: an outlined 48 dp button. */
@Composable
fun DispatchSecondaryButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    loading: Boolean = false,
) {
    OutlinedButton(
        onClick = onClick,
        modifier = modifier.heightIn(min = DispatchSpacing.touchTarget),
        enabled = enabled && !loading,
        shape = MaterialTheme.shapes.small,
    ) {
        ButtonContent(text = text, loading = loading)
    }
}

/** A quiet 48 dp text action (Cancel, Back to projects). */
@Composable
fun DispatchTextButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
) {
    TextButton(
        onClick = onClick,
        modifier = modifier.heightIn(min = DispatchSpacing.touchTarget),
        enabled = enabled,
    ) {
        Text(text)
    }
}

@Composable
private fun ButtonContent(text: String, loading: Boolean) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.Center,
    ) {
        if (loading) {
            CircularProgressIndicator(
                modifier = Modifier
                    .size(18.dp)
                    .clearAndSetSemantics {},
                strokeWidth = 2.dp,
                color = LocalContentColor.current,
            )
            Spacer(Modifier.width(DispatchSpacing.sm))
        }
        Text(text)
    }
}
