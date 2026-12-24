// The module list is fixed for M0 so parallel area work never edits this file.
// Dependency direction (single source of truth, mirrored by check.sh's module
// graph check and docs/android/toolchain.md):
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

// Local-development only: consume the ui-components Android sources as a
// composite build instead of the pinned Maven artifacts. Strictly opt-in with
// `-PuseLocalKit`; never enabled by default and never passed in CI. Point at
// another checkout with `-PlocalKitDir=<ui-components/android>`. A worktree
// checkout sits deeper than the main one, so resolve the documented candidates.
val useLocalKitValue = providers.gradleProperty("useLocalKit").orNull
val useLocalKit = when {
    useLocalKitValue == null -> false
    useLocalKitValue.isBlank() || useLocalKitValue.equals("true", ignoreCase = true) -> true
    useLocalKitValue.equals("false", ignoreCase = true) -> false
    else -> error(
        "-PuseLocalKit only accepts true/false (or no value); was '$useLocalKitValue'.",
    )
}
if (useLocalKit) {
    val explicitDir = providers.gradleProperty("localKitDir").orNull?.takeIf { it.isNotBlank() }
    val localKitDir = if (explicitDir != null) {
        file(explicitDir).also { dir ->
            if (!dir.isDirectory) {
                error("-PlocalKitDir is not a directory: $explicitDir")
            }
        }
    } else {
        listOf(
            "../ui-components/android",
            "../../ui-components/android",
            "../../../ui-components/android",
        ).map(::file).firstOrNull { it.isDirectory }
            ?: error(
                "-PuseLocalKit could not find ui-components/android. Pass " +
                    "-PlocalKitDir=<path to ui-components/android>.",
            )
    }
    includeBuild(localKitDir) {
        dependencySubstitution {
            substitute(module("io.github.jakeperalta7.uicomponents:kit"))
                .using(project(":kit"))
            substitute(module("io.github.jakeperalta7.uicomponents:tokens"))
                .using(project(":tokens"))
        }
    }
}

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
