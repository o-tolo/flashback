package es.flashback.mobile.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.lifecycle.ViewModelProvider
import es.flashback.mobile.presentation.FlashbackViewModel
import es.flashback.mobile.ui.FlashbackApp

class MainActivity : ComponentActivity() {
    private lateinit var model: FlashbackViewModel
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        model = ViewModelProvider(this)[FlashbackViewModel::class.java]
        setContent { FlashbackApp(model) }
    }
    override fun onWindowFocusChanged(hasFocus: Boolean) { super.onWindowFocusChanged(hasFocus); if (::model.isInitialized) model.visibility(hasFocus) }
    override fun onPause() { if (::model.isInitialized) model.visibility(false); super.onPause() }
    override fun onResume() { super.onResume(); if (::model.isInitialized) model.visibility(hasWindowFocus()) }
}
