package com.dispatch.mobile.server.net

import java.io.IOException
import java.util.Locale
import okhttp3.Interceptor
import okhttp3.Response

/**
 * Cleartext policy for a self-hosted server.
 *
 * Android's network security config cannot express address ranges, so the
 * manifest permits cleartext and this policy (plus [TransportSecurityInterceptor])
 * refuses it for anything that is not a private/lab host:
 * RFC1918, loopback, link-local, CGNAT/Tailscale 100.64/10, IPv6 ULA/link-local,
 * and `.local`/`.ts.net`/`.netbird.*`/`.home.arpa`/`.internal` names.
 */
object CleartextPolicy {
    private val PRIVATE_SUFFIXES = listOf(
        ".local",
        ".ts.net",
        ".home.arpa",
        ".internal",
        ".lan",
        ".netbird.cloud",
        ".netbird.io",
    )

    fun allows(url: ServerUrl): Boolean = !url.isCleartext || isPrivateHost(url.host)

    fun isPrivateHost(rawHost: String): Boolean {
        val host = rawHost.trim().lowercase(Locale.ROOT)
            .removePrefix("[")
            .removeSuffix("]")
            .trimEnd('.')
        if (host.isEmpty()) return false
        if (host == "localhost" || host.endsWith(".localhost")) return true
        parseIpv4(host)?.let { return isPrivateIpv4(it) }
        if (host.contains(':')) return isPrivateIpv6(host)
        return PRIVATE_SUFFIXES.any { host.endsWith(it) }
    }

    private fun parseIpv4(host: String): IntArray? {
        val parts = host.split('.')
        if (parts.size != 4) return null
        val octets = IntArray(4)
        for ((index, part) in parts.withIndex()) {
            val value = part.toIntOrNull() ?: return null
            if (value !in 0..255) return null
            octets[index] = value
        }
        return octets
    }

    private fun isPrivateIpv4(octets: IntArray): Boolean {
        val (a, b) = octets[0] to octets[1]
        return a == 10 ||                                                    // RFC1918
            a == 127 ||                                                      // loopback
            (a == 172 && b in 16..31) ||                                      // RFC1918
            (a == 192 && b == 168) ||                                         // RFC1918
            (a == 169 && b == 254) ||                                         // link-local
            (a == 100 && b in 64..127) ||                                     // CGNAT / Tailscale
            (a == 0 && b == 0)                                                // unspecified
    }

    private fun isPrivateIpv6(host: String): Boolean {
        val firstGroup = host.substringBefore(':')
        if (host == "::1" || host == "::") return true
        if (host.startsWith("fe80")) return true                                  // link-local
        val value = firstGroup.toIntOrNull(16) ?: return false
        return value and 0xfe00 == 0xfc00                                         // ULA fc00::/7
    }
}

/** Defense in depth: refuses cleartext to a non-private host even if a URL slips through. */
class TransportSecurityInterceptor : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val url = chain.request().url
        if (!url.isHttps && !CleartextPolicy.isPrivateHost(url.host)) {
            // Deliberately no URL in the message: it would leak a host into logs.
            throw IOException("Cleartext HTTP is only allowed to private or local network hosts")
        }
        return chain.proceed(chain.request())
    }
}
