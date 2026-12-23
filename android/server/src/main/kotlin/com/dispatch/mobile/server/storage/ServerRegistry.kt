package com.dispatch.mobile.server.storage

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.dispatch.mobile.server.model.DispatchJson
import com.dispatch.mobile.server.net.ServerUrl
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.serialization.Serializable
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/** One configured server. The token lives sealed outside this metadata. */
@Serializable
data class ServerEntry(
    val id: String,
    val label: String,
    val scheme: String,
    val host: String,
    val port: Int,
    val basePath: String = "",
    val lastUsedAt: Long = 0,
) {
    fun toServerUrl(): ServerUrl = ServerUrl(scheme, host, port, basePath)

    /** Registry entries can come from disk; never throw on a corrupt one. */
    fun toServerUrlOrNull(): ServerUrl? = try {
        toServerUrl()
    } catch (_: IllegalArgumentException) {
        null
    }

    companion object {
        /** Stable id per origin+base path: re-adding a server replaces its entry instead of duplicating it. */
        fun create(url: ServerUrl, label: String, now: Long): ServerEntry = ServerEntry(
            id = idFor(url),
            label = label.ifBlank { url.origin },
            scheme = url.scheme,
            host = url.host,
            port = url.port,
            basePath = url.basePath,
            lastUsedAt = now,
        )

        fun idFor(url: ServerUrl): String {
            val digest = MessageDigest.getInstance("SHA-256")
                .digest(url.toString().toByteArray(Charsets.UTF_8))
            return digest.take(12).joinToString("") { "%02x".format(it) }
        }
    }
}

@Serializable
data class ServerRegistryState(
    val activeServerId: String? = null,
    val servers: List<ServerEntry> = emptyList(),
)

/** Pure state transitions + JSON codec, unit-tested without Android. */
object ServerRegistryCodec {
    private val ID = Regex("[a-f0-9]{24}")
    private val HOST = Regex("[A-Za-z0-9._:\\-\\[\\]]+")

    fun encode(state: ServerRegistryState): String =
        DispatchJson.default.encodeToString(ServerRegistryState.serializer(), state)

    /** Corrupt or partially invalid metadata degrades to what can be read, never crashes startup. */
    fun decode(raw: String?): ServerRegistryState {
        if (raw.isNullOrBlank()) return ServerRegistryState()
        val parsed = try {
            DispatchJson.default.decodeFromString(ServerRegistryState.serializer(), raw)
        } catch (_: Exception) {
            return ServerRegistryState()
        }
        val servers = parsed.servers.filter(::isValid)
        val active = parsed.activeServerId?.takeIf { id -> servers.any { it.id == id } }
        return ServerRegistryState(active, servers)
    }

    /**
     * Metadata is attacker-influenced only through disk corruption, but it is
     * validated anyway: id shape, host characters, scheme, port bounds and a
     * URL that [ServerUrl] itself accepts.
     */
    fun isValid(entry: ServerEntry): Boolean {
        if (!ID.matches(entry.id)) return false
        if (entry.label.length > 100) return false
        if (entry.host.isBlank() || entry.host.length > 253 || !HOST.matches(entry.host)) return false
        if (entry.scheme != "http" && entry.scheme != "https") return false
        if (entry.port !in 1..65535) return false
        if (entry.basePath.isNotEmpty()) {
            if (!entry.basePath.startsWith("/") || entry.basePath.endsWith("/")) return false
            if (entry.basePath.split('/').any { it == "." || it == ".." }) return false
        }
        val url = entry.toServerUrlOrNull() ?: return false
        return url.httpUrl("/api/v1/healthz").toHttpUrlOrNull() != null
    }

    fun upsert(state: ServerRegistryState, entry: ServerEntry): ServerRegistryState {
        val servers = state.servers.filterNot { it.id == entry.id } + entry
        return state.copy(servers = servers)
    }

    fun remove(state: ServerRegistryState, serverId: String): ServerRegistryState {
        val servers = state.servers.filterNot { it.id == serverId }
        val active = state.activeServerId?.takeIf { id -> servers.any { it.id == id } }
        return ServerRegistryState(active, servers)
    }

    fun setActive(state: ServerRegistryState, serverId: String?): ServerRegistryState =
        state.copy(activeServerId = serverId?.takeIf { id -> state.servers.any { it.id == id } })
}

interface ServerRegistry {
    val state: Flow<ServerRegistryState>
    val activeServer: Flow<ServerEntry?>
    suspend fun current(): ServerRegistryState
    suspend fun upsert(entry: ServerEntry)
    suspend fun setActive(serverId: String?)
    suspend fun remove(serverId: String)
}

/** DataStore-backed metadata; secrets are not stored here (see TokenStore). */
class DataStoreServerRegistry(private val dataStore: DataStore<Preferences>) : ServerRegistry {
    override val state: Flow<ServerRegistryState> =
        dataStore.data.map { ServerRegistryCodec.decode(it[STATE_KEY]) }

    override val activeServer: Flow<ServerEntry?> = state.map { registry ->
        registry.activeServerId?.let { id -> registry.servers.firstOrNull { it.id == id } }
    }

    override suspend fun current(): ServerRegistryState = state.first()

    override suspend fun upsert(entry: ServerEntry) {
        dataStore.edit { prefs ->
            val next = ServerRegistryCodec.upsert(ServerRegistryCodec.decode(prefs[STATE_KEY]), entry)
            prefs[STATE_KEY] = ServerRegistryCodec.encode(next)
        }
    }

    override suspend fun setActive(serverId: String?) {
        dataStore.edit { prefs ->
            val next = ServerRegistryCodec.setActive(ServerRegistryCodec.decode(prefs[STATE_KEY]), serverId)
            prefs[STATE_KEY] = ServerRegistryCodec.encode(next)
        }
    }

    override suspend fun remove(serverId: String) {
        dataStore.edit { prefs ->
            val next = ServerRegistryCodec.remove(ServerRegistryCodec.decode(prefs[STATE_KEY]), serverId)
            prefs[STATE_KEY] = ServerRegistryCodec.encode(next)
        }
    }

    private companion object {
        val STATE_KEY = stringPreferencesKey("server_registry_json")
    }
}

/** The app-wide metadata store (one file, no secrets). */
val Context.serverRegistryDataStore: DataStore<Preferences> by preferencesDataStore(
    name = "dispatch_servers",
)

/** Builds the metadata registry without leaking DataStore types into :app. */
fun createServerRegistry(context: Context): ServerRegistry =
    DataStoreServerRegistry(context.serverRegistryDataStore)

/**
 * Per-server cache namespace (M1 uses it for offline snapshots). One
 * DataStore instance per file per process is mandatory, hence the cache.
 */
object ServerScopedDataStores {
    private val stores = ConcurrentHashMap<String, DataStore<Preferences>>()

    fun forServer(context: Context, serverId: String): DataStore<Preferences> =
        stores.getOrPut(serverId) {
            PreferenceDataStoreFactory.create(
                produceFile = { namespaceFile(context.filesDir, serverId) },
            )
        }

    /** Hashes the id: a hostile or corrupt value can never escape `filesDir/servers`. */
    fun namespaceFile(baseDir: File, serverId: String): File {
        val digest = MessageDigest.getInstance("SHA-256")
            .digest(serverId.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
        return File(File(baseDir, "servers"), digest.take(32) + ".preferences_pb")
    }
}
