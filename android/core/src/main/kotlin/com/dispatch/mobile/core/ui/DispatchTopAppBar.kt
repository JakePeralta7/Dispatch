package com.dispatch.mobile.core.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ProvideTextStyle
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.dispatch.mobile.core.R
import com.dispatch.mobile.core.design.DispatchIcons
import com.dispatch.mobile.core.design.DispatchSpacing
import com.dispatch.mobile.core.design.DispatchTheme

/**
 * The canvas title bar: flat background, a 48 dp back target, a start-aligned
 * 16 sp medium title and plain icon actions. A hairline appears only when the
 * caller reports scrolled content, instead of Material's tonal scrolled colour.
 */
@Composable
fun DispatchTopAppBar(
    title: @Composable () -> Unit,
    modifier: Modifier = Modifier,
    navigation: (@Composable () -> Unit)? = null,
    actions: @Composable RowScope.() -> Unit = {},
    hairline: Boolean = false,
    containerColor: Color = MaterialTheme.colorScheme.background,
) {
    Column(modifier = modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = DispatchSpacing.topBarHeight)
                .padding(horizontal = DispatchSpacing.xs),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            navigation?.invoke()
            ProvideTextStyle(MaterialTheme.typography.titleMedium) {
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .padding(
                            start = if (navigation == null) DispatchSpacing.md else DispatchSpacing.xs,
                            end = DispatchSpacing.xs,
                        ),
                    contentAlignment = Alignment.CenterStart,
                ) {
                    title()
                }
            }
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(DispatchSpacing.xxs),
                content = actions,
            )
        }
        HorizontalDivider(
            color = if (hairline) DispatchTheme.colors.hairline else Color.Transparent,
        )
    }
}

/** The 48 dp back arrow every pushed screen uses (never a text button). */
@Composable
fun DispatchBackButton(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    contentDescription: String = stringResource(R.string.common_back),
) {
    IconButton(onClick = onClick, modifier = modifier.size(DispatchSpacing.touchTarget)) {
        Icon(DispatchIcons.ArrowBack, contentDescription = contentDescription)
    }
}

/** A single-line top-bar title with ellipsis. */
@Composable
fun TopBarTitle(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        modifier = modifier,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
    )
}

/**
 * A screen body capped at [DispatchSpacing.contentMaxWidth] and centred, so
 * forms and lists stay readable on tablets. Fills the available space.
 */
@Composable
fun CenteredContent(
    modifier: Modifier = Modifier,
    contentPadding: PaddingValues = PaddingValues(horizontal = DispatchSpacing.screenInset),
    verticalArrangement: Arrangement.Vertical = Arrangement.Top,
    content: @Composable ColumnScope.() -> Unit,
) {
    Box(modifier = modifier.fillMaxWidth(), contentAlignment = Alignment.TopCenter) {
        Column(
            modifier = Modifier
                .widthIn(max = DispatchSpacing.contentMaxWidth)
                .fillMaxWidth()
                .padding(contentPadding),
            verticalArrangement = verticalArrangement,
            content = content,
        )
    }
}

/** A 48 dp icon action with a required accessible label. */
@Composable
fun DispatchIconAction(
    icon: ImageVector,
    contentDescription: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    tint: Color = MaterialTheme.colorScheme.onSurfaceVariant,
) {
    IconButton(onClick = onClick, modifier = modifier.size(DispatchSpacing.touchTarget)) {
        Icon(icon, contentDescription = contentDescription, tint = tint)
    }
}
