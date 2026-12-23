package com.dispatch.mobile.server

import com.dispatch.mobile.core.security.TokenStore
import com.dispatch.mobile.server.model.DispatchJson
import com.dispatch.mobile.server.model.Ticket
import com.dispatch.mobile.server.net.DispatchApi
import com.dispatch.mobile.server.net.OkHttpDispatchApi
import com.dispatch.mobile.server.net.RealtimeClient
import com.dispatch.mobile.server.net.RetryPolicy
import com.dispatch.mobile.server.net.ServerUrl
import com.dispatch.mobile.server.storage.ServerEntry
import com.dispatch.mobile.server.storage.ServerRegistry
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.serialization.json.Json
import okhttp3.OkHttpClient

/**
 * The one dependency features get for server access: registry metadata,
 * sealed tokens and API/realtime construction. Manual DI, no service locator.
 */
class ServerSession(
    private val registry: ServerRegistry,
    private val tokenStore: TokenStore,
    private val httpClient: OkHttpClient,
    private val json: Json = DispatchJson.default,
    private val retryPolicy: RetryPolicy = RetryPolicy(),
    private val now: () -> Long = { System.currentTimeMillis() },
) {
    val servers: Flow<com.dispatch.mobile.server.storage.ServerRegistryState> = registry.state
    val activeServer: Flow<ServerEntry?> = registry.activeServer

    suspend fun activeEntry(): ServerEntry? = activeServer.first()

    suspend fun tokenFor(entry: ServerEntry): String? = tokenStore.get(entry.id)

    /** Builds an API client for a candidate URL+token (setup "Test connection"). */
    fun api(url: ServerUrl, token: String): DispatchApi =
        OkHttpDispatchApi(url, token, httpClient, json, retryPolicy)

    /** Builds an API client for a saved server, or null when its token or metadata is gone. */
    suspend fun activeApi(): DispatchApi? {
        val entry = activeEntry() ?: return null
        val url = entry.toServerUrlOrNull() ?: return null
        val token = tokenFor(entry) ?: return null
        return api(url, token)
    }

    suspend fun save(url: ServerUrl, label: String, token: String): ServerEntry {
        val entry = ServerEntry.create(url, label, now())
        tokenStore.put(entry.id, token)
        registry.upsert(entry)
        registry.setActive(entry.id)
        return entry
    }

    /** Forget the active server: delete its sealed token and deactivate it. */
    suspend fun disconnect() {
        val entry = activeEntry() ?: return
        tokenStore.delete(entry.id)
        registry.setActive(null)
    }

    fun realtime(
        api: DispatchApi,
        entry: ServerEntry,
        pingIntervalMs: Long = 30_000,
    ): RealtimeClient? = entry.toServerUrlOrNull()?.let { url ->
        RealtimeClient(
            server = url,
            ticketProvider = { api.mintWsTicket() },
            client = httpClient,
            pingIntervalMs = pingIntervalMs,
        )
    }
}

/** Health version gate: an old server may not have the endpoints this app needs. */
object ServerVersion {
    const val MIN_SERVER_VERSION = "0.1.0"

    fun isSupported(serverVersion: String, minimum: String = MIN_SERVER_VERSION): Boolean {
        val server = parse(serverVersion) ?: return false
        val required = parse(minimum) ?: return false
        for (index in 0 until maxOf(server.size, required.size)) {
            val left = server.getOrElse(index) { 0 }
            val right = required.getOrElse(index) { 0 }
            if (left != right) return left > right
        }
        return true
    }

    private fun parse(version: String): List<Int>? {
        val core = version.trim().substringBefore('-').substringBefore('+')
        if (core.isEmpty()) return null
        return core.split('.').map { it.toIntOrNull() ?: return null }
    }
}

/** Convenience for the setup screen: health then identity, without ever exposing the token. */
suspend fun DispatchApi.probe(): ProbeResult {
    val health = try {
        health()
    } catch (error: com.dispatch.mobile.server.net.ApiError) {
        return ProbeResult.Failure(error)
    }
    if (!ServerVersion.isSupported(health.version)) {
        return ProbeResult.UnsupportedServer(health.version)
    }
    return try {
        ProbeResult.Success(health.version, me())
    } catch (error: com.dispatch.mobile.server.net.ApiError) {
        ProbeResult.Failure(error, health.version)
    }
}

sealed interface ProbeResult {
    data class Success(val serverVersion: String, val user: com.dispatch.mobile.server.model.User) : ProbeResult
    data class UnsupportedServer(val serverVersion: String) : ProbeResult
    data class Failure(
        val error: com.dispatch.mobile.server.net.ApiError,
        val serverVersion: String? = null,
    ) : ProbeResult
}
