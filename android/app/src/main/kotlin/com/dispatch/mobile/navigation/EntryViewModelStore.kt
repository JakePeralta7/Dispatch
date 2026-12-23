package com.dispatch.mobile.navigation

import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import androidx.lifecycle.viewmodel.compose.LocalViewModelStoreOwner

/**
 * Per-navigation-entry ViewModel stores.
 *
 * Navigation3 1.2.0 has no built-in per-entry `ViewModelStoreOwner` (only the
 * saveable-state decorator), so without this every `viewModel()` resolves to
 * the Activity's store: project B would reuse project A's ViewModel, and a
 * sign-out would leave the old setup/task ViewModels (and their WebSocket
 * collection) alive. This holder is itself an Activity-scoped ViewModel so it
 * survives configuration changes; each entry gets a store keyed by its route,
 * and the store is cleared when the entry leaves the composition.
 */
class EntryViewModelStoreHolder : ViewModel() {
    private val stores = mutableMapOf<String, ViewModelStore>()

    fun store(key: String): ViewModelStore = stores.getOrPut(key) { ViewModelStore() }

    fun clear(key: String) {
        stores.remove(key)?.clear()
    }

    override fun onCleared() {
        stores.values.forEach { it.clear() }
        stores.clear()
    }
}

private class EntryViewModelStoreOwner(
    override val viewModelStore: ViewModelStore,
) : ViewModelStoreOwner

/**
 * Provides a ViewModel store scoped to one navigation entry. [key] must be
 * stable for the entry's lifetime (route id) and unique among live entries.
 */
@Composable
fun EntryViewModelScope(
    key: String,
    holder: EntryViewModelStoreHolder,
    content: @Composable () -> Unit,
) {
    val owner = remember(key, holder) { EntryViewModelStoreOwner(holder.store(key)) }
    DisposableEffect(owner) {
        onDispose { holder.clear(key) }
    }
    CompositionLocalProvider(LocalViewModelStoreOwner provides owner, content = content)
}
