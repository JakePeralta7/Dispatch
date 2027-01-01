import com.android.build.api.dsl.ApplicationExtension
import com.android.build.api.dsl.CommonExtension
import com.android.build.api.dsl.LibraryExtension
import org.gradle.api.JavaVersion
import org.gradle.api.Plugin
import org.gradle.api.Project
import org.gradle.api.artifacts.VersionCatalogsExtension
import org.gradle.kotlin.dsl.configure
import org.gradle.kotlin.dsl.dependencies
import org.gradle.kotlin.dsl.getByType
import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import org.jetbrains.kotlin.gradle.dsl.KotlinAndroidProjectExtension

/**
 * Shared Android/Kotlin settings for every module.
 *
 * compileSdk 37 (minor 1), targetSdk 37 and minSdk 33 per the EAB-132 plan.
 * Compose 1.13's AAR metadata requires compiling against 37.1, so the host
 * needs `platforms;android-37.1`.
 */
object DispatchBuild {
    const val COMPILE_SDK = 37
    const val COMPILE_SDK_MINOR = 1
    const val MIN_SDK = 33
    const val TARGET_SDK = 37
    const val JVM_TARGET = 17
}

private fun Project.catalog() = extensions.getByType<VersionCatalogsExtension>().named("libs")

private fun Project.configureKotlin() {
    extensions.configure<KotlinAndroidProjectExtension> {
        // No jvmToolchain(17): the toolchain would have to download a JDK on
        // hosts that only have 21/25 installed. Compile to JVM 17 bytecode
        // with whatever JDK 17+ runs Gradle (CI pins 17).
        compilerOptions {
            jvmTarget.set(JvmTarget.JVM_17)
            freeCompilerArgs.addAll(
                "-opt-in=kotlinx.coroutines.ExperimentalCoroutinesApi",
            )
        }
    }
}

private fun CommonExtension.configureCommon() {
    compileSdk {
        version = release(DispatchBuild.COMPILE_SDK) {
            minorApiLevel = DispatchBuild.COMPILE_SDK_MINOR
        }
    }
    defaultConfig.minSdk = DispatchBuild.MIN_SDK
    compileOptions.sourceCompatibility = JavaVersion.VERSION_17
    compileOptions.targetCompatibility = JavaVersion.VERSION_17
    buildFeatures.compose = true
    testOptions.unitTests.isReturnDefaultValues = true
    // Robolectric JVM Compose UI tests resolve Android resources/manifest
    // (strings, themes, ComponentActivity from ui-test-manifest).
    testOptions.unitTests.isIncludeAndroidResources = true
    lint.abortOnError = true
    lint.warningsAsErrors = false
    lint.checkDependencies = false
    // Version-availability hints are noise in a pinned catalog; the catalog
    // is the single source of truth and is bumped deliberately.
    lint.disable += setOf("GradleDependency", "NewerVersionAvailable", "AndroidGradlePluginVersion")
    // English-only at M0: a missing translation is a warning, not a failure.
    lint.warning += "MissingTranslation"
}

private fun Project.addCommonDependencies() {
    val libs = catalog()
    dependencies {
        add("implementation", platform(libs.findLibrary("compose-bom").get()))
        add("implementation", libs.findLibrary("kotlinx-coroutines-android").get())
        add("testImplementation", platform(libs.findLibrary("compose-bom").get()))
        add("testImplementation", libs.findLibrary("junit").get())
        add("testImplementation", libs.findLibrary("kotlinx-coroutines-test").get())
        add("testImplementation", libs.findLibrary("turbine").get())
        // Robolectric-backed Compose UI/a11y tests run in JVM CI (no emulator).
        add("testImplementation", libs.findLibrary("robolectric").get())
        add("testImplementation", libs.findLibrary("compose-ui-test-junit4").get())
        add("debugImplementation", libs.findLibrary("compose-ui-test-manifest").get())
    }
}

/** `dispatch.android.library`: an Android library with Compose enabled (`:core`, `:server`, `:devtools`). */
class DispatchLibraryPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("com.android.library")
        pluginManager.apply("org.jetbrains.kotlin.plugin.compose")
        pluginManager.apply("org.jetbrains.kotlin.plugin.serialization")
        extensions.configure<LibraryExtension> {
            configureCommon()
            namespace = "com.dispatch.mobile." + path.removePrefix(":").replace(":", ".").replace("-", "")
        }
        configureKotlin()
        addCommonDependencies()
    }
}

/** `dispatch.android.feature`: a library plus `:core`, `:server` and the Compose/M3/ViewModel stack. */
class DispatchFeaturePlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("dispatch.android.library")
        val libs = catalog()
        dependencies {
            add("api", project(":core"))
            add("api", project(":server"))
            add("implementation", libs.findLibrary("compose-material3").get())
            add("implementation", libs.findLibrary("compose-foundation").get())
            add("implementation", libs.findLibrary("compose-ui").get())
            add("implementation", libs.findLibrary("compose-ui-tooling-preview").get())
            add("debugImplementation", libs.findLibrary("compose-ui-tooling").get())
            add("implementation", libs.findLibrary("androidx-lifecycle-runtime-compose").get())
            add("implementation", libs.findLibrary("androidx-lifecycle-viewmodel-compose").get())
            add("implementation", libs.findLibrary("kotlinx-serialization-json").get())
            // Shared test fakes/fixtures (in-memory token store, WireFixture).
            add("testImplementation", testFixtures(project(":core")))
        }
    }
}

/** `dispatch.android.application`: the `:app` module. */
class DispatchApplicationPlugin : Plugin<Project> {
    override fun apply(target: Project) = with(target) {
        pluginManager.apply("com.android.application")
        pluginManager.apply("org.jetbrains.kotlin.plugin.compose")
        pluginManager.apply("org.jetbrains.kotlin.plugin.serialization")
        extensions.configure<ApplicationExtension> {
            configureCommon()
            defaultConfig.targetSdk = DispatchBuild.TARGET_SDK
        }
        configureKotlin()
        addCommonDependencies()
    }
}
