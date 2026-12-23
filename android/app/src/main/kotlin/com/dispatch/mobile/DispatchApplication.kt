package com.dispatch.mobile

import android.app.Application
import android.content.Context
import com.dispatch.mobile.core.security.SealedTokenStore
import com.dispatch.mobile.core.security.TokenStore
import com.dispatch.mobile.server.ServerSession
import com.dispatch.mobile.server.model.DispatchJson
import com.dispatch.mobile.server.net.TransportSecurityInterceptor
import com.dispatch.mobile.server.storage.createServerRegistry
import java.io.File
import java.util.concurrent.TimeUnit
import okhttp3.OkHttpClient

/**
 * Manual dependency graph (no Hilt): one container per Application, features
 * receive only the [ServerSession] (or narrower callbacks) by constructor.
 */
class AppContainer(context: Context) {
    val httpClient: OkHttpClient = OkHttpClient.Builder()
        // A network interceptor runs for every hop, including redirects, so the
        // cleartext guard cannot be bypassed by a redirect to a public http host.
        .addNetworkInterceptor(TransportSecurityInterceptor())
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .build()

    val tokenStore: TokenStore = SealedTokenStore(File(context.noBackupFilesDir, "tokens"))

    val session: ServerSession = ServerSession(
        registry = createServerRegistry(context),
        tokenStore = tokenStore,
        httpClient = httpClient,
        json = DispatchJson.default,
    )
}

class DispatchApplication : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
    }
}
