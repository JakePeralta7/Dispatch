plugins {
    id("dispatch.android.library")
}

android {
    namespace = "com.dispatch.mobile.server"
    // Shared wire fixtures and the network guard for modules above.
    testFixtures {
        enable = true
    }
}

dependencies {
    api(project(":core"))
    api(libs.okhttp)
    implementation(libs.androidx.datastore.preferences)
    testImplementation(libs.okhttp.mockwebserver)
    testFixturesApi(testFixtures(project(":core")))
}
