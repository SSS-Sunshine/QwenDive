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
    val escapedServer = defaultServer.replace("\\", "\\\\").replace("\"", "\\\"")
    val escapedToken = defaultToken.replace("\\", "\\\\").replace("\"", "\\\"")

    defaultConfig {
        applicationId = "com.qwendive.mobile"
        minSdk = 30
        targetSdk = 35
        versionCode = ((project.findProperty("QWENDIVE_VERSION_CODE") as? String)?.toIntOrNull()) ?: 74
        versionName = ((project.findProperty("QWENDIVE_VERSION_NAME") as? String)?.takeIf { it.isNotBlank() }) ?: "0.7.4-android"
        buildConfigField("String", "DEFAULT_SERVER_URL", "\"$escapedServer\"")
        buildConfigField("String", "DEFAULT_TOKEN", "\"$escapedToken\"")
    }

    buildFeatures {
        buildConfig = true
    }

    buildTypes {
        release {
            isMinifyEnabled = false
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
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.google.android.material:material:1.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
