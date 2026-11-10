package es.flashback.mobile.ui

import android.content.Intent
import android.net.Uri
import android.widget.TextView
import androidx.compose.runtime.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import io.noties.markwon.Markwon
import io.noties.markwon.AbstractMarkwonPlugin
import io.noties.markwon.MarkwonConfiguration
import io.noties.markwon.ext.latex.JLatexMathPlugin
import io.noties.markwon.ext.tables.TablePlugin
import io.noties.markwon.inlineparser.MarkwonInlineParserPlugin
import java.util.concurrent.Executors

// Markwon y JLatexMath renderizan Markdown y fórmulas en el dispositivo (spike S7).
private val mathExecutor = Executors.newFixedThreadPool(2)

fun compatibleMath(source: String): String {
    val out = StringBuilder(); var i = 0; var fence = false; var inlineCode = false
    while (i < source.length) {
        if (source.startsWith("```", i)) { fence = !fence; out.append("```"); i += 3; continue }
        val c = source[i]
        if (!fence && c == '`') inlineCode = !inlineCode
        if (!fence && !inlineCode && c == '$' && (i == 0 || source[i-1] != '\\')) {
            if (source.startsWith("$$", i)) { out.append("$$"); i += 2; continue }
            val end = (i+1 until source.length).firstOrNull { source[it] == '$' && source[it-1] != '\\' && '\n' !in source.substring(i+1,it) }
            if (end != null) { out.append("$$").append(source.substring(i+1,end)).append("$$"); i = end+1; continue }
        }
        out.append(c); i++
    }
    return out.toString().replace(Regex("\\\\(includegraphics|href|url|htmlClass|htmlId|htmlStyle|htmlData)\\b")) { "\\text" }
}
@Composable fun Markdown(text: String, modifier: Modifier = Modifier, serif: Boolean = false, sizeSp: Float = 17f) {
    val color = MaterialTheme.colorScheme.onSurface.toArgb()
    val context = LocalContext.current
    val textPx = with(LocalDensity.current) { sizeSp.sp.toPx() }
    val markwon = remember(context, color, textPx) {
        Markwon.builder(context)
            .usePlugin(MarkwonInlineParserPlugin.create())
            .usePlugin(JLatexMathPlugin.create(textPx) { it.inlinesEnabled(true).blocksEnabled(true).executorService(mathExecutor); it.theme().textColor(color) })
            .usePlugin(TablePlugin.create(context))
            .usePlugin(object : AbstractMarkwonPlugin() {
                override fun configureConfiguration(builder: MarkwonConfiguration.Builder) {
                    builder.linkResolver { widget, link ->
                        val uri = Uri.parse(link)
                        if (uri.scheme in listOf("https", "http")) runCatching { widget.context.startActivity(Intent(Intent.ACTION_VIEW, uri)) }
                    }
                }
            }).build()
    }
    AndroidView(modifier = modifier, factory = { viewContext ->
        TextView(viewContext).apply { setTextIsSelectable(true) }
    }, update = { view ->
        view.setTextColor(color); view.setTextSize(android.util.TypedValue.COMPLEX_UNIT_PX, textPx)
        view.typeface = androidx.core.content.res.ResourcesCompat.getFont(view.context, if (serif) es.flashback.mobile.R.font.baskervville else es.flashback.mobile.R.font.ibm_plex_sans)
        val key = listOf(text, color, textPx, serif)
        if (view.tag != key) { runCatching { markwon.setMarkdown(view, compatibleMath(text)) }.onFailure { view.text = text }; view.tag = key }
    })
}
