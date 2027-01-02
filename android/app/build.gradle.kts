plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.qwendive.mobile"
    compileSdk = 35

    val defaultServer = (
        (project.findProperty("QWENDIVE_DEFAULT_SERVER") as? String)
            ?: System.getenv("QWENDIVE_DEFAULT_SERVER")
            ?: ""
        ).trim()
    val defaultToken = (
        (project.findProperty("QWENDIVE_DEFAULT_TOKEN") as? String)
            ?: System.getenv("QWENDIVE_DEFAULT_TOKEN")
            ?: ""
        ).trim()
    val defaultCertSha256 = (
        (project.findProperty("QWENDIVE_CERT_SHA256") as? String)
            ?: System.getenv("QWENDIVE_CERT_SHA256")
            ?: ""
        ).trim()
    val escapedServer = defaultServer.replace("\\", "\\\\").replace("\"", "\\\"")
    val escapedToken = defaultToken.replace("\\", "\\\\").replace("\"", "\\\"")
    val escapedCertSha = defaultCertSha256.replace("\\", "\\\\").replace("\"", "\\\"")

    defaultConfig {
        applicationId = "com.qwendive.mobile"
        minSdk = 30
        targetSdk = 35
        versionCode = ((project.findProperty("QWENDIVE_VERSION_CODE") as? String)?.toIntOrNull()) ?: 85
        versionName = ((project.findProperty("QWENDIVE_VERSION_NAME") as? String)?.takeIf { it.isNotBlank() }) ?: "0.8.5-android"
        resourceConfigurations += listOf("en", "zh", "zh-rCN")
        buildConfigField("String", "DEFAULT_SERVER_URL", "\"$escapedServer\"")
        buildConfigField("String", "DEFAULT_TOKEN", "\"$escapedToken\"")
        buildConfigField("String", "DEFAULT_CERT_SHA256", "\"$escapedCertSha\"")
    }

    buildFeatures {
        buildConfig = true
    }

    buildTypes {
        release {
            // Enable R8 code + resource shrinking to slash DEX size (~11 MB -> ~2 MB) for much faster Android installation,
            // while preserving the exact same signing key as earlier beta builds for seamless in-place updates.
            isMinifyEnabled = true
            isShrinkResources = true
            signingConfig = signingConfigs.getByName("debug")
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }

    packaging {
        resources {
            excludes += setOf(
                "META-INF/*.version",
                "META-INF/*.kotlin_module",
                "META-INF/androidx.*",
                "DebugProbesKt.bin",
                "kotlin/**/*.kotlin_builtins",
                "kotlin-tooling-metadata.json",
                "assets/dexopt/**",
            )
        }
    }
}

configurations.all {
    // Exclude profileinstaller so Android 11+ skips synchronous install-time speed-profile dex2oat AOT compilation
    exclude(group = "androidx.profileinstaller", module = "profileinstaller")
}

// Disable ART baseline profile packaging so the OS installer uses fast verify-only install (~1-2s)
tasks.configureEach {
    if (name.contains("ArtProfile", ignoreCase = true)) {
        enabled = false
    }
}

dependencies {
    implementation("androidx.core:core:1.13.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
