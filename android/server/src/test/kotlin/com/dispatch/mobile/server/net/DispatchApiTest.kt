package com.dispatch.mobile.server.net

import kotlinx.coroutines.test.runTest
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * Wire tests for every M0 endpoint and the error matrix: 200, 401, 403,
 * 404, 409, 422, 429 Retry-After, 5xx retry, malformed JSON. Tokens are fake.
 */
class DispatchApiTest {
    private lateinit var mockWebServer: MockWebServer
    private var nowMs = 0L

    @Before
    fun setUp() {
        mockWebServer = MockWebServer()
        mockWebServer.start()
    }

    @After
    fun tearDown() {
        mockWebServer.shutdown()
    }

    private fun api(token: String = "dsp_faketoken123456"): OkHttpDispatchApi = OkHttpDispatchApi(
        server = ServerUrl("http", "127.0.0.1", mockWebServer.url("/").port),
        token = token,
        client = OkHttpClient(),
        sleeper = { nowMs += it },
        now = { nowMs },
        jitter = { 0.0 },
    )

    private fun json(body: String, code: Int = 200): MockResponse =
        MockResponse().setResponseCode(code).addHeader("Content-Type", "application/json").setBody(body)

    @Test
    fun `healthz parses the version and sends the bearer token`() = runTest {
        mockWebServer.enqueue(json("""{"status":"ok","version":"0.1.0"}"""))
        val health = api().health()
        assertEquals("ok", health.status)
        assertEquals("0.1.0", health.version)
        val recorded = mockWebServer.takeRequest()
        assertEquals("/api/v1/healthz", recorded.path)
        assertEquals("Bearer dsp_faketoken123456", recorded.getHeader("Authorization"))
        assertEquals("GET", recorded.method)
    }

    @Test
    fun `auth me parses identity`() = runTest {
        mockWebServer.enqueue(
            json(
                """{"id":1,"username":"admin","email":"admin@example.test","display_name":"Admin",
                   "is_instance_admin":true,"is_disabled":false,"has_password":true,
                   "last_login_at":null,"created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z"}""",
            ),
        )
        val me = api().me()
        assertEquals(1L, me.id)
        assertEquals("Admin", me.displayName)
        assertTrue(me.isInstanceAdmin)
    }

    @Test
    fun `projects unwraps items`() = runTest {
        mockWebServer.enqueue(
            json(
                """{"items":[{"id":5,"workspace_id":1,"name":"EAB","slug":"eab","key_prefix":"EAB",
                   "description":null,"is_archived":false,"dependency_enforcement":"warn",
                   "created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z","role":"admin"}]}""",
            ),
        )
        val projects = api().projects()
        assertEquals(1, projects.size)
        assertEquals("EAB", projects.single().keyPrefix)
        assertEquals("/api/v1/projects", mockWebServer.takeRequest().path)
    }

    @Test
    fun `task list uses the project path`() = runTest {
        mockWebServer.enqueue(json("""{"items":[]}"""))
        assertEquals(emptyList<Any>(), api().tasks(7))
        assertEquals("/api/v1/projects/7/tasks", mockWebServer.takeRequest().path)
    }

    @Test
    fun `task detail unwraps the detail shape`() = runTest {
        mockWebServer.enqueue(
            json(
                """{"id":9,"key":"EAB-1","task_number":1,"project_id":5,"title":"T",
                   "description_text":"","priority":"none",
                   "status":{"id":1,"name":"Todo","category":"todo","color":null,"position_key":"a","wip_limit":null,"is_default":true},
                   "status_id":1,"assignee":null,"due_date":null,"version":3,"subtasks":[],"tags":[],
                   "subtask_total":0,"subtask_done":0}""",
            ),
        )
        val task = api().task(9)
        assertEquals("EAB-1", task.key)
        assertEquals(3, task.version)
        assertEquals("/api/v1/tasks/9", mockWebServer.takeRequest().path)
    }

    @Test
    fun `ws ticket is a POST`() = runTest {
        mockWebServer.enqueue(json("""{"ticket":"tkt_1","expires_in":60}"""))
        val ticket = api().mintWsTicket()
        assertEquals("tkt_1", ticket.ticket)
        assertEquals(60, ticket.expiresIn)
        val recorded = mockWebServer.takeRequest()
        assertEquals("/api/v1/ws/tickets", recorded.path)
        assertEquals("POST", recorded.method)
        assertEquals("Bearer dsp_faketoken123456", recorded.getHeader("Authorization"))
    }

