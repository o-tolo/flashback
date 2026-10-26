package es.bitacora.mobile.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.lifecycle.ViewModelProvider
import es.bitacora.mobile.presentation.BitacoraViewModel
import es.bitacora.mobile.ui.BitacoraApp

class MainActivity : ComponentActivity() {
    private lateinit var model: BitacoraViewModel
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        model = ViewModelProvider(this)[BitacoraViewModel::class.java]
        setContent { BitacoraApp(model) }
    }
    override fun onWindowFocusChanged(hasFocus: Boolean) { super.onWindowFocusChanged(hasFocus); if (::model.isInitialized) model.visibility(hasFocus) }
    override fun onPause() { if (::model.isInitialized) model.visibility(false); super.onPause() }
    override fun onResume() { super.onResume(); if (::model.isInitialized) model.visibility(hasWindowFocus()) }
}
