package es.flashback.mobile.data.remote

import es.flashback.mobile.domain.FSRS_VERSION
import io.ktor.client.*
import io.ktor.client.engine.okhttp.*
import io.ktor.client.plugins.*
import io.ktor.client.request.*
import io.ktor.client.statement.*
import io.ktor.http.*
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.json.*
import java.net.URI
import java.time.*
import java.time.format.DateTimeFormatter

class ApiError(val status: Int, val code: String = "", val retryAfterMs: Long = 0, val invalidIndices: Set<Int> = emptySet()) : Exception(when {
    status == 0 && code == "tls_failure" -> "No se puede validar la conexión TLS del Core. Comprueba el certificado y el nombre del servidor. Las respuestas siguen guardadas."
    status == 0 -> "Core inaccesible. Comprueba red, URL y certificado. Puedes usar el catálogo local."
    status == 401 -> "Token desconocido o revocado. Vuelve a conectar; tus respuestas siguen guardadas."
    status == 403 -> "El token no tiene permisos para esta operación."
    status == 409 && code == "scheduler_version_unavailable" -> "Core no dispone de la versión del scheduler. Repara el servidor; las respuestas se conservan."
    status == 422 -> "Core rechazó los datos. Comprueba el reloj y exporta la respuesta original."
    status == 503 -> "Almacenamiento del Core no disponible. Se reintentará con los mismos UUID."
    status == 409 -> "Operación incompatible: nombre duplicado, grupo protegido o asignaturas sin reasignar."
    else -> "Error HTTP $status. No se ha confirmado la operación."
})
fun normalizeEndpoint(value: String, debugHttp: Boolean): String {
    val uri = try { URI(value.trim()).normalize() } catch (_: Exception) { throw IllegalArgumentException("Introduce una URL absoluta HTTP(S).") }
    require(uri.isAbsolute && uri.scheme in listOf("https", "http") && !uri.host.isNullOrEmpty() && uri.userInfo == null && uri.rawQuery == null && uri.rawFragment == null) { "Usa una URL absoluta HTTP(S), sin credenciales, parámetros ni fragmentos." }
    return URI(uri.scheme.lowercase(), null, uri.host.lowercase(), uri.port, uri.path.trimEnd('/'), null, null).toASCIIString()
}
class CoreApi(val endpoint: String, private val token: String, private val client: HttpClient = transport) {
    companion object {
        val transport = HttpClient(OkHttp) {
            followRedirects = false
            install(HttpTimeout) { requestTimeoutMillis = 15000; connectTimeoutMillis = 10000; socketTimeoutMillis = 15000 }
            engine { config { followRedirects(false); followSslRedirects(false); retryOnConnectionFailure(false) } }
        }
    }
    suspend fun request(path: String, method: HttpMethod = HttpMethod.Get, body: JsonElement? = null): JsonElement {
        try { return requestOnce(path,method,body) }
        catch (e: ApiError) {
            // Reintentamos un GET si el servidor cerró la conexión reutilizada, sin repetir escrituras.
            if (method == HttpMethod.Get && e.status == 0 && e.code == "connection_interrupted") return requestOnce(path,method,body)
            throw e
        }
    }
    private suspend fun requestOnce(path: String, method: HttpMethod, body: JsonElement?): JsonElement {
        try {
            val response = client.request(endpoint + path) {
                this.method = method
                header("X-Device-Token", token)
                header(HttpHeaders.CacheControl, "no-store")
                if (body != null) { contentType(ContentType.Application.Json); setBody(body.toString()) }
            }
            val raw = response.bodyAsText()
            val json = try { wire.parseToJsonElement(raw) } catch (_: Exception) { JsonNull }
            if (response.status.value !in 200..299) {
                val detail = (json as? JsonObject)?.get("detail")
                val code = (detail as? JsonObject)?.get("code")?.jsonPrimitive?.contentOrNull ?: ""
                val retry = response.headers[HttpHeaders.RetryAfter]?.let { text -> text.toLongOrNull()?.let { it.coerceIn(0,Long.MAX_VALUE / 1000) * 1000 } ?: runCatching { Duration.between(Instant.now(), ZonedDateTime.parse(text, DateTimeFormatter.RFC_1123_DATE_TIME).toInstant()).toMillis().coerceAtLeast(0) }.getOrDefault(0) } ?: 0
                val invalid = (detail as? JsonArray)?.mapNotNull { error ->
                    val loc = (error as? JsonObject)?.get("loc") as? JsonArray
                    if (loc?.getOrNull(0)?.jsonPrimitive?.content == "body" && loc.getOrNull(1)?.jsonPrimitive?.content == "reviews") loc.getOrNull(2)?.jsonPrimitive?.intOrNull else null
                }?.toSet() ?: emptySet()
                throw ApiError(response.status.value, code, retry, invalid)
            }
            return json
        } catch (e: CancellationException) { throw e }
        catch (e: ApiError) { throw e }
        catch (e: Exception) {
            val causes = generateSequence<Throwable>(e) { it.cause }.take(10).toList()
            val tls = causes.any { it is javax.net.ssl.SSLException }
            val interrupted = causes.any { it is java.io.EOFException || it is java.net.SocketException }
            throw ApiError(0, if (tls) "tls_failure" else if (interrupted) "connection_interrupted" else "network_unavailable")
        }
    }
    suspend inline fun <reified T> parsed(path: String, method: HttpMethod = HttpMethod.Get, body: JsonElement? = null): T = try { wire.decodeFromJsonElement<T>(request(path, method, body)) } catch (e: ApiError) { throw e } catch (e: CancellationException) { throw e } catch (_: Exception) { throw ProtocolException() }
    private fun validated(block: () -> Unit) { try { block() } catch (_: Exception) { throw ProtocolException() } }
    suspend fun page(bootstrap: Boolean, cursor: String?): SyncPage = parsed<SyncPage>((if (bootstrap) "/sync/bootstrap" else "/sync/changes") + "?limit=100&scheduler_version=$FSRS_VERSION" + (cursor?.let { "&cursor=${it.encodeURLParameter()}" } ?: "")).also { validated { it.validate() } }
    suspend fun flag(payload: FlagPayload): FlagOutcome = parsed("/flags", HttpMethod.Post, wire.encodeToJsonElement(payload))
    suspend fun overview(): Overview = parsed<Overview>("/stats/overview").also { validated { it.validate() } }
    suspend fun streak(): Streak = parsed<Streak>("/stats/streak").also { validated { it.validate() } }
    suspend fun reviews(payloads: List<ReviewPayload>): List<Outcome> = parsed<Outcomes>("/reviews", HttpMethod.Post, wire.encodeToJsonElement(ReviewBatch(payloads))).outcomes.also { it.forEach(Outcome::validate) }
}

fun isPrivateOrTailnet(host: String): Boolean {
    val value = host.lowercase().trimEnd('.').removePrefix("[").removeSuffix("]")
    if (value == "localhost" || value == "::1" || value.endsWith(".local")) return true
    val parts = value.split('.')
    if (parts.size != 4) return false
    val octets = parts.map { it.toIntOrNull() ?: return false }
    if (octets.any { it !in 0..255 }) return false
    return octets[0] == 127 || octets[0] == 10 || (octets[0] == 172 && octets[1] in 16..31) || (octets[0] == 192 && octets[1] == 168) || (octets[0] == 100 && octets[1] in 64..127)
}
