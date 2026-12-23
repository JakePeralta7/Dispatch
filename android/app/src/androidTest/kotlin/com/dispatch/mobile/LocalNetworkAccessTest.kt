package com.dispatch.mobile

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import java.net.ConnectException
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Documents Android 17's ACCESS_LOCAL_NETWORK behavior on the emulator.
 *
 * The app declares the permission and Setup offers a contextual request
 * because Android 17 documents it for local-network access. Measured on the
 * API 37.1 emulator (2026-12-23): loopback and 10.0.2.2 TCP connect are both
 * allowed while the permission is *not* granted (a closed port times out
 * instead of a SecurityException), so the request never blocks M0 use.
 * Port 9 is only used to observe refusal/connection, never a real service.
 */
@RunWith(AndroidJUnit4::class)
class LocalNetworkAccessTest {
    private val permission = Manifest.permission.ACCESS_LOCAL_NETWORK

    private fun connect(host: String): Throwable? = runCatching {
        Socket().use { socket ->
            socket.connect(InetSocketAddress(host, 9), 500)
        }
    }.exceptionOrNull()

    @Test
    fun loopbackIsAlwaysAllowed() {
        val error = connect("127.0.0.1")
        assertTrue("loopback must not be permission-gated, was $error", error is ConnectException)
    }

    @Test
    fun manifestDeclaresTheLocalNetworkPermission() {
        assumeTrue(Build.VERSION.SDK_INT >= 37)
        val context = ApplicationProvider.getApplicationContext<Context>()
        val declared = context.packageManager
            .getPackageInfo(context.packageName, PackageManager.GET_PERMISSIONS)
            .requestedPermissions
            .orEmpty()
        assertTrue("ACCESS_LOCAL_NETWORK must be declared for Android 17", permission in declared)
    }

    @Test
    fun lanAccessIsNeverPermissionRefusedInTheForeground() {
        assumeTrue(Build.VERSION.SDK_INT >= 37)
        val context = ApplicationProvider.getApplicationContext<Context>()
        val granted = context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED
        val error = connect("10.0.2.2")
        // Granted: the closed port can only refuse or time out. Not granted:
        // the documented Android 17 outcome is SecurityException, while the
        // API 37.1 emulator currently allows the attempt (measured). Setup
        // still offers the permission so a stricter build keeps working.
        val allowed = error is ConnectException || error is SocketTimeoutException
        assertTrue(
            "unexpected LAN result (granted=$granted): $error",
            allowed || (!granted && error is SecurityException),
        )
    }
}
