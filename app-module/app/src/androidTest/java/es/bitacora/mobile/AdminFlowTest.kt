package es.bitacora.mobile

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import es.bitacora.mobile.app.BitacoraApplication
import es.bitacora.mobile.app.MainActivity
import es.bitacora.mobile.data.remote.Group
import es.bitacora.mobile.data.remote.Course
import es.bitacora.mobile.data.remote.decode
import es.bitacora.mobile.data.repository.Repository
import es.bitacora.mobile.domain.ReplicaMeta
import es.bitacora.mobile.sync.SyncResult
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class AdminFlowTest {
    @get:Rule val rule = createAndroidComposeRule<MainActivity>()

    private fun groups(repo: Repository): List<Group> = runBlocking {
        val meta = repo.meta<ReplicaMeta>("replica")!!
        repo.store.records(meta.activeGeneration).filter { it.entity == "review_group" && !it.deleted }.map { decode(it.json!!) }
    }
    private fun courseGroup(repo: Repository): Long = runBlocking {
        val meta = repo.meta<ReplicaMeta>("replica")!!
        decode<Course>(repo.store.record(meta.activeGeneration,"course","11")!!.json!!).review_group_id
    }
    private fun openAdmin() {
        rule.onNodeWithText("Token admin temporal").performScrollTo().performTextReplacement("app-test-admin")
        rule.onNodeWithText("Abrir administración").performScrollTo().performClick()
    }
    private fun waitReady() {
        rule.waitUntil(15000) {
            rule.onAllNodesWithContentDescription("Guardando operación").fetchSemanticsNodes().isEmpty()
        }
    }

    @Test fun adminCrudCourseMoveAndTokenForgottenAfterRecreation() = runBlocking {
        val url = InstrumentationRegistry.getArguments().getString("coreUrl")
        assumeTrue("Requiere Core aislado y argumento coreUrl",url != null)
        val app = rule.activity.application as BitacoraApplication
        val repo = app.repository
        repo.connect(url!!,"app-test-review",true,"new")
        assertEquals(SyncResult.SUCCESS,app.sync.sync(true))
        rule.onNodeWithText("Asignaturas").performClick()
        openAdmin()
        val name = "Android E2E ${System.nanoTime()}"
        rule.onNodeWithText("Nombre (máximo 120 caracteres)").performScrollTo().performTextReplacement(name)
        rule.onNodeWithText("Peso positivo").performScrollTo().performTextReplacement("3.25")
        rule.onNodeWithText("Guardar grupo en Core").performScrollTo().performClick()
        rule.waitUntil(15000) { groups(repo).any { it.name == name } }
        val id = groups(repo).single { it.name == name }.id
        waitReady()
        rule.onNodeWithText("Buscar por nombre o etiqueta").performScrollTo().performTextReplacement("Curso 11")
        rule.waitUntil(15000) {
            rule.onAllNodes(hasText(name) and hasClickAction() and isEnabled()).fetchSemanticsNodes().size == 1
        }
        rule.onAllNodes(hasText(name) and hasClickAction()).onFirst().performScrollTo().performClick()
        rule.waitUntil(15000) { courseGroup(repo) == id }
        waitReady()

        rule.onAllNodesWithText("Editar").onLast().performScrollTo().performClick()
        rule.onNodeWithText("Nombre (máximo 120 caracteres)").performScrollTo().performTextReplacement("$name editado")
        rule.onNodeWithText("Peso positivo").performScrollTo().performTextReplacement("2")
        rule.onNodeWithText("Guardar grupo en Core").performScrollTo().performClick()
        rule.waitUntil(15000) { groups(repo).any { it.id == id && it.name == "$name editado" && it.weight == 2.0 } }
        waitReady()
        rule.onAllNodesWithText("Editar").onLast().performScrollTo().performClick()
        rule.onNodeWithText("Borrar grupo y reasignar…").performScrollTo().performClick()
        rule.onNodeWithText("Confirmar").performClick()
        rule.waitUntil(15000) { groups(repo).none { it.id == id } && courseGroup(repo) == 1L }
        waitReady()

        rule.activityRule.scenario.recreate()
        rule.onNodeWithText("Abrir administración").performScrollTo().assertIsNotEnabled()
        assertFalse(repo.preferences.get().toString().contains("app-test-admin"))
    }
}
