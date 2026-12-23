package com.dispatch.mobile.server.net

import com.dispatch.mobile.server.model.DispatchJson
import com.dispatch.mobile.server.model.Ticket
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.longOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.net.URLEncoder
import java.util.concurrent.atomic.AtomicBoolean

/** Server -> client frames of the Dispatch realtime protocol (`app/realtime/manager.py`). */
sealed interface WsFrame {
    data class Subscribed(val projectId: Long) : WsFrame
    data class Activity(
        val projectId: Long,
        val activityId: Long?,
        val taskId: Long?,
        val verb: String,
        val at: String?,
    ) : WsFrame
    data class ResyncRequired(val projectId: Long?) : WsFrame
    data class Unsubscribed(val projectId: Long, val reason: String?) : WsFrame
    data class ServerError(val code: String, val message: String) : WsFrame
    data object Pong : WsFrame
    data class Unknown(val type: String) : WsFrame
}

object WsFrames {
    /** Parses one text frame; returns null for malformed JSON (callers ignore it). */
    fun parse(text: String): WsFrame? {
        val obj = try {
            DispatchJson.default.parseToJsonElement(text).jsonObject
        } catch (_: Exception) {
            return null
        }
        return fromJson(obj)
    }

    fun fromJson(obj: JsonObject): WsFrame {
        val type = obj.string("type") ?: return WsFrame.Unknown("")
        return when (type) {
            "subscribed" -> WsFrame.Subscribed(obj.long("project_id") ?: 0)
            "activity" -> WsFrame.Activity(
                projectId = obj.long("project_id") ?: 0,
                activityId = obj.long("activity_id"),
                taskId = obj.long("task_id"),
                verb = obj.string("verb") ?: "activity",
                at = obj.string("at"),
            )
            "resync_required" -> WsFrame.ResyncRequired(obj.long("project_id"))
            "unsubscribed" -> WsFrame.Unsubscribed(obj.long("project_id") ?: 0, obj.string("reason"))
            "error" -> WsFrame.ServerError(obj.string("code") ?: "error", obj.string("message") ?: "")
            "pong" -> WsFrame.Pong
            else -> WsFrame.Unknown(type)
        }
    }

    private fun JsonObject.string(key: String): String? =
        (this[key] as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { it.isString }?.content

    private fun JsonObject.long(key: String): Long? {
        val element = this[key] as? kotlinx.serialization.json.JsonPrimitive ?: return null
        return if (element.isString) null else element.longOrNull
    }
}

/** Safe-to-display realtime events. Never carries task text or the ticket. */
sealed interface RealtimeEvent {
    data object Connecting : RealtimeEvent
    data object Connected : RealtimeEvent
    data class Subscribed(val projectId: Long) : RealtimeEvent
    data class Activity(
        val projectId: Long,
        val activityId: Long?,
        val taskId: Long?,
        val verb: String,
    ) : RealtimeEvent
    data class Resync(val projectId: Long?) : RealtimeEvent
    data class AccessRevoked(val projectId: Long) : RealtimeEvent
    data class Unsubscribed(val projectId: Long, val reason: String?) : RealtimeEvent
    data class Failed(val reason: String) : RealtimeEvent
    data class Closed(val code: Int, val reason: String) : RealtimeEvent
}

/**
 * Foreground-only WebSocket session: mint a single-use ticket, connect with an
 * explicit Origin header, subscribe to visible projects, keep the connection
 * alive with pings and expose parsed frames as events.
 *
 * The ticket is minted immediately before connecting and never persisted,
 * logged or included in an event.
 */
class RealtimeClient(
    private val server: ServerUrl,
    private val ticketProvider: suspend () -> Ticket,
    private val client: OkHttpClient,
    private val pingIntervalMs: Long = 30_000,
) {
    fun connect(projectIds: List<Long>): Flow<RealtimeEvent> = callbackFlow {
        trySend(RealtimeEvent.Connecting)
        val ticket = try {
            ticketProvider()
        } catch (error: kotlinx.coroutines.CancellationException) {
            throw error
        } catch (_: Exception) {
            trySend(RealtimeEvent.Failed("Could not get a realtime ticket."))
            close()
            return@callbackFlow
        }
        val encoded = URLEncoder.encode(ticket.ticket, "UTF-8")
        val request = Request.Builder()
            .url(server.webSocketUrl("/api/v1/ws?ticket=$encoded"))
            // The server closes 4403 when Origin's host:port differs from Host.
            .header("Origin", server.origin)
            .build()
        val closed = AtomicBoolean(false)
        val socket = client.newWebSocket(
            request,
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    trySend(RealtimeEvent.Connected)
                    projectIds.forEach { projectId ->
                        webSocket.send("""{"type":"subscribe","project_id":$projectId}""")
                    }
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    when (val frame = WsFrames.parse(text)) {
                        is WsFrame.Subscribed -> trySend(RealtimeEvent.Subscribed(frame.projectId))
                        is WsFrame.Activity -> trySend(
                            RealtimeEvent.Activity(
                                frame.projectId,
                                frame.activityId,
                                frame.taskId,
                                frame.verb,
                            ),
                        )
                        is WsFrame.ResyncRequired -> trySend(RealtimeEvent.Resync(frame.projectId))
                        is WsFrame.Unsubscribed ->
                            if (frame.reason == "access_revoked") {
                                trySend(RealtimeEvent.AccessRevoked(frame.projectId))
                            } else {
                                trySend(RealtimeEvent.Unsubscribed(frame.projectId, frame.reason))
                            }
                        is WsFrame.ServerError -> trySend(RealtimeEvent.Failed(frame.message.ifBlank { frame.code }))
                        WsFrame.Pong -> Unit
                        is WsFrame.Unknown -> Unit
                        null -> Unit
                    }
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    if (closed.compareAndSet(false, true)) {
                        trySend(RealtimeEvent.Failed("Realtime connection failed."))
                        close()
                    }
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    if (closed.compareAndSet(false, true)) {
                        trySend(RealtimeEvent.Closed(code, reason))
                        close()
                    }
                    webSocket.close(1000, null)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    if (closed.compareAndSet(false, true)) {
                        trySend(RealtimeEvent.Closed(code, reason))
                        close()
                    }
                }
            },
        )
        val pingJob = launch {
            while (isActive) {
                delay(pingIntervalMs)
                socket.send("""{"type":"ping"}""")
            }
        }
        awaitClose {
            pingJob.cancel()
            socket.close(1000, "client_closed")
        }
    }
}
