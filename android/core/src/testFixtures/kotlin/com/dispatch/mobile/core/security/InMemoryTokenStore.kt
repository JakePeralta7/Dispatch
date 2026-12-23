package com.dispatch.mobile.core.security

/** JVM-test fake for [TokenStore]; never shipped in the app. */
class InMemoryTokenStore(initial: Map<String, String> = emptyMap()) : TokenStore {
    private val tokens = LinkedHashMap(initial)

    override fun put(serverId: String, token: String) {
        tokens[serverId] = token
    }

    override fun get(serverId: String): String? = tokens[serverId]

    override fun delete(serverId: String) {
        tokens.remove(serverId)
    }

    override fun has(serverId: String): Boolean = tokens.containsKey(serverId)
}
