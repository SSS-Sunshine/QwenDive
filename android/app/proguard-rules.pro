# QwenDive Mobile R8 / ProGuard rules (shrunk single-DEX fast-install APK)
-dontwarn okhttp3.**
-dontwarn okio.**
-dontwarn org.codehaus.mojo.animal_sniffer.**
-dontwarn javax.annotation.**

-keep class com.qwendive.mobile.BuildConfig { *; }
-keep class com.qwendive.mobile.MainActivity { *; }
-keep class com.qwendive.mobile.FloatingOrbService { *; }
-keep class com.qwendive.mobile.QwenDiveAccessibilityService { *; }
-keep class com.qwendive.mobile.CtaActionButton { *; }
-keep class com.qwendive.mobile.OverlayCanvasView { *; }
-keep class androidx.core.content.FileProvider { *; }
