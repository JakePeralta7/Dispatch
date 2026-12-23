package com.dispatch.mobile.server.net

import com.dispatch.mobile.server.model.DispatchJson
import com.dispatch.mobile.server.model.FieldError
import com.dispatch.mobile.server.model.Problem

/**
 * Sealed error model for every network call.
 *
 * Messages returned by [userMessage] are safe to show and log: they never
 * contain the token, the server URL or response bodies with task text.
 */
sealed class ApiError(message: String, cause: Throwable? = null) : Exception(message, cause) {
    /** 401: credential lost. Stop writes, keep cache read-only, offer re-pair. */
    class Unauthorized(val code: String) : ApiError("unauthorized")

    /** 403: the token lacks a scope or project role. */
    class Forbidden(val code: String) : ApiError("forbidden")

    /** 404: uniformly "invisible or missing" - the API never distinguishes. */
    class NotFound(val code: String = "not_found") : ApiError("not_found")

    /** 409: version conflict or in-flight idempotency claim. */
    class Conflict(val code: String) : ApiError("conflict")

    /** 422: field-level validation errors. */
    class Validation(val fields: List<FieldError>) : ApiError("validation")

    /** 429: honor Retry-After when present. */
    class RateLimited(val retryAfterSeconds: Long?) : ApiError("rate_limited")

    /** 5xx or another unexpected HTTP status. */
    class Server(val status: Int, val code: String) : ApiError("server_$status")

    /** Transport failure (DNS, TLS, timeout, cleartext refusal). */
    class Transport(cause: Throwable) : ApiError("transport", cause)

    /** A 2xx body that is not the expected JSON shape. */
    class Malformed(cause: Throwable? = null) : ApiError("malformed", cause)
}

fun ApiError.userMessage(): String = when (this) {
    is ApiError.Unauthorized ->
        "The token was rejected. Create a new token in Dispatch web settings and paste it here."
    is ApiError.Forbidden -> "This token cannot access that. Check its scopes or your project role."
    is ApiError.NotFound -> "Not found, or this token cannot see it."
    is ApiError.Conflict -> "Someone else changed this first. Refresh and try again."
    is ApiError.Validation ->
        if (fields.isEmpty()) {
            "The server rejected the request."
        } else {
            "The server rejected: " + fields.joinToString { it.field }
        }
    is ApiError.RateLimited ->
        retryAfterSeconds?.let { "Too many requests. Retry in ${it}s." } ?: "Too many requests. Retry shortly."
    is ApiError.Server -> "The server failed (HTTP $status). Try again."
    is ApiError.Transport -> "Could not reach the server. Check the URL and network."
    is ApiError.Malformed -> "The server sent an unexpected response."
}

object ProblemMapper {
    /** Maps a non-2xx response to [ApiError]; body may be empty or non-JSON. */
    fun map(status: Int, body: String?, retryAfter: String?): ApiError {
        val problem = parseProblem(body)
        val code = problem?.code?.takeIf { it.isNotBlank() } ?: "http_$status"
        return when (status) {
            401 -> ApiError.Unauthorized(code)
            403 -> ApiError.Forbidden(code)
            404 -> ApiError.NotFound(code)
            409 -> ApiError.Conflict(code)
            422 -> ApiError.Validation(problem?.errors.orEmpty())
            429 -> ApiError.RateLimited(parseRetryAfter(retryAfter))
            in 500..599 -> ApiError.Server(status, code)
            else -> ApiError.Server(status, code)
        }
    }

    private fun parseProblem(body: String?): Problem? {
        if (body.isNullOrBlank()) return null
        return try {
            DispatchJson.default.decodeFromString(Problem.serializer(), body)
        } catch (_: Exception) {
            null
        }
    }

    private fun parseRetryAfter(value: String?): Long? {
        val seconds = value?.trim()?.toLongOrNull() ?: return null
        return seconds.coerceAtLeast(0)
    }
}
