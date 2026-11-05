package es.flashback.mobile

import es.flashback.mobile.data.remote.*
import io.ktor.client.*
import io.ktor.client.engine.mock.*
import io.ktor.http.*
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class HttpTest {
    @Test fun getRetriesClosedConnectionOnceAndPostKeepsOriginalFailure() = runBlocking {
        var gets = 0
        val get = CoreApi("https://test.invalid","token",HttpClient(MockEngine {
            if (gets++ == 0) throw java.io.EOFException("idle connection closed")
            respond(fixture("mobile-api-examples.json").getValue("overview").toString())
        }))
        get.overview().validate()
        assertEquals(2,gets)
        var posts = 0
        val post = CoreApi("https://test.invalid","token",HttpClient(MockEngine {
            posts++; throw java.io.EOFException("ACK lost")
        }))
        try { post.request("/review-groups",HttpMethod.Post); fail("writes must not be repeated") }
        catch (e: ApiError) { assertEquals("connection_interrupted",e.code) }
        assertEquals(1,posts)
    }
    @Test fun credentialsDoNotFollowRedirectOrAppearInErrors() = runBlocking {
        var calls = 0
        val client = HttpClient(MockEngine { request ->
            calls++; assertEquals("TOP-SECRET", request.headers["X-Device-Token"])
            respond("{\"detail\":\"TOP-SECRET\"}", HttpStatusCode.Unauthorized)
        }) { followRedirects = false }
        try { CoreApi("https://test.invalid/api","TOP-SECRET",client).overview(); fail("must reject") }
        catch(e: ApiError) { assertEquals(401,e.status); assertFalse(e.message!!.contains("TOP-SECRET")); assertFalse(e.toString().contains("TOP-SECRET")) }
        assertEquals(1,calls)
    }
    @Test fun retryAfterAnd422IndicesAreParsed() = runBlocking {
        val unavailable = CoreApi("https://test.invalid","token",HttpClient(MockEngine { respond("{\"detail\":{\"code\":\"storage_unavailable\"}}",HttpStatusCode.ServiceUnavailable,headersOf(HttpHeaders.RetryAfter,"120")) }))
        try { unavailable.overview(); fail("must fail") } catch(e: ApiError) { assertEquals(120000,e.retryAfterMs); assertEquals("storage_unavailable",e.code) }
        val invalid = CoreApi("https://test.invalid","token",HttpClient(MockEngine { respond("{\"detail\":[{\"loc\":[\"body\",\"reviews\",2,\"reviewed_at\"]}]}",HttpStatusCode.UnprocessableEntity) }))
        try { invalid.overview(); fail("must fail") } catch(e: ApiError) { assertEquals(setOf(2),e.invalidIndices) }
    }
    @Test fun malformedAndIncompatibleSuccessfulPagesAreRejected() = runBlocking {
        for (text in listOf("{}", "invalid", "null")) {
            val api=CoreApi("https://test.invalid","token",HttpClient(MockEngine { respond(text) }))
            try { api.page(true,null); fail("must reject") } catch (_: ProtocolException) { }
        }
    }
    @Test fun endpointAcceptsHttpAndWarnsAboutPublicDestinations() {
        assertEquals("https://example.com/api", normalizeEndpoint("https://EXAMPLE.com/api/", false))
        assertEquals("http://192.168.1.2", normalizeEndpoint("http://192.168.1.2", false))
        for (url in listOf("/api", "https://secret@example.com", "https://example.com?token=secret")) assertThrows(IllegalArgumentException::class.java) { normalizeEndpoint(url, false) }
        listOf("localhost", "127.0.0.2", "10.1.2.3", "172.31.0.1", "192.168.0.1", "100.127.2.1", "host.local", "::1").forEach { assertTrue(it, isPrivateOrTailnet(it)) }
        listOf("example.com", "172.32.0.1", "100.128.0.1", "1.1.1.1").forEach { assertFalse(it, isPrivateOrTailnet(it)) }
    }
    @Test fun tlsFailureIsVisibleWithoutExposingRemoteError() = runBlocking {
        val api=CoreApi("https://test.invalid","TOP-SECRET",HttpClient(MockEngine { throw javax.net.ssl.SSLHandshakeException("TOP-SECRET") }))
        try { api.overview(); fail("must reject") } catch (e: ApiError) { assertEquals("tls_failure",e.code); assertTrue(e.message!!.contains("TLS")); assertFalse(e.message!!.contains("TOP-SECRET")) }
    }
}
