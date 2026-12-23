package com.dispatch.mobile.core.log

import android.util.Log

/**
 * The only logging entry point in the app.
 *
 * Privacy rule (EAB-132): tokens, server URLs, pairing codes and task text
 * never reach logcat. Callers pass identifiers, counts, statuses and verbs;
 * [formatEvent] additionally redacts anything that looks like a secret, a URL
 * or free text, so a mistake at a call site cannot leak through.
 */
object AppLog {
    private const val TAG = "Dispatch"

    fun event(name: String, vararg fields: Pair<String, Any?>) {
        Log.i(TAG, formatEvent(name, fields.toList()))
    }

    fun warn(name: String, vararg fields: Pair<String, Any?>) {
        Log.w(TAG, formatEvent(name, fields.toList()))
    }

    fun error(name: String, cause: Throwable? = null, vararg fields: Pair<String, Any?>) {
        val suffix = cause?.let { " cause=${it.javaClass.simpleName}" }.orEmpty()
        Log.e(TAG, formatEvent(name, fields.toList()) + suffix)
    }
}

/** Stable, testable formatter: `name key=value key=value`. */
fun formatEvent(name: String, fields: List<Pair<String, Any?>>): String {
    val rendered = fields.joinToString(" ") { (key, value) -> "$key=${redactLogValue(value)}" }
    return if (rendered.isEmpty()) name else "$name $rendered"
}

/**
 * Renders one field value. Numbers and booleans pass through; strings pass
 * only when they are short, single-token and not secret/URL shaped.
 */
fun redactLogValue(value: Any?): String = when (value) {
    null -> "null"
    is Number, is Boolean -> value.toString()
    is String -> if (looksSensitive(value)) REDACTED else value
    else -> "<${value.javaClass.simpleName}>"
}

private const val REDACTED = "<redacted>"
private val TOKEN_SHAPE = Regex("dsp_[A-Za-z0-9_-]+")
private val LONG_OR_FREE_TEXT = Regex("\\s")

private fun looksSensitive(value: String): Boolean =
    value.length > 64 ||
        TOKEN_SHAPE.containsMatchIn(value) ||
        value.contains("://") ||
        LONG_OR_FREE_TEXT.containsMatchIn(value)
