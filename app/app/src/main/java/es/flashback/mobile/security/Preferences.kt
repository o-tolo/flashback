package es.flashback.mobile.security

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import androidx.datastore.preferences.core.*
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.*
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

private val Context.preferences by preferencesDataStore("settings")
data class Settings(val endpoint: String = "", val serverId: String = "", val theme: String = "system", val sessionSize: Int = 20, val debugHttp: Boolean = false, val reducedMotion: Boolean = false, val courseSlugs: List<String> = emptyList(), val groupIds: List<Long> = emptyList())
class Preferences(private val context: Context) {
    private val endpoint = stringPreferencesKey("endpoint"); private val server = stringPreferencesKey("serverId")
    private val theme = stringPreferencesKey("theme"); private val size = intPreferencesKey("sessionSize")
    private val http = booleanPreferencesKey("debugHttp"); private val motion = booleanPreferencesKey("reducedMotion")
    private val courses = stringSetPreferencesKey("courseSlugs"); private val groups = stringSetPreferencesKey("groupIds")
    val flow: Flow<Settings> = context.preferences.data.map { Settings(it[endpoint] ?: "", it[server] ?: "", it[theme] ?: "system", it[size] ?: 20, it[http] ?: false, it[motion] ?: false, it[courses]?.sorted() ?: emptyList(), it[groups]?.mapNotNull(String::toLongOrNull)?.sorted() ?: emptyList()) }
    suspend fun get(): Settings = flow.first()
    suspend fun connection(url: String, id: String, allowHttp: Boolean) { context.preferences.edit { it[endpoint] = url; it[server] = id; it[http] = allowHttp } }
    suspend fun appearance(value: String, sessionSize: Int, reducedMotion: Boolean) { require(value in listOf("system", "light", "dark")); context.preferences.edit { it[theme] = value; it[size] = sessionSize.coerceIn(1,500); it[motion] = reducedMotion } }
    suspend fun filters(courseSlugs: List<String>, groupIds: List<Long>) { context.preferences.edit { it[courses] = courseSlugs.toSet(); it[groups] = groupIds.map(Long::toString).toSet() } }
}
interface TokenStore {
    fun save(server: String, token: String)
    fun read(server: String): String?
    fun forget(server: String)
}
class TokenVault(context: Context) : TokenStore {
    private val folder = context.noBackupFilesDir
    private fun file(server: String) = AtomicFile(File(folder, "review-$server.enc"))
    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return (ks.getKey("flashback-review-v1", null) as? SecretKey) ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder("flashback-review-v1", KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT).setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
        }.generateKey()
    }
    @Synchronized override fun save(server: String, token: String) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
        val bytes = cipher.iv + cipher.doFinal(token.toByteArray(Charsets.UTF_8))
        val target = file(server); val stream = target.startWrite()
        try { stream.write(bytes); target.finishWrite(stream) } catch (e: Exception) { target.failWrite(stream); throw e }
    }
    @Synchronized override fun read(server: String): String? {
        if (server.isEmpty() || !file(server).baseFile.exists()) return null
        try {
            val bytes = file(server).readFully(); require(bytes.size > 28)
            return Cipher.getInstance("AES/GCM/NoPadding").run { init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes.copyOfRange(0,12))); String(doFinal(bytes.copyOfRange(12,bytes.size)), Charsets.UTF_8) }
        } catch (_: Exception) { throw IllegalStateException("No se puede abrir la credencial del Keystore. Vuelve a conectar con tu token; las respuestas se conservan.") }
    }
    @Synchronized override fun forget(server: String) { if (server.isNotEmpty()) file(server).delete() }
}
