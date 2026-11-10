package es.flashback.mobile.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.painterResource
import androidx.core.view.WindowCompat
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontVariation
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import es.flashback.mobile.R

/** Paleta de los prototipos (oscura) y una variante clara. Los componentes leen estos colores con [LocalFb]. */
data class FbColors(
    val dark: Boolean, val bg: Color, val rail: Color, val side: Color, val panel: Color, val panelHi: Color, val raised: Color,
    val line: Color, val lineStrong: Color, val ink: Color, val muted: Color, val soft: Color, val blue: Color, val blueSoft: Color,
    val lime: Color, val onLime: Color, val accent: Color, val ok: Color, val okBg: Color, val warn: Color, val warnBg: Color,
    val error: Color, val errorBg: Color, val heroInk: Color,
)

val DarkFb = FbColors(
    true, Color(0xFF102323), Color(0xFF0B201F), Color(0xFF142D2C), Color(0xFF193532), Color(0xFF21423E), Color(0xFF23433F),
    Color(0xFF365E58), Color(0xFF71968D), Color(0xFFEDF8F4), Color(0xFFB2CCC4), Color(0xFF9AB9B1), Color(0xFF514FA5), Color(0xFFB9C3EF),
    Color(0xFF8AF1DF), Color(0xFF082B27), Color(0xFFB6A3E3), Color(0xFFBFEFAD), Color(0xFF233D37), Color(0xFFFFDA99), Color(0xFF473629),
    Color(0xFFFFBCB2), Color(0xFF492E41), Color(0xFFE4E9FF),
)
val LightFb = FbColors(
    false, Color(0xFFF3F7F5), Color(0xFFE7EFEC), Color(0xFFE7EFEC), Color(0xFFFFFFFF), Color(0xFFF7FBF9), Color(0xFFDCE9E4),
    Color(0xFFB9CDC6), Color(0xFF6F948A), Color(0xFF10231F), Color(0xFF3D5A54), Color(0xFF5B7A73), Color(0xFF514FA5), Color(0xFF3B3A8C),
    Color(0xFF0F766E), Color(0xFFFFFFFF), Color(0xFF6A4FB3), Color(0xFF1E6B32), Color(0xFFDFF3DC), Color(0xFF7A4A00), Color(0xFFFFF0D1),
    Color(0xFF9B2C22), Color(0xFFFDE4E0), Color(0xFFE4E9FF),
)
val LocalFb = staticCompositionLocalOf { DarkFb }

@OptIn(androidx.compose.ui.text.ExperimentalTextApi::class)
private fun sans(w: Int) = Font(R.font.ibm_plex_sans, FontWeight(w), variationSettings = FontVariation.Settings(FontVariation.weight(w)))
@OptIn(androidx.compose.ui.text.ExperimentalTextApi::class)
private fun serif(w: Int) = Font(R.font.baskervville, FontWeight(w), variationSettings = FontVariation.Settings(FontVariation.weight(w)))
val Serif = FontFamily(serif(400), serif(500), serif(600))
val Sans = FontFamily(sans(400), sans(500), sans(600), sans(700))
val Mono = FontFamily(Font(R.font.ibm_plex_mono, FontWeight.Medium))

val FbTypography = Typography(
    headlineLarge = TextStyle(fontFamily = Serif, fontFeatureSettings = "lnum", fontWeight = FontWeight.Normal, fontSize = 38.sp, lineHeight = 40.sp, letterSpacing = (-0.8).sp),
    headlineMedium = TextStyle(fontFamily = Serif, fontFeatureSettings = "lnum", fontWeight = FontWeight.Normal, fontSize = 30.sp, lineHeight = 33.sp, letterSpacing = (-0.5).sp),
    titleLarge = TextStyle(fontFamily = Serif, fontFeatureSettings = "lnum", fontWeight = FontWeight.Medium, fontSize = 22.sp, lineHeight = 26.sp),
    titleMedium = TextStyle(fontFamily = Sans, fontWeight = FontWeight.SemiBold, fontSize = 16.sp, lineHeight = 22.sp),
    titleSmall = TextStyle(fontFamily = Sans, fontWeight = FontWeight.SemiBold, fontSize = 14.sp, lineHeight = 20.sp),
    bodyLarge = TextStyle(fontFamily = Sans, fontWeight = FontWeight.Normal, fontSize = 16.sp, lineHeight = 24.sp),
    bodyMedium = TextStyle(fontFamily = Sans, fontWeight = FontWeight.Normal, fontSize = 14.sp, lineHeight = 21.sp),
    bodySmall = TextStyle(fontFamily = Sans, fontWeight = FontWeight.Normal, fontSize = 12.sp, lineHeight = 17.sp),
    labelLarge = TextStyle(fontFamily = Sans, fontWeight = FontWeight.SemiBold, fontSize = 15.sp, lineHeight = 20.sp),
    labelMedium = TextStyle(fontFamily = Sans, fontWeight = FontWeight.Medium, fontSize = 13.sp, lineHeight = 18.sp),
    labelSmall = TextStyle(fontFamily = Mono, fontWeight = FontWeight.Medium, fontSize = 11.sp, lineHeight = 15.sp, letterSpacing = 0.7.sp),
)

