package es.flashback.mobile

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import es.flashback.mobile.app.MainActivity
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class NavigationTest {
    @get:Rule val rule=createAndroidComposeRule<MainActivity>()
    @Test fun nativeNavigationAndActivityRecreation() {
        rule.onNodeWithText("Ajustes").performClick()
        rule.onNodeWithText("Un espacio que es tuyo").assertExists()
        rule.activityRule.scenario.recreate()
        rule.onNodeWithText("Un espacio que es tuyo").assertExists()
        rule.onNodeWithText("Sincronizar").performClick()
        rule.onNodeWithText("Todo tiene su estado").assertExists()
        rule.onNodeWithText("Asignaturas").performClick()
        rule.onNodeWithText("Ideas bien organizadas").assertExists()
    }
}
