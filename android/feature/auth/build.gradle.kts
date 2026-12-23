plugins {
    id("dispatch.android.feature")
}

android {
    namespace = "com.dispatch.mobile.feature.auth"
}

dependencies {
    // rememberLauncherForActivityResult: the Android 17 local-network
    // runtime permission is requested contextually from Setup.
    implementation(libs.androidx.activity.compose)
    // Instrumented Compose assertions for Setup (the screen is FLAG_SECURE,
    // so screenshot checks cannot cover it).
    androidTestImplementation(platform(libs.compose.bom))
    androidTestImplementation(libs.compose.ui.test.junit4)
    androidTestImplementation(libs.androidx.test.junit)
    androidTestImplementation(libs.androidx.test.runner)
    debugImplementation(libs.compose.ui.test.manifest)
}