private val Square = RoundedCornerShape(2.dp)

@Composable fun FlashbackTheme(dark: Boolean, content: @Composable () -> Unit) {
    val fb = if (dark) DarkFb else LightFb
    val scheme = (if (dark) darkColorScheme() else lightColorScheme()).copy(
        primary = fb.lime, onPrimary = fb.onLime, primaryContainer = fb.raised, onPrimaryContainer = fb.ink,
        secondary = fb.blueSoft, onSecondary = fb.onLime, secondaryContainer = fb.raised, onSecondaryContainer = fb.ink,
        tertiary = fb.accent, background = fb.bg, onBackground = fb.ink, surface = fb.panel, onSurface = fb.ink,
        surfaceVariant = fb.side, onSurfaceVariant = fb.muted, outline = fb.lineStrong, outlineVariant = fb.line,
        error = fb.error, onError = fb.onLime, errorContainer = fb.errorBg, onErrorContainer = fb.error,
        surfaceContainer = fb.side, surfaceContainerHigh = fb.raised, surfaceContainerLow = fb.panel, surfaceTint = Color.Transparent,
    )
    val view = LocalView.current
    if (!view.isInEditMode) SideEffect {
        var context = view.context
        while (context is android.content.ContextWrapper && context !is android.app.Activity) context = context.baseContext
        (context as? android.app.Activity)?.window?.let { window ->
            WindowCompat.getInsetsController(window, view).apply { isAppearanceLightStatusBars = !dark; isAppearanceLightNavigationBars = !dark }
        }
    }
    CompositionLocalProvider(LocalFb provides fb) {
        MaterialTheme(colorScheme = scheme, typography = FbTypography, shapes = Shapes(Square, Square, Square, Square, Square)) {
            Surface(color = fb.bg, contentColor = fb.ink, content = content)
        }
    }
}

// ---- Iconos (mismos trazos que los prototipos) ----
private val glyphs = mapOf(
    "home" to "M3 10 12 3l9 7v10h-6v-6H9v6H3z", "book" to "M12 6C8 3 4 4 2 5v14c4-2 7-1 10 1 3-2 6-3 10-1V5c-2-1-6-2-10 1zm0 0v14",
    "sync" to "M20 8a8 8 0 0 0-14-2L3 9m0-5v5h5m-4 7a8 8 0 0 0 14 2l3-3m0 5v-5h-5", "settings" to "M4 7h4m4 0h8M4 17h10m4 0h2M8 4v6m6 4v6",
    "back" to "M19 12H5m7-7-7 7 7 7", "arrow" to "M4 12h15m-6-6 6 6-6 6", "chevron" to "m9 5 7 7-7 7", "check" to "m5 12 4 4L19 6",
    "bolt" to "m13 2-8 12h6l-1 8 9-12h-6z", "flag" to "M5 21V4m0 1c5-4 9 4 14 0v10c-5 4-9-4-14 0", "close" to "m6 6 12 12M6 18 18 6",
    "shield" to "m12 3 7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6zM9 12l2 2 4-4", "clock" to "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v6l4 2",
    "layers" to "m12 3 9 5-9 5-9-5 9-5zm-9 9 9 5 9-5M3 16l9 5 9-5",
)
private val iconCache = mutableMapOf<String, ImageVector>()
fun fbIcon(name: String): ImageVector = iconCache.getOrPut(name) {
    ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f).addPath(
        PathParser().parsePathString(glyphs.getValue(name)).toNodes(), stroke = SolidColor(Color.White), strokeLineWidth = 1.65f,
        strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
    ).build()
}
@Composable fun FbIcon(name: String, modifier: Modifier = Modifier.size(20.dp), tint: Color = LocalContentColor.current) {
    Icon(fbIcon(name), contentDescription = null, modifier = modifier, tint = tint)
}

// ---- Componentes ----
@Composable fun Eyebrow(text: String, modifier: Modifier = Modifier, color: Color = LocalFb.current.blueSoft) {
    Text(text.uppercase(), modifier, color = color, style = MaterialTheme.typography.labelSmall)
}

