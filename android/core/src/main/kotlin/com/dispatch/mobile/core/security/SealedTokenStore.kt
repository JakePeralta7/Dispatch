package com.dispatch.mobile.core.security

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.io.File
import java.io.FileOutputStream
import java.security.KeyStore
import java.security.MessageDigest
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/**
 * AndroidKeyStore-backed token sealing.
 *
 * A non-exportable AES-256-GCM key (never leaves the TEE/StrongBox-backed
 * keystore) encrypts each token into `noBackupFilesDir/tokens/<hash>.bin`:
 * `[version=1][12-byte IV][ciphertext+tag]`. File names are a hash of the
 * server id, so a hostile id cannot escape the directory. `noBackupFilesDir`
 * is excluded from both cloud backup and device transfer; the manifest also
 * disables backup. A corrupt or undecryptable file reads as absent and is
 * deleted, which forces a clean re-pair instead of a crash loop.
 */
class SealedTokenStore(private val directory: File) : TokenStore {
    override fun put(serverId: String, token: String) {
        require(serverId.isNotBlank()) { "serverId is required" }
        require(token.isNotBlank()) { "token is required" }
        directory.mkdirs()
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, sealingKey())
        val ciphertext = cipher.doFinal(token.toByteArray(Charsets.UTF_8))
        val target = fileFor(serverId)
        val temporary = File(directory, target.name + ".tmp")
        FileOutputStream(temporary).use { out ->
            out.write(byteArrayOf(VERSION))
            out.write(cipher.iv)
            out.write(ciphertext)
            out.fd.sync()
        }
        if (!temporary.renameTo(target)) {
            temporary.copyTo(target, overwrite = true)
            temporary.delete()
        }
    }

    override fun get(serverId: String): String? {
        val file = fileFor(serverId)
        if (!file.isFile) return null
        return try {
            val bytes = file.readBytes()
            if (bytes.size <= 1 + IV_LENGTH || bytes[0] != VERSION) {
                file.delete()
                return null
            }
            val iv = bytes.copyOfRange(1, 1 + IV_LENGTH)
            val ciphertext = bytes.copyOfRange(1 + IV_LENGTH, bytes.size)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, sealingKey(), javax.crypto.spec.GCMParameterSpec(TAG_BITS, iv))
            String(cipher.doFinal(ciphertext), Charsets.UTF_8)
        } catch (_: Exception) {
            // Wrong key (app data restored from another device), corruption or
            // a revoked key: treat as signed out and remove the unusable file.
            file.delete()
            null
        }
    }

    override fun delete(serverId: String) {
        fileFor(serverId).delete()
    }

    override fun has(serverId: String): Boolean = fileFor(serverId).isFile

    private fun fileFor(serverId: String): File {
        val digest = MessageDigest.getInstance("SHA-256")
            .digest(serverId.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
        return File(directory, digest.take(32) + ".bin")
    }

    private fun sealingKey(): SecretKey {
        val keyStore = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (keyStore.getEntry(KEY_ALIAS, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build(),
        )
        return generator.generateKey()
    }

    private companion object {
        const val KEYSTORE = "AndroidKeyStore"
        const val KEY_ALIAS = "dispatch_token_sealing_v1"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_LENGTH = 12
        const val TAG_BITS = 128
        const val VERSION: Byte = 1
    }
}
