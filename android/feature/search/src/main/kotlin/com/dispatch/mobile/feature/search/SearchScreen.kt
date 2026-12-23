package com.dispatch.mobile.feature.search

import androidx.compose.runtime.Composable
import com.dispatch.mobile.core.ui.PlaceholderScreen

/** M0 stub: navigation is wired, behavior lands in M1. */
@Composable
fun SearchScreen(onBack: () -> Unit) {
    PlaceholderScreen(
        title = "Search",
        onBack = onBack,
        planned = listOf(
            "Debounced task search with result navigation",
            "Recent searches and empty/error states",
        ),
    )
}