@Composable fun Badge(text: String, tone: String = "info", modifier: Modifier = Modifier) {
    val fb = LocalFb.current
    val (background, foreground) = when (tone) { "ok" -> fb.okBg to fb.ok; "warn" -> fb.warnBg to fb.warn; "error" -> fb.errorBg to fb.error; else -> fb.raised to fb.blueSoft }
    Row(modifier.background(background, Square).padding(horizontal = 9.dp, vertical = 5.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp)) {
        Box(Modifier.size(6.dp).background(foreground, CircleShape))
        Text(text.uppercase(), color = foreground, style = MaterialTheme.typography.labelSmall)
    }
}

@Composable fun BrandHeader(modifier: Modifier = Modifier, trailing: @Composable () -> Unit = {}) {
    val fb = LocalFb.current
    Row(modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Box(Modifier.size(36.dp, 39.dp).background(fb.blue, Square), contentAlignment = Alignment.Center) {
                Image(painterResource(R.drawable.bombilla), null, Modifier.size(21.dp, 28.dp))
            }
            Text("Flashback", style = TextStyle(fontFamily = Serif, fontFeatureSettings = "lnum", fontWeight = FontWeight.SemiBold, fontSize = 24.sp, letterSpacing = (-0.8).sp), color = fb.ink)
        }
        trailing()
    }
}

@Composable fun Panel(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    val fb = LocalFb.current
    Column(modifier.fillMaxWidth().clip(Square).background(Brush.linearGradient(listOf(fb.panelHi, fb.panel))).border(1.dp, fb.line, Square).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp), content = content)
}

/** Tarjeta con acento violeta arriba, para cifras. */
@Composable fun Metric(label: String, number: String, caption: String, modifier: Modifier = Modifier) {
    val fb = LocalFb.current
    Column(modifier.clip(Square).background(Brush.linearGradient(listOf(fb.panelHi, fb.panel))).border(1.dp, fb.line, Square), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Box(Modifier.fillMaxWidth().height(2.dp).background(fb.accent))
        Column(Modifier.padding(horizontal = 14.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Eyebrow(label)
            Text(number, style = TextStyle(fontFamily = Serif, fontFeatureSettings = "lnum", fontWeight = FontWeight.Medium, fontSize = 34.sp, letterSpacing = (-0.8).sp), color = fb.ink)
            Text(caption, style = MaterialTheme.typography.bodySmall, color = fb.muted)
        }
    }
}

/** Portada degradada con la bombilla rota, como en los prototipos. */
@Composable fun Hero(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    val fb = LocalFb.current
    Box(modifier.fillMaxWidth().clip(Square).background(Brush.linearGradient(listOf(Color(0xFF343B76), Color(0xFF514FA5), Color(0xFF3D788C))))) {
        Canvas(Modifier.matchParentSize()) {
            val left = size.width * 0.55f; val step = 20.dp.toPx(); val grid = Color(0x30A8BAFF)
            var x = left; while (x < size.width) { drawLine(grid, Offset(x, 0f), Offset(x, size.height), 1f); x += step }
            var y = 0f; while (y < size.height) { drawLine(grid, Offset(left, y), Offset(size.width, y), 1f); y += step }
            val center = Offset(size.width - 12.dp.toPx() - 75.dp.toPx(), 10.dp.toPx() + 75.dp.toPx())
            listOf(70.dp, 53.dp, 37.dp).forEach { drawCircle(Color(0x52D5DFFF), it.toPx(), center, style = Stroke(1f)) }
        }
        Box(Modifier.align(Alignment.TopEnd).padding(top = 10.dp, end = 12.dp).size(150.dp), contentAlignment = Alignment.Center) {
            Image(painterResource(R.drawable.bombilla), null, Modifier.size(56.dp, 76.dp))
        }
        Box(Modifier.size(66.dp, 4.dp).background(fb.accent).align(Alignment.TopStart))
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp), content = content)
    }
}

