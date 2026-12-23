// The module list is fixed for M0 so parallel area work never edits this file.
// Dependency direction (single source of truth, mirrored by check.sh's module
// graph check and docs/toolchain.md):
//   :app -> every feature + :core + :server + :devtools
//   :feature:* -> :core + :server        (no feature-to-feature edges)
//   :server -> :core
//   :devtools -> :core + :server
//   :core -> nothing
pluginManagement {
    includeBuild("build-logic")
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "dispatch-android"

include(
    ":app",
    ":core",
    ":server",
    ":feature:auth",
    ":feature:home",
    ":feature:tasks",
    ":feature:inbox",
    ":feature:approvals",
    ":feature:search",
    ":feature:settings",
    ":feature:system",
    ":devtools",
)
