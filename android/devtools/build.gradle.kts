plugins {
    id("dispatch.android.library")
}

android {
    namespace = "com.dispatch.mobile.devtools"
}

dependencies {
    // Diagnostics read the version gate constant.
    implementation(project(":server"))
}
