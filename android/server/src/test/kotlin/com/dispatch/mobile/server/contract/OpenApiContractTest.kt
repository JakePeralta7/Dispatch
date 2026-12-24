package com.dispatch.mobile.server.contract

import com.dispatch.mobile.server.model.DispatchJson
import com.dispatch.mobile.server.model.Items
import com.dispatch.mobile.server.model.Problem
import com.dispatch.mobile.server.model.Project
import com.dispatch.mobile.server.model.Task
import com.dispatch.mobile.server.model.TaskDetail
import com.dispatch.mobile.server.model.User
import java.io.File
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Contract guard for the hand-written DTOs (the documented M0 fallback for
 * generated models): every consumed schema property and endpoint must still
 * exist in the committed `contracts/openapi-v1.json`, and every sanitized fixture is
 * validated recursively against its OpenAPI schema (nested objects, arrays,
 * `$ref`, `anyOf`, primitive types) before it is decoded into the DTOs. Runs
 * in the normal JVM unit tests, so a server contract change that misses the
 * Android models fails the Android job (which is path-filtered on
 * contracts/openapi-v1.json too).
 */
class OpenApiContractTest {
    private val root: File = sequenceOf(
        File("../../contracts/openapi-v1.json"),
        File("../contracts/openapi-v1.json"),
        File("contracts/openapi-v1.json"),
    ).firstOrNull { it.isFile } ?: error("contracts/openapi-v1.json not found from the test working directory")

    private val spec: JsonObject = DispatchJson.default.parseToJsonElement(root.readText()).jsonObject

    private val manifest: JsonObject = DispatchJson.default
        .parseToJsonElement(
            checkNotNull(javaClass.getResource("/contract/consumed-api.json")).readText(),
        )
        .jsonObject

    private val schemas: JsonObject
        get() = spec.getValue("components").jsonObject.getValue("schemas").jsonObject

    private fun resource(name: String): JsonElement =
        DispatchJson.default.parseToJsonElement(
            checkNotNull(javaClass.getResource("/$name")).readText(),
        )

    @Test
    fun `every consumed endpoint still exists`() {
        val paths = spec.getValue("paths").jsonObject
        manifest.getValue("paths").jsonArray.forEach { element ->
            val path = element.jsonPrimitive.content
            assertTrue("OpenAPI lost path $path", paths.containsKey(path))
        }
    }

    @Test
    fun `every consumed property still exists in its schema`() {
        manifest.getValue("schemas").jsonObject.forEach { (schemaName, propertiesElement) ->
            val schema = schemas[schemaName]?.jsonObject
                ?: error("OpenAPI lost schema $schemaName")
            val properties = schema["properties"]?.jsonObject ?: error("$schemaName has no properties")
            propertiesElement.jsonArray.forEach { property ->
                val name = property.jsonPrimitive.content
                assertTrue("$schemaName lost property $name", properties.containsKey(name))
            }
        }
    }

    @Test
    fun `fixtures match their OpenAPI schemas recursively`() {
        manifest.getValue("fixtures").jsonObject.forEach { (schemaName, fixtureElement) ->
            val schema = schemas.getValue(schemaName).jsonObject
            fixtureNames(fixtureElement).forEach { fixtureName ->
                val errors = mutableListOf<String>()
                validate(schema, resource(fixtureName), fixtureName, errors)
                assertTrue("$fixtureName violates $schemaName: $errors", errors.isEmpty())
            }
        }
    }

    @Test
    fun `health fixture matches the free-form healthz response schema`() {
        val schema = spec.getValue("paths").jsonObject
            .getValue("/api/v1/healthz").jsonObject
            .getValue("get").jsonObject
            .getValue("responses").jsonObject
            .getValue("200").jsonObject
            .getValue("content").jsonObject
            .getValue("application/json").jsonObject
            .getValue("schema").jsonObject
        val errors = mutableListOf<String>()
        validate(schema, resource("fixtures/health.json"), "fixtures/health.json", errors)
        assertTrue("health fixture violates the healthz schema: $errors", errors.isEmpty())
    }

    @Test
    fun `fixtures decode into the DTOs the app consumes`() {
        val user = DispatchJson.default.decodeFromString(User.serializer(), resource("fixtures/me.json").toString())
        assertEquals("admin", user.username)
        val projects = DispatchJson.default
            .decodeFromString(Items.serializer(Project.serializer()), resource("fixtures/projects.json").toString())
        assertEquals(2, projects.items.size)
        val tasks = DispatchJson.default
            .decodeFromString(Items.serializer(Task.serializer()), resource("fixtures/tasks.json").toString())
        assertEquals("EAB-132", tasks.items.single().key)
        val detail = DispatchJson.default
            .decodeFromString(TaskDetail.serializer(), resource("fixtures/task_detail.json").toString())
        assertEquals(2, detail.version)
        assertEquals("mobile", detail.tags.single().name)
        listOf("401", "409", "422").forEach { code ->
            val problem = DispatchJson.default
                .decodeFromString(Problem.serializer(), resource("fixtures/problem_$code.json").toString())
            assertEquals(code.toInt(), problem.status)
        }
    }

