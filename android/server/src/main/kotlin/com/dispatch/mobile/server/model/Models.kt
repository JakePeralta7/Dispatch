package com.dispatch.mobile.server.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/**
 * Hand-written DTOs for exactly the fields M0 consumes.
 *
 * The plan offered OpenAPI generation with a pinned plugin or this fallback:
 * hand-written models plus a contract test that every consumed property
 * exists in `web/openapi.json` (`OpenApiContractTest`). Generation was the
 * bigger risk in M0 (plugin availability, generated-code drift), so the
 * fallback is documented in docs/toolchain.md as the chosen path.
 *
 * Unknown properties are ignored on purpose: the server may add fields. The
 * contract test keeps the *consumed* set honest, and sanitized fixtures are
 * decoded strictly in tests so a fixture drift is caught too.
 */
@Serializable
data class UserRef(
    val id: Long,
    val username: String,
    @SerialName("display_name") val displayName: String,
)

@Serializable
data class User(
    val id: Long,
    val username: String,
    val email: String? = null,
    @SerialName("display_name") val displayName: String,
    @SerialName("is_instance_admin") val isInstanceAdmin: Boolean = false,
    @SerialName("is_disabled") val isDisabled: Boolean = false,
)

@Serializable
data class Project(
    val id: Long,
    val name: String,
    val slug: String,
    @SerialName("key_prefix") val keyPrefix: String,
    val description: String? = null,
    val role: String = "member",
    @SerialName("is_archived") val isArchived: Boolean = false,
)

@Serializable
data class Status(
    val id: Long,
    val name: String,
    val category: String,
)

@Serializable
data class TaskAssignee(
    val user: UserRef,
    @SerialName("is_primary") val isPrimary: Boolean = false,
)

@Serializable
data class Task(
    val id: Long,
    val key: String,
    @SerialName("task_number") val taskNumber: Int,
    @SerialName("project_id") val projectId: Long,
    val title: String,
    @SerialName("description_text") val descriptionText: String = "",
    val priority: String = "none",
    val status: Status,
    @SerialName("status_id") val statusId: Long,
    val assignee: UserRef? = null,
    @SerialName("due_date") val dueDate: String? = null,
    val version: Int,
    @SerialName("subtask_total") val subtaskTotal: Int = 0,
    @SerialName("subtask_done") val subtaskDone: Int = 0,
    @SerialName("updated_at") val updatedAt: String? = null,
)

@Serializable
data class Tag(
    val id: Long,
    val name: String,
    val color: String? = null,
)

@Serializable
data class TaskDetail(
    val id: Long,
    val key: String,
    @SerialName("task_number") val taskNumber: Int,
    @SerialName("project_id") val projectId: Long,
    val title: String,
    @SerialName("description_text") val descriptionText: String = "",
    val priority: String = "none",
    val status: Status,
    @SerialName("status_id") val statusId: Long,
    val assignee: UserRef? = null,
    @SerialName("due_date") val dueDate: String? = null,
    val version: Int,
    val subtasks: List<Task> = emptyList(),
    val tags: List<Tag> = emptyList(),
    @SerialName("subtask_total") val subtaskTotal: Int = 0,
    @SerialName("subtask_done") val subtaskDone: Int = 0,
    @SerialName("updated_at") val updatedAt: String? = null,
)

@Serializable
data class Items<T>(val items: List<T> = emptyList())

@Serializable
data class Health(val status: String, val version: String)

@Serializable
data class Ticket(
    val ticket: String,
    @SerialName("expires_in") val expiresIn: Int,
)

@Serializable
data class FieldError(
    val field: String,
    val code: String,
    val detail: String = "",
)

/** Canonical problem+json envelope (ErrorResponse in web/openapi.json). */
@Serializable
data class Problem(
    val type: String? = null,
    val title: String = "",
    val status: Int = 0,
    val detail: String = "",
    val code: String = "",
    val instance: String? = null,
    @SerialName("request_id") val requestId: String? = null,
    val errors: List<FieldError>? = null,
)

/** One JSON configuration for the wire: tolerant of server additions, strict about types. */
object DispatchJson {
    val default: Json = Json {
        ignoreUnknownKeys = true
        explicitNulls = false
        coerceInputValues = true
    }

    /** Tests decode fixtures with this to prove the DTOs cover every fixture field. */
    val strict: Json = Json {
        ignoreUnknownKeys = false
        explicitNulls = false
    }
}