    @Test
    fun `401 is unauthorized and is not retried`() = runTest {
        mockWebServer.enqueue(
            json("""{"title":"Unauthorized","status":401,"detail":"bad","code":"unauthorized"}""", 401),
        )
        val error = runCatching { api().projects() }.exceptionOrNull()
        assertTrue(error is ApiError.Unauthorized)
        assertEquals(1, mockWebServer.requestCount)
    }

    @Test
    fun `403 is forbidden with the scope code`() = runTest {
        mockWebServer.enqueue(
            json("""{"title":"Forbidden","status":403,"detail":"scope","code":"insufficient_scope"}""", 403),
        )
        val error = runCatching { api().tasks(1) }.exceptionOrNull()
        assertTrue(error is ApiError.Forbidden)
        assertEquals("insufficient_scope", (error as ApiError.Forbidden).code)
    }

    @Test
    fun `404 is not found`() = runTest {
        mockWebServer.enqueue(json("""{"title":"Not Found","status":404,"detail":"x","code":"not_found"}""", 404))
        assertTrue(runCatching { api().task(1) }.exceptionOrNull() is ApiError.NotFound)
    }

    @Test
    fun `409 is a conflict`() = runTest {
        mockWebServer.enqueue(
            json("""{"title":"Conflict","status":409,"detail":"stale","code":"version_conflict"}""", 409),
        )
        val error = runCatching { api().task(1) }.exceptionOrNull()
        assertTrue(error is ApiError.Conflict)
    }

    @Test
    fun `422 carries field errors`() = runTest {
        mockWebServer.enqueue(
            json(
                """{"title":"Invalid","status":422,"detail":"bad","code":"validation_error",
                   "errors":[{"field":"title","code":"too_long","detail":"max"}]}""",
                422,
            ),
        )
        val error = runCatching { api().task(1) }.exceptionOrNull()
        assertTrue(error is ApiError.Validation)
        assertEquals("title", (error as ApiError.Validation).fields.single().field)
    }

    @Test
    fun `429 honors Retry-After`() = runTest {
        mockWebServer.enqueue(
            MockResponse().setResponseCode(429).addHeader("Retry-After", "17")
                .setBody("""{"title":"Slow","status":429,"detail":"x","code":"rate_limited"}"""),
        )
        val error = runCatching { api().projects() }.exceptionOrNull()
        assertEquals(17L, (error as ApiError.RateLimited).retryAfterSeconds)
    }

    @Test
    fun `5xx retries then succeeds`() = runTest {
        mockWebServer.enqueue(json("""{"title":"Down","status":503,"detail":"x","code":"unavailable"}""", 503))
        mockWebServer.enqueue(json("""{"items":[]}"""))
        assertEquals(emptyList<Any>(), api().projects())
        assertEquals(2, mockWebServer.requestCount)
        assertTrue(nowMs >= 500)
    }

    @Test
    fun `5xx exhausts the bounded retry policy`() = runTest {
        repeat(5) {
            mockWebServer.enqueue(json("""{"title":"Down","status":500,"detail":"x","code":"boom"}""", 500))
        }
        val error = runCatching { api().projects() }.exceptionOrNull()
        assertTrue(error is ApiError.Server)
        assertEquals(5, mockWebServer.requestCount)
    }

    @Test
    fun `malformed json is a typed error`() = runTest {
        mockWebServer.enqueue(json("""{"items": "not-a-list"}"""))
        assertTrue(runCatching { api().projects() }.exceptionOrNull() is ApiError.Malformed)
    }

    @Test
    fun `transport failure is a typed error`() = runTest {
        mockWebServer.shutdown()
        val error = runCatching { api().health() }.exceptionOrNull()
        assertTrue(error is ApiError.Transport)
    }

    @Test
    fun `local network denial is a typed transport error`() = runTest {
        val denyingClient = OkHttpClient.Builder()
            .addInterceptor { throw SecurityException("local network denied") }
            .build()
        val api = OkHttpDispatchApi(
            server = ServerUrl("http", "127.0.0.1", mockWebServer.url("/").port),
            token = "dsp_faketoken123456",
            client = denyingClient,
            sleeper = {},
            now = { 0 },
            jitter = { 0.0 },
        )
        val error = runCatching { api.health() }.exceptionOrNull()
        assertTrue(error is ApiError.Transport)
    }
}