@Composable fun PrimaryButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier.fillMaxWidth(), enabled: Boolean = true, icon: String? = null) {
    Button(onClick, modifier.heightIn(min = 48.dp), enabled = enabled, shape = Square,
        colors = ButtonDefaults.buttonColors(containerColor = LocalFb.current.lime, contentColor = LocalFb.current.onLime,
            disabledContainerColor = LocalFb.current.raised, disabledContentColor = LocalFb.current.soft)) {
        Text(text, style = MaterialTheme.typography.labelLarge)
        icon?.let { Spacer(Modifier.width(8.dp)); FbIcon(it, Modifier.size(18.dp), LocalContentColor.current) }
    }
}
@Composable fun SecondaryButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier.fillMaxWidth(), enabled: Boolean = true, icon: String? = null) {
    val fb = LocalFb.current
    OutlinedButton(onClick, modifier.heightIn(min = 48.dp), enabled = enabled, shape = Square,
        border = androidx.compose.foundation.BorderStroke(1.dp, if (enabled) fb.lineStrong else fb.line),
        colors = ButtonDefaults.outlinedButtonColors(containerColor = if (enabled) fb.raised else Color.Transparent, contentColor = fb.ink, disabledContentColor = fb.soft)) {
        Text(text, style = MaterialTheme.typography.labelLarge)
        icon?.let { Spacer(Modifier.width(8.dp)); FbIcon(it, Modifier.size(18.dp), LocalContentColor.current) }
    }
}
@Composable fun GhostButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier.fillMaxWidth(), enabled: Boolean = true, icon: String? = null) {
    val fb = LocalFb.current
    OutlinedButton(onClick, modifier.heightIn(min = 48.dp), enabled = enabled, shape = Square,
        border = androidx.compose.foundation.BorderStroke(1.dp, fb.line),
        colors = ButtonDefaults.outlinedButtonColors(contentColor = fb.blueSoft, disabledContentColor = fb.soft)) {
        Text(text, style = MaterialTheme.typography.labelLarge)
        icon?.let { Spacer(Modifier.width(8.dp)); FbIcon(it, Modifier.size(18.dp), LocalContentColor.current) }
    }
}

@Composable fun Bar(progress: Float, modifier: Modifier = Modifier) {
    val fb = LocalFb.current
    Box(modifier.fillMaxWidth().height(6.dp).clip(Square).background(fb.line)) {
        Box(Modifier.fillMaxHeight().fillMaxWidth(progress.coerceIn(0f, 1f)).background(fb.lime))
    }
}

@Composable fun Segmented(options: List<Pair<String, String>>, selected: String, onSelect: (String) -> Unit) {
    val fb = LocalFb.current
    Row(Modifier.fillMaxWidth().clip(Square).background(fb.side).border(1.dp, fb.line, Square).padding(4.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        options.forEach { (value, label) ->
            val on = value == selected
            Box(Modifier.weight(1f).heightIn(min = 44.dp).clip(Square).background(if (on) fb.raised else Color.Transparent)
                .selectable(on, onClick = { onSelect(value) }, role = Role.Tab), contentAlignment = Alignment.Center) {
                Text(label, style = MaterialTheme.typography.labelLarge, color = if (on) fb.lime else fb.muted)
            }
        }
    }
}

/** Fila de opción de respuesta con letra A, B, C… */
@Composable fun Choice(letter: String, caption: String, state: String, enabled: Boolean, onClick: () -> Unit, content: @Composable () -> Unit) {
    val fb = LocalFb.current
    val (background, border, chip, chipText) = when (state) {
        "correct" -> listOf(fb.okBg, fb.ok, fb.ok, fb.onLime)
        "wrong" -> listOf(fb.errorBg, fb.error, fb.error, fb.onLime)
        "picked" -> listOf(fb.raised, fb.lime, fb.lime, fb.onLime)
        else -> listOf(fb.panel, fb.lineStrong, fb.side, fb.muted)
    }
    Row(Modifier.fillMaxWidth().clip(Square).background(background).border(1.dp, border, Square)
        .selectable(state == "picked", enabled = enabled, onClick = onClick, role = Role.RadioButton).padding(horizontal = 10.dp, vertical = 8.dp).heightIn(min = 50.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Box(Modifier.size(27.dp).background(chip, Square), contentAlignment = Alignment.Center) { Text(letter, style = MaterialTheme.typography.labelSmall, color = chipText) }
        Column(Modifier.weight(1f)) {
            Text(caption, style = TextStyle(fontFamily = Mono, fontSize = 10.sp, letterSpacing = 0.5.sp), color = fb.soft)
            content()
        }
        if (state == "correct") FbIcon("check", tint = fb.ok) else if (state == "wrong") FbIcon("close", tint = fb.error)
    }
}

/** Aviso con icono (equivale a .info de los prototipos). */
@Composable fun InfoBox(text: String, tone: String = "info", icon: String = "help") {
    val fb = LocalFb.current
    val (background, foreground) = when (tone) { "ok" -> fb.okBg to fb.ok; "warn" -> fb.warnBg to fb.warn; "error" -> fb.errorBg to fb.error; else -> fb.raised to fb.blueSoft }
    Row(Modifier.fillMaxWidth().background(background, Square).padding(horizontal = 14.dp, vertical = 11.dp), horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.Top) {
        Text(text, color = foreground, style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable fun LinkRow(text: String, onClick: () -> Unit) {
    val fb = LocalFb.current
    Row(Modifier.fillMaxWidth().clip(Square).background(fb.panel).border(1.dp, fb.line, Square).clickable(onClick = onClick, role = Role.Button).padding(horizontal = 16.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
        Text(text, style = MaterialTheme.typography.titleSmall, color = fb.ink)
        FbIcon("chevron", tint = fb.muted)
    }
}
