package com.dispatch.mobile

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import com.dispatch.mobile.core.design.DispatchTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        // Edge-to-edge is the only mode for target 35+: draw under the bars and
        // let the Compose scaffolds apply safeDrawing insets.
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        val container = (application as DispatchApplication).container
        setContent {
            // The single root theme; screens never wrap themselves in another.
            DispatchTheme {
                DispatchRoot(container)
            }
        }
    }
}