    private fun fixtureNames(element: JsonElement): List<String> =
        if (element is JsonArray) {
            element.jsonArray.map { it.jsonPrimitive.content }
        } else {
            listOf(element.jsonPrimitive.content)
        }

    /** Small OpenAPI 3.1 validator for the subset this spec uses. */
    private fun validate(
        schema: JsonObject,
        value: JsonElement,
        location: String,
        errors: MutableList<String>,
    ) {
        (schema["\$ref"] as? JsonPrimitive)?.let { ref ->
            val name = ref.content.substringAfterLast('/')
            validate(schemas.getValue(name).jsonObject, value, location, errors)
            return
        }
        (schema["anyOf"] as? JsonArray)?.let { anyOf ->
            val matched = anyOf.any { branch ->
                val branchErrors = mutableListOf<String>()
                validate(branch.jsonObject, value, location, branchErrors)
                branchErrors.isEmpty()
            }
            if (!matched) errors += "$location matches no anyOf branch"
            return
        }
        when (schema["type"]?.jsonPrimitive?.content) {
            "object" -> {
                if (value !is JsonObject) {
                    errors += "$location expected an object"
                    return
                }
                val properties = schema["properties"] as? JsonObject
                val additional = schema["additionalProperties"]
                value.forEach { (key, child) ->
                    val propertySchema = properties?.get(key) as? JsonObject
                    when {
                        propertySchema != null -> validate(propertySchema, child, "$location.$key", errors)
                        additional is JsonObject -> validate(additional, child, "$location.$key", errors)
                        additional is JsonPrimitive && additional.content == "true" -> Unit
                        properties != null -> errors += "$location.$key is not declared"
                    }
                }
                (schema["required"] as? JsonArray)?.forEach { required ->
                    val name = required.jsonPrimitive.content
                    if (!value.containsKey(name)) errors += "$location is missing required '$name'"
                }
            }
            "array" -> {
                if (value !is JsonArray) {
                    errors += "$location expected an array"
                    return
                }
                val items = schema["items"] as? JsonObject
                if (items != null) {
                    value.forEachIndexed { index, child -> validate(items, child, "$location[$index]", errors) }
                }
            }
            "string" -> if (value !is JsonPrimitive || !value.isString) {
                errors += "$location expected a string"
            }
            "integer" -> if (value !is JsonPrimitive || value.isString || value.content.toLongOrNull() == null) {
                errors += "$location expected an integer"
            }
            "number" -> if (value !is JsonPrimitive || value.isString || value.content.toDoubleOrNull() == null) {
                errors += "$location expected a number"
            }
            "boolean" -> if (value !is JsonPrimitive || value.isString || value.content !in setOf("true", "false")) {
                errors += "$location expected a boolean"
            }
            "null" -> if (value != JsonNull) errors += "$location expected null"
            else -> Unit // free-form (no type) or unsupported keyword: nothing to check
        }
        if (value is JsonPrimitive && !(value is JsonNull)) {
            (schema["enum"] as? JsonArray)?.let { allowed ->
                if (allowed.none { it == value }) {
                    errors += "$location '$value' is not in the enum $allowed"
                }
            }
            val format = schema["format"]?.jsonPrimitive?.content
            if (value.isString && format != null) {
                val invalid = when (format) {
                    "date" -> runCatching { java.time.LocalDate.parse(value.content) }.isFailure
                    "date-time" -> runCatching { java.time.OffsetDateTime.parse(value.content) }.isFailure
                    else -> false
                }
                if (invalid) errors += "$location '$value' is not a valid $format"
            }
        }
    }

    @Test
    fun `validator rejects a missing required field and an invalid enum`() {
        val schema = DispatchJson.default.parseToJsonElement(
            """{"type":"object","required":["id"],"properties":{
               "id":{"type":"integer"},
               "priority":{"type":"string","enum":["low","high"]}}}""",
        ).jsonObject
        val errors = mutableListOf<String>()
        validate(schema, DispatchJson.default.parseToJsonElement("""{"priority":"urgent"}"""), "sample", errors)
        assertTrue("errors=$errors", errors.any { it.contains("required 'id'") })
        assertTrue("errors=$errors", errors.any { it.contains("enum") })

        val valid = mutableListOf<String>()
        validate(schema, DispatchJson.default.parseToJsonElement("""{"id":1,"priority":"low"}"""), "sample", valid)
        assertTrue("errors=$valid", valid.isEmpty())
    }
}
