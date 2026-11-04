package es.flashback.mobile

import android.graphics.Bitmap
import android.text.Spanned
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.dp
import androidx.activity.ComponentActivity
import androidx.test.ext.junit.runners.AndroidJUnit4
import es.flashback.mobile.ui.Markdown
import io.noties.markwon.image.AsyncDrawableSpan
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File

@RunWith(AndroidJUnit4::class)
class MarkdownRenderingTest {
    @get:Rule val rule = createAndroidComposeRule<ComponentActivity>()
    private fun mathSpans(view: View): List<AsyncDrawableSpan> {
        if (view is TextView) {
            val text = view.text as? Spanned ?: return emptyList()
            return text.getSpans(0, text.length, AsyncDrawableSpan::class.java).toList()
        }
        return if (view is ViewGroup) (0 until view.childCount).flatMap { mathSpans(view.getChildAt(it)) } else emptyList()
    }

    @Test fun nativeMarkdownAndFormulaAreVisibleOfflineInDarkTheme() {
        rule.setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                Column(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.surface).padding(24.dp)) {
                    Markdown(
                        "# Repaso sin conexión\n\n**Español:** información, razón y memoria.\n\n" +
                            "- Una lista\n- Otra idea\n\n`val respuesta = 42`\n\n" +
                            "Fórmula inline: \$E = mc^2\$.\n\n" +
                            "\$\$\n\\int_0^1 x^2\\,dx = \\frac{1}{3}\n\$\$\n\n" +
                            "| Dato | Valor |\n| --- | --- |\n| Aciertos | 42 |",
                        Modifier.fillMaxWidth().testTag("markdown")
                    )
                }
            }
        }
        rule.onNodeWithTag("markdown").assertIsDisplayed()
        rule.waitUntil(15000) {
            var ready = false
            rule.runOnIdle {
                val formulas = mathSpans(rule.activity.findViewById(android.R.id.content))
                ready = formulas.size == 2 && formulas.all { it.drawable.hasResult() }
            }
            ready
        }
        rule.waitForIdle()
        rule.onRoot().captureToImage().asAndroidBitmap().let { bitmap ->
            File(rule.activity.getExternalFilesDir(null), "markdown-dark.png").outputStream().use {
                bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)
            }
        }
    }
}
