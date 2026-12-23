package com.dispatch.mobile.server.net

import com.dispatch.mobile.server.model.Ticket
import java.util.concurrent.CopyOnWriteArrayList
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.take
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.OkHttpClient
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class RealtimeClientTest {
    @Test
    fun `connects with Origin subscribes and parses activity`() = runBlocking {
        val received = CopyOnWriteArrayList<String>()
        val server = MockWebServer()
        server.enqueue(
            MockResponse().withWebSocketUpgrade(
                object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) {
                        webSocket.send("""{"type":"subscribed","project_id":7}""")
                        webSocket.send(
                            """{"type":"activity","project_id":7,"activity_id":42,"task_id":9,"verb":"task.updated","at":"2026-12-23T00:00:00Z"}""",
                        )
                        webSocket.close(1000, "done")
                    }

                    override fun onMessage(webSocket: WebSocket, text: String) {
                        received.add(text)
                    }
                },
            ),
        )
        server.start()
        try {
            val port = server.url("/").port
            val client = RealtimeClient(
                server = ServerUrl("http", "127.0.0.1", port),
                ticketProvider = { Ticket("tkt_test", 60) },
                client = OkHttpClient(),
                pingIntervalMs = 60_000,
            )
            val events = withTimeout(10_000) { client.connect(listOf(7)).take(4).toList() }
            assertEquals(
                listOf(
                    RealtimeEvent.Connecting,
                    RealtimeEvent.Connected,
                    RealtimeEvent.Subscribed(7),
                    RealtimeEvent.Activity(7, 42, 9, "task.updated"),
                ),
                events,
            )
            val handshake = server.takeRequest()
            assertEquals("http://127.0.0.1:$port", handshake.getHeader("Origin"))
            assertTrue(handshake.path!!.startsWith("/api/v1/ws?ticket=tkt_test"))
            withTimeout(5_000) {
                while (!received.any { it.contains("\"type\":\"subscribe\"") }) delay(10)
            }
            assertTrue(received.any { it.contains("\"project_id\":7") })
            delay(200)
        } finally {
            server.shutdown()
        }
    }

    @Test
    fun `unsubscribed frames distinguish revoked access from a normal unsubscribe`() = runBlocking {
        val server = MockWebServer()
        server.enqueue(
            MockResponse().withWebSocketUpgrade(
                object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) {
                        webSocket.send("""{"type":"unsubscribed","project_id":7,"reason":"access_revoked"}""")
                        webSocket.send("""{"type":"unsubscribed","project_id":8,"reason":"client_request"}""")
                        webSocket.close(1000, "done")
                    }
                },
            ),
        )
        server.start()
        try {
            val client = RealtimeClient(
                server = ServerUrl("http", "127.0.0.1", server.url("/").port),
                ticketProvider = { Ticket("tkt_test", 60) },
                client = OkHttpClient(),
            )
            val events = withTimeout(10_000) { client.connect(listOf(7, 8)).take(4).toList() }
            assertEquals(
                listOf(
                    RealtimeEvent.Connecting,
                    RealtimeEvent.Connected,
                    RealtimeEvent.AccessRevoked(7),
                    RealtimeEvent.Unsubscribed(8, "client_request"),
                ),
                events,
            )
            delay(200)
        } finally {
            server.shutdown()
        }
    }

    @Test
    fun `ticket failure is reported without connecting`() = runBlocking {
        val client = RealtimeClient(
            server = ServerUrl("http", "10.0.2.2", 8888),
            ticketProvider = { throw ApiError.Unauthorized("unauthorized") },
            client = OkHttpClient(),
        )
        val events = withTimeout(5_000) { client.connect(listOf(1)).take(2).toList() }
        assertEquals(RealtimeEvent.Connecting, events[0])
        assertTrue(events[1] is RealtimeEvent.Failed)
    }

    @Test
    fun `server close is surfaced as a closed event`() = runBlocking {
        val server = MockWebServer()
        server.enqueue(
            MockResponse().withWebSocketUpgrade(
                object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) {
                        webSocket.close(4401, "invalid_ticket")
                    }
                },
            ),
        )
        server.start()
        try {
            val client = RealtimeClient(
                server = ServerUrl("http", "127.0.0.1", server.url("/").port),
                ticketProvider = { Ticket("tkt_expired", 60) },
                client = OkHttpClient(),
            )
            val events = withTimeout(10_000) { client.connect(listOf(1)).take(3).toList() }
            val closed = events.last()
            assertTrue(closed is RealtimeEvent.Closed)
            assertEquals(4401, (closed as RealtimeEvent.Closed).code)
        } finally {
            server.shutdown()
        }
    }
}
