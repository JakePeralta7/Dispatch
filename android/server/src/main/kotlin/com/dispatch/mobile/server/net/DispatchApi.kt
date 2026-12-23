package com.dispatch.mobile.server.net

import com.dispatch.mobile.server.model.DispatchJson
import com.dispatch.mobile.server.model.Health
import com.dispatch.mobile.server.model.Items
import com.dispatch.mobile.server.model.Project
import com.dispatch.mobile.server.model.Task
import com.dispatch.mobile.server.model.TaskDetail
import com.dispatch.mobile.server.model.Ticket
import com.dispatch.mobile.server.model.User
import java.io.IOException
import kotlin.random.Random
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.json.Json
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody

/** The M0 REST surface. Everything returns typed models or throws [ApiError]. */
interface DispatchApi {
    suspend fun health(): Health
    suspend fun me(): User
    suspend fun projects(): List<Project>
    suspend fun tasks(projectId: Long): List<Task>
    suspend fun task(taskId: Long): TaskDetail
    suspend fun mintWsTicket(): Ticket
}

/**
 * OkHttp + kotlinx.serialization implementation.
 *
 * The token is held only in memory and sent as a Bearer header; nothing here
 * logs the token, the URL or response bodies. Retries follow [RetryPolicy].
 */
class OkHttpDispatchApi(
    private val server: ServerUrl,
    private val token: String,
    private val client: OkHttpClient,
    private val json: Json = DispatchJson.default,
    private val retryPolicy: RetryPolicy = RetryPolicy(),
    private val sleeper: suspend (Long) -> Unit = { delay(it) },
    private val now: () -> Long = { System.nanoTime() / 1_000_000 },
    private val jitter: () -> Double = { Random.nextDouble() },
) : DispatchApi {
    override suspend fun health(): Health = get("/api/v1/healthz", Health.serializer())

    override suspend fun me(): User = get("/api/v1/auth/me", User.serializer())

    override suspend fun projects(): List<Project> =
        get("/api/v1/projects", Items.serializer(Project.serializer())).items

    override suspend fun tasks(projectId: Long): List<Task> =
        get("/api/v1/projects/$projectId/tasks", Items.serializer(Task.serializer())).items

    override suspend fun task(taskId: Long): TaskDetail =
        get("/api/v1/tasks/$taskId", TaskDetail.serializer())

    override suspend fun mintWsTicket(): Ticket =
        execute("POST", "/api/v1/ws/tickets", Ticket.serializer())

    private suspend fun <T> get(
        path: String,
        deserializer: DeserializationStrategy<T>,
    ): T = execute("GET", path, deserializer)

    private suspend fun <T> execute(
        method: String,
        path: String,
        deserializer: DeserializationStrategy<T>,
    ): T {
        val request = Request.Builder()
            .url(server.httpUrl(path))
            .header("Authorization", "Bearer $token")
            .header("Accept", "application/json")
            .method(method, if (method == "POST") ByteArray(0).toRequestBody() else null)
            .build()
        val startedAt = now()
        var attempt = 1
        while (true) {
            try {
                return withContext(Dispatchers.IO) { call(request, deserializer) }
            } catch (error: ApiError) {
                val elapsed = now() - startedAt
                if (!retryPolicy.shouldRetry(attempt, error, elapsed)) throw error
                sleeper(retryPolicy.delayMs(attempt, jitter()))
                attempt += 1
            }
        }
    }

    private fun <T> call(request: Request, deserializer: DeserializationStrategy<T>): T {
        val response = try {
            client.newCall(request).execute()
        } catch (error: IOException) {
            throw ApiError.Transport(error)
        } catch (error: SecurityException) {
            // Android 17 can refuse LAN sockets without ACCESS_LOCAL_NETWORK;
            // that surfaces as a SecurityException, not an IOException.
            throw ApiError.Transport(IOException("Local network access denied", error))
        }
        response.use {
            val body = it.body.string()
            if (!it.isSuccessful) {
                throw ProblemMapper.map(it.code, body, it.header("Retry-After"))
            }
            return try {
                json.decodeFromString(deserializer, body.orEmpty())
            } catch (error: Exception) {
                throw ApiError.Malformed(error)
            }
        }
    }
}
