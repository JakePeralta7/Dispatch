package com.dispatch.mobile

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import com.dispatch.mobile.core.design.DispatchTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val container = (application as DispatchApplication).container
        setContent {
            DispatchTheme {
                DispatchRoot(container)
            }
        }
    }
}
