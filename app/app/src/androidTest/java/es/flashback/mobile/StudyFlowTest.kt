package es.flashback.mobile

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import es.flashback.mobile.app.FlashbackApplication
import es.flashback.mobile.app.MainActivity
import es.flashback.mobile.data.remote.decode
import es.flashback.mobile.domain.ReviewSession
import es.flashback.mobile.sync.SyncControl
import es.flashback.mobile.sync.SyncResult
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class StudyFlowTest {
    @get:Rule val rule = createAndroidComposeRule<MainActivity>()
    private fun waitText(text: String) {
        rule.waitUntil(15000) { rule.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty() }
    }

    @Test fun prepareAnswerRotateResumeAndReconcileThroughCompose() = runBlocking {
        val url = InstrumentationRegistry.getArguments().getString("coreUrl")
        assumeTrue("Requiere Core aislado y argumento coreUrl", url != null)
        val app = rule.activity.application as FlashbackApplication
        val repo = app.repository
        repo.connect(url!!, "app-test-review", true, "new")
        assertEquals(SyncResult.SUCCESS, app.sync.sync(true))
        repo.putMeta("syncControl", SyncControl(paused = true, message = "Prueba de respuesta sin envío automático"))

        rule.onNodeWithText("Repasar").performClick()
        rule.onNodeWithText("Preguntas (1–500)").performScrollTo().performTextReplacement("1")
        rule.waitUntil(15000) {
            rule.onAllNodes(hasText("Empezar repaso") and isEnabled()).fetchSemanticsNodes().isNotEmpty()
        }
        rule.onNodeWithText("Empezar repaso").performScrollTo().performClick()
        waitText("Opción 1")
        rule.onNodeWithText("Opción 1").performScrollTo().performClick()
        rule.onNodeWithText("Confirmar respuesta").performScrollTo().performClick()
        rule.waitUntil(15000) { runBlocking { repo.store.outbox().size == 1 } }
        val original = repo.store.outbox().single()
        val snapshot = decode<ReviewSession>(repo.store.session(original.sessionId)!!.json)

        rule.activityRule.scenario.recreate()
        waitText("Ver resultados")
        rule.onNodeWithText("Ver resultados").assertExists()
        assertEquals(original.payload, repo.store.outbox().single().payload)
        assertEquals(snapshot.items, repo.session(snapshot.id).items)
        rule.onNodeWithText("Guardar y salir").performScrollTo().performClick()
        waitText("Continuar mi sesión")
        rule.onNodeWithText("Continuar mi sesión").performScrollTo().performClick()
        waitText("Ver resultados")
        rule.onNodeWithText("Ver resultados").performScrollTo().performClick()
        waitText("Sesión terminada")
        rule.onNodeWithText("Sesión terminada").assertExists()
        rule.onNodeWithText("Sincronizar").performClick()
        rule.onNodeWithText("Sincronizar ahora").performScrollTo().performClick()
        rule.waitUntil(20000) { runBlocking { repo.store.archive(original.id)?.reconciledAt != null } }
        assertTrue(repo.store.outbox().isEmpty())
        assertEquals(original.payload, repo.store.archive(original.id)!!.payload)
    }
}
