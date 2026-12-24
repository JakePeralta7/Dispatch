plugins {
    id("dispatch.android.library")
}

android {
    namespace = "com.dispatch.mobile.core"
    // Shared JVM test fakes (InMemoryTokenStore) for every module's unit tests.
    testFixtures {
        enable = true
    }
    defaultConfig {
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
}

dependencies {
    api(platform(libs.compose.bom))
    api(libs.kotlinx.coroutines.core)
    api(libs.kotlinx.serialization.json)
    api(libs.compose.ui)
    api(libs.compose.foundation)
    api(libs.compose.material3)
    api(libs.compose.ui.tooling.preview)
    api(libs.androidx.core.ktx)
    api(libs.androidx.lifecycle.runtime.compose)
    // Shared design system: :kit exposes :tokens transitively; both are pinned
    // to the exact ui-components version and consumed from Maven Central in the
    // release path (or the opt-in -PuseLocalKit composite locally).
    api(libs.uiKitKit)
    api(libs.uiKitTokens)
    debugApi(libs.compose.ui.tooling)
    testFixturesApi(libs.junit)
    testFixturesApi(libs.kotlinx.coroutines.test)
    // On-device SealedTokenStore/Keystore proof (androidTest).
    androidTestImplementation(libs.androidx.test.junit)
    androidTestImplementation(libs.androidx.test.runner)
    androidTestImplementation(libs.kotlinx.coroutines.test)
}
