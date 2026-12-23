// Plugins come from build-logic (dispatch.android.library,
// dispatch.android.feature, dispatch.android.application). No plugin is
// declared here on purpose: each module opts into exactly one convention.

// Enforce the fixed module graph from settings.gradle.kts: feature modules
// never depend on each other (navigation is wired in :app).
gradle.projectsEvaluated {
    val violations = mutableListOf<String>()
    allprojects {
        if (!path.startsWith(":feature:")) return@allprojects
        configurations.forEach { configuration ->
            configuration.dependencies.forEach { dependency ->
                if (dependency is ProjectDependency &&
                    dependency.path.startsWith(":feature:") &&
                    dependency.path != path
                ) {
                    violations += "$path -> ${dependency.path} (${configuration.name})"
                }
            }
        }
    }
    check(violations.isEmpty()) {
        "Feature modules must not depend on each other: ${violations.distinct()}"
    }
}
