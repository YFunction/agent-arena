plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.arena.companion"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.arena.companion"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
    }

    sourceSets.getByName("main").assets.srcDir(layout.buildDirectory.dir("generated/webAssets"))
}

val buildWeb by tasks.registering(Exec::class) {
    workingDir = rootProject.file("../web")
    if (System.getProperty("os.name").startsWith("Windows")) {
        commandLine("cmd", "/c", "npm", "run", "build")
    } else {
        commandLine("npm", "run", "build")
    }
    inputs.dir(rootProject.file("../web/src"))
    inputs.dir(rootProject.file("../web/public"))
    inputs.file(rootProject.file("../web/index.html"))
    inputs.file(rootProject.file("../web/package.json"))
    inputs.file(rootProject.file("../web/package-lock.json"))
    inputs.file(rootProject.file("../web/tsconfig.json"))
    inputs.file(rootProject.file("../web/vite.config.ts"))
    outputs.dir(rootProject.file("../web/dist"))
}

val syncWebAssets by tasks.registering(Sync::class) {
    dependsOn(buildWeb)
    from(rootProject.file("../web/dist")) { into("web") }
    into(layout.buildDirectory.dir("generated/webAssets"))
}

tasks.named("preBuild") { dependsOn(syncWebAssets) }

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.09.00")
    implementation(composeBom)

    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.activity:activity-compose:1.9.2")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")

    debugImplementation("androidx.compose.ui:ui-tooling")
}
