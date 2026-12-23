package com.dispatch.mobile.core.security

import android.os.StrictMode
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/**
 * On-device proof that the Keystore-backed sealing works: real AES-256-GCM
 * key, opaque file under noBackupFilesDir, corrupt-file recovery, per-server
 * isolation, and no main-thread Keystore/disk I/O (StrictMode).
 */
@RunWith(AndroidJUnit4::class)
class SealedTokenStoreInstrumentedTest {
    private lateinit var directory: File
    private lateinit var store: SealedTokenStore

    @Before
    fun setUp() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        directory = File(context.noBackupFilesDir, "tokens-test-${UUID.randomUUID()}")
        store = SealedTokenStore(directory)
    }

    @After
    fun tearDown() {
        directory.deleteRecursively()
    }

    private fun sealedFiles(): List<File> =
        directory.listFiles().orEmpty().filter { it.name.endsWith(".bin") }

    @Test
    fun sealsAndUnsealsWithoutPlaintextOnDisk() = runBlocking {
        store.put("server-1", TOKEN)
        assertEquals(TOKEN, store.get("server-1"))
        assertTrue(store.has("server-1"))

        val file = sealedFiles().single()
        assertEquals(directory, file.parentFile)
        val raw = String(file.readBytes(), Charsets.UTF_8)
        assertFalse(raw.contains(TOKEN))
        assertFalse(raw.contains("dsp_"))
    }

    @Test
    fun corruptSealedFileReadsAsSignedOutAndIsRemoved() = runBlocking {
        store.put("server-1", TOKEN)
        val file = sealedFiles().single()
        file.writeBytes(byteArrayOf(1, 2, 3))
        assertNull(store.get("server-1"))
        assertFalse(file.exists())
        assertNull(store.get("server-1"))
    }

    @Test
    fun serversAreIsolatedAndDeleteRemovesOnlyOne() = runBlocking {
        store.put("server-1", TOKEN)
        store.put("server-2", OTHER_TOKEN)
        store.delete("server-1")
        assertNull(store.get("server-1"))
        assertEquals(OTHER_TOKEN, store.get("server-2"))
    }

    @Test
    fun keystoreAndFileIoStayOffTheMainThread() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val violations = AtomicInteger()
        val executor = Executors.newSingleThreadExecutor()
        // StrictMode's thread policy is per-thread, so run the store *from the
        // main thread*: any Keystore or file work that leaked onto it would be
        // reported. (Binder latency to keystore2 itself is not something
        // StrictMode measures; this test covers disk reads/writes on main.)
        instrumentation.runOnMainSync {
            StrictMode.setThreadPolicy(
                StrictMode.ThreadPolicy.Builder()
                    .detectDiskReads()
                    .detectDiskWrites()
                    .penaltyListener(executor) { violations.incrementAndGet() }
                    .build(),
            )
            try {
                runBlocking {
                    store.put("strict", TOKEN)
                    assertEquals(TOKEN, store.get("strict"))
                }
            } finally {
                StrictMode.setThreadPolicy(StrictMode.ThreadPolicy.Builder().permitAll().build())
            }
        }
        executor.shutdown()
        assertTrue(executor.awaitTermination(2, TimeUnit.SECONDS))
        assertEquals(0, violations.get())
    }

    private companion object {
        const val TOKEN = "dsp_instrumentedTestToken123456"
        const val OTHER_TOKEN = "dsp_instrumentedOtherToken654321"
    }
}
