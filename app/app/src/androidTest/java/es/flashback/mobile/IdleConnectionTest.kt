package es.flashback.mobile

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import es.flashback.mobile.data.remote.CoreApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class IdleConnectionTest {
    @Test fun getRecoversAfterCoreClosesIdleKeepAliveConnection() = runBlocking {
        val url = InstrumentationRegistry.getArguments().getString("coreUrl")
        assumeTrue("Requiere Core aislado y argumento coreUrl", url != null)
        val api = CoreApi(url!!,"app-test-review")
        api.overview().validate()
        delay(7000)
        api.overview().validate()
    }
}
