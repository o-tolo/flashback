plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.ksp)
}
android {
    namespace = "es.flashback.mobile"
    compileSdk = 35
    defaultConfig {
        applicationId = "es.flashback.mobile"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "1.0.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    signingConfigs {
        if (System.getenv("FLASHBACK_KEYSTORE") != null) create("personal") {
            storeFile = file(System.getenv("FLASHBACK_KEYSTORE"))
            storePassword = System.getenv("FLASHBACK_STORE_PASSWORD")
            keyAlias = System.getenv("FLASHBACK_KEY_ALIAS")
            keyPassword = System.getenv("FLASHBACK_KEY_PASSWORD")
        }
    }
    buildTypes {
        debug { applicationIdSuffix = ".debug" }
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("personal")
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }
    buildFeatures { compose = true; buildConfig = true }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
    testOptions { unitTests.isIncludeAndroidResources = true }
    sourceSets["test"].resources.srcDir("../../core/tests/fixtures")
    sourceSets["test"].resources.srcDir("schemas")
    packaging { resources.excludes += "/META-INF/{AL2.0,LGPL2.1}" }
}
ksp { arg("room.schemaLocation", "$projectDir/schemas") }
tasks.withType<Test>().configureEach {
    inputs.property("coreTestPython", providers.environmentVariable("CORE_TEST_PYTHON").orElse(""))
}
dependencies {
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui); implementation(libs.material3)
    implementation(libs.activity.compose); implementation(libs.navigation)
    implementation(libs.lifecycle.compose); implementation(libs.lifecycle.viewmodel); implementation(libs.lifecycle.process)
    implementation(libs.room.runtime); implementation(libs.room.ktx); ksp(libs.room.compiler)
    implementation(libs.work); implementation(libs.datastore)
    implementation(libs.ktor.core); implementation(libs.ktor.okhttp)
    implementation(libs.serialization); implementation(libs.coroutines)
    implementation(libs.markwon.core); implementation(libs.markwon.latex)
    implementation(libs.markwon.inline); implementation(libs.markwon.tables)
    testImplementation(libs.junit); testImplementation(libs.coroutines.test)
    testImplementation(libs.ktor.mock); testImplementation(libs.robolectric); testImplementation(libs.room.testing)
    testImplementation(libs.android.test)
    androidTestImplementation(platform(libs.compose.bom))
    androidTestImplementation(libs.compose.test); androidTestImplementation(libs.android.test)
    androidTestImplementation(libs.android.runner); androidTestImplementation(libs.room.testing)
    debugImplementation(libs.compose.test.manifest); debugImplementation(libs.compose.tooling)
}
