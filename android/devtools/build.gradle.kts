plugins {
    id("dispatch.android.library")
}

android {
    namespace = "com.dispatch.mobile.devtools"
}

dependencies {
    // Design-system primitives and the diagnostics' version gate.
    implementation(project(":core"))
    implementation(project(":server"))
}
