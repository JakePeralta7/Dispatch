package com.dispatch.mobile.server.net

import java.net.URI
import java.net.URISyntaxException
import java.util.Locale
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/**
 * A validated Dispatch server base: scheme + host + port + optional base path.
 *
 * Normalization rules (EAB-132): http(s) only, no userinfo/query/fragment,
 * trailing slashes dropped, default ports omitted, host lowercased. Cleartext
 * is only accepted for private/lab hosts ([CleartextPolicy]); everything else
 * must be https.
 */
data class ServerUrl(
    val scheme: String,
    val host: String,
    val port: Int,
    val basePath: String = "",
) {
    init {
        require(scheme == "http" || scheme == "https") { "unsupported scheme" }
        require(host.isNotBlank()) { "host is required" }
        require(host.none { it.isWhitespace() || it.code < 0x20 || it.code == 0x7f }) {
            "host contains forbidden characters"
        }
        require(port in 1..65535) { "invalid port" }
        require(basePath.isEmpty() || basePath.startsWith("/")) { "base path must start with /" }
        require(!basePath.endsWith("/")) { "base path must not end with /" }
        require(basePath.none { it.code < 0x20 || it.code == 0x7f }) {
            "base path contains control characters"
        }
    }

    val isCleartext: Boolean get() = scheme == "http"

    /** `scheme://host[:port]`, the value the WebSocket Origin header must equal. */
    val origin: String
        get() {
            val formattedHost = if (host.contains(':') && !host.startsWith("[")) "[$host]" else host
            val defaultPort = if (scheme == "https") 443 else 80
            val portPart = if (port == defaultPort) "" else ":$port"
            return "$scheme://$formattedHost$portPart"
        }

    fun httpUrl(path: String): String {
        require(path.startsWith("/")) { "path must start with /" }
        return origin + basePath + path
    }

    fun webSocketUrl(pathAndQuery: String): String {
        require(pathAndQuery.startsWith("/")) { "path must start with /" }
        val wsScheme = if (scheme == "https") "wss" else "ws"
        val rest = origin.substringAfter("://")
        return "$wsScheme://$rest$basePath$pathAndQuery"
    }

    override fun toString(): String = origin + basePath
}

sealed interface ServerUrlResult {
    data class Valid(val url: ServerUrl) : ServerUrlResult
    data class Invalid(val reason: String) : ServerUrlResult
}

object ServerUrls {
    private val SCHEME = Regex("^[a-zA-Z][a-zA-Z0-9+.-]*://")

    /**
     * Parses user input. A missing scheme is tolerated for convenience:
     * private hosts default to http, everything else to https.
     */
    fun parse(raw: String): ServerUrlResult {
        val input = raw.trim()
        if (input.isEmpty()) return ServerUrlResult.Invalid("Enter the Dispatch server URL.")
        val candidate = if (SCHEME.containsMatchIn(input)) input else {
            val authority = input.substringBefore('/').substringBefore(':')
            val scheme = if (CleartextPolicy.isPrivateHost(authority)) "http" else "https"
            "$scheme://$input"
        }
        val uri = try {
            URI(candidate)
        } catch (_: URISyntaxException) {
            return ServerUrlResult.Invalid("That is not a valid URL.")
        }
        val scheme = uri.scheme?.lowercase(Locale.ROOT)
            ?: return ServerUrlResult.Invalid("That is not a valid URL.")
        if (scheme != "http" && scheme != "https") {
            return ServerUrlResult.Invalid("Only http:// and https:// server URLs are supported.")
        }
        if (uri.userInfo != null) {
            return ServerUrlResult.Invalid("Remove the username and password from the URL.")
        }
        if (uri.query != null || uri.fragment != null) {
            return ServerUrlResult.Invalid("Enter the server base URL without a query string or fragment.")
        }
        val host = uri.host?.lowercase(Locale.ROOT)?.trimEnd('.')
            ?.removePrefix("[")?.removeSuffix("]")
            ?: return ServerUrlResult.Invalid("That URL has no host name.")
        if (host.isBlank()) return ServerUrlResult.Invalid("That URL has no host name.")
        val port = if (uri.port == -1) {
            if (scheme == "https") 443 else 80
        } else {
            uri.port
        }
        if (port !in 1..65535) return ServerUrlResult.Invalid("That port number is not valid.")
        val rawPath = uri.rawPath.orEmpty()
        val path = rawPath.trimEnd('/')
        if (path.split('/').any { it == "." || it == ".." }) {
            return ServerUrlResult.Invalid("The base path must not contain . or .. segments.")
        }
        if (path.any { it.isWhitespace() }) {
            return ServerUrlResult.Invalid("The URL must not contain spaces.")
        }
        val serverUrl = ServerUrl(scheme, host, port, path)
        if (serverUrl.httpUrl("/api/v1/healthz").toHttpUrlOrNull() == null) {
            return ServerUrlResult.Invalid("That does not look like a valid server URL.")
        }
        if (!CleartextPolicy.allows(serverUrl)) {
            return ServerUrlResult.Invalid(
                "Plain http:// is only allowed for private or local network servers. Use https:// for this host.",
            )
        }
        return ServerUrlResult.Valid(serverUrl)
    }
}
