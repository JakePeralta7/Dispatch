package com.dispatch.mobile.server.contract

import com.dispatch.mobile.server.model.DispatchJson
import com.dispatch.mobile.server.model.Items
import com.dispatch.mobile.server.model.Problem
import com.dispatch.mobile.server.model.Project
import com.dispatch.mobile.server.model.Task
import com.dispatch.mobile.server.model.TaskDetail
import com.dispatch.mobile.server.model.User
import java.io.File
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Contract guard for the hand-written DTOs (the documented M0 fallback for
 * generated models): every consumed schema property and endpoint must still
 * exist in the committed `web/openapi.json`, and every sanitized fixture must
 * use only properties the spec declares. Runs in the normal JVM unit tests,
 * so a server contract change that misses the Android models fails the
 * Android job (the job is path-filtered on web/openapi.json too).
 */
class OpenApiContractTest {
    private val root: File = sequenceOf(
        File("../../web/openapi.json"),
        File("../web/openapi.json"),
        File("web/openapi.json"),
    ).firstOrNull { it.isFile } ?: error("web/openapi.json not found from the test working directory")

    private val spec: JsonObject = DispatchJson.default.parseToJsonElement(root.readText()).jsonObject

    private val manifest: JsonObject = DispatchJson.default
        .parseToJsonElement(
            checkNotNull(javaClass.getResource("/contract/consumed-api.json")).readText(),
        )
        .jsonObject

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
        val schemas = spec.getValue("components").jsonObject.getValue("schemas").jsonObject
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
    fun `fixtures only use properties the spec declares`() {
        val schemas = spec.getValue("components").jsonObject.getValue("schemas").jsonObject
        manifest.getValue("fixtures").jsonObject.forEach { (schemaName, fixtureElement) ->
            val properties = schemas.getValue(schemaName).jsonObject
                .getValue("properties").jsonObject
                .keys
            val fixtureNames = if (fixtureElement is kotlinx.serialization.json.JsonArray) {
                fixtureElement.jsonArray.map { it.jsonPrimitive.content }
            } else {
                listOf(fixtureElement.jsonPrimitive.content)
            }
            fixtureNames.forEach { fixtureName ->
                val fixture = DispatchJson.default
                    .parseToJsonElement(checkNotNull(javaClass.getResource("/$fixtureName")).readText())
                    .jsonObject
                fixture.keys.forEach { key ->
                    assertTrue("$fixtureName has undeclared property $key for $schemaName", key in properties)
                }
            }
        }
    }

    @Test
    fun `fixtures decode into the DTOs the app consumes`() {
        fun resource(name: String): String = checkNotNull(javaClass.getResource("/$name")).readText()
        val user = DispatchJson.default.decodeFromString(User.serializer(), resource("fixtures/me.json"))
        assertEquals("admin", user.username)
        val projects = DispatchJson.default
            .decodeFromString(Items.serializer(Project.serializer()), resource("fixtures/projects.json"))
        assertEquals(2, projects.items.size)
        val tasks = DispatchJson.default
            .decodeFromString(Items.serializer(Task.serializer()), resource("fixtures/tasks.json"))
        assertEquals("EAB-132", tasks.items.single().key)
        val detail = DispatchJson.default
            .decodeFromString(TaskDetail.serializer(), resource("fixtures/task_detail.json"))
        assertEquals(2, detail.version)
        assertEquals("mobile", detail.tags.single().name)
        listOf("401", "409", "422").forEach { code ->
            val problem = DispatchJson.default
                .decodeFromString(Problem.serializer(), resource("fixtures/problem_$code.json"))
            assertEquals(code.toInt(), problem.status)
        }
    }
}
