plugins {
    `kotlin-dsl`
}

dependencies {
    // On the build classpath (not compileOnly) so every module gets these exact versions.
    implementation(libs.android.gradle.plugin)
    implementation(libs.kotlin.gradle.plugin)
    implementation(libs.compose.compiler.gradle.plugin)
    implementation(libs.kotlin.serialization.gradle.plugin)
}

gradlePlugin {
    plugins {
        register("library") {
            id = "dispatch.android.library"
            implementationClass = "DispatchLibraryPlugin"
        }
        register("feature") {
            id = "dispatch.android.feature"
            implementationClass = "DispatchFeaturePlugin"
        }
        register("application") {
            id = "dispatch.android.application"
            implementationClass = "DispatchApplicationPlugin"
        }
    }
}
