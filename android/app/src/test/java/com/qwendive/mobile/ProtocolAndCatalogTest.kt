package com.qwendive.mobile

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ProtocolAndCatalogTest {

    @Test
    fun serverUrlNormalizationAndHttpConversion() {
        assertEquals(
            "wss://example.com:8151/ws/skydive-native",
            AppConfig.normalizeServerUrl("wss://example.com:8151")
        )
        assertEquals(
            "https://example.com:8151/api/beta/verify",
            AppConfig.buildHttpApiUrl("wss://example.com:8151/ws/skydive-native", "/api/beta/verify")
        )
        assertEquals(
            "http://192.168.1.5:8151/api/health",
            AppConfig.buildHttpApiUrl("ws://192.168.1.5:8151", "/api/health")
        )
    }

    @Test
    fun bilingualDefaultsToEnglishAndTogglesToChinese() {
        assertEquals("QwenDive", I18n.trLang("en", "title"))
        assertEquals("QwenDive", I18n.trLang("zh", "title"))
        assertFalse(I18n.trLang("en", "title").contains("No-Root"))
        assertFalse(I18n.trLang("en", "subtitle").contains("No-Root"))
        assertEquals("🌐 中文", I18n.trLang("en", "lang.toggle"))
        assertEquals("🌐 EN", I18n.trLang("zh", "lang.toggle"))
    }

    @Test
    fun generalPhoneticAndSubsequenceAppResolution() {
        val syntheticApps = listOf(
            InstalledAppEntry("WeStudio", "com.demo.westudio", "westudio", AppCatalog.phoneticEn("WeStudio")),
            InstalledAppEntry("PhotoBox", "com.demo.photobox", "photobox", AppCatalog.phoneticEn("PhotoBox")),
            InstalledAppEntry("Notes Pro", "com.demo.notespro", "notespro", AppCatalog.phoneticEn("Notes Pro")),
            InstalledAppEntry("Calendar", "com.demo.calendar", "calendar", AppCatalog.phoneticEn("Calendar")),
        )

        // Exact package / label
        val (hit1, _) = AppCatalog.resolveApp("Notes Pro", syntheticApps)
        assertNotNull(hit1)
        assertEquals("com.demo.notespro", hit1?.packageName)

        // General phonetic confusion: v/w -> "vestudio" matches "WeStudio"
        val (hit2, _) = AppCatalog.resolveApp("vestudio", syntheticApps)
        assertNotNull(hit2)
        assertEquals("WeStudio", hit2?.label)

        // General phonetic confusion: f/ph -> "fotobox" matches "PhotoBox"
        val (hit3, _) = AppCatalog.resolveApp("fotobox", syntheticApps)
        assertNotNull(hit3)
        assertEquals("PhotoBox", hit3?.label)

        // Unmatched returns null cleanly
        val (miss, _) = AppCatalog.resolveApp("NonExistentToolXYZ", syntheticApps)
        assertNull(miss)
    }

    @Test
    fun stopPhrasesPreemptImmediately() {
        assertTrue(VoiceController.isStopPhrase("停一下。"))
        assertTrue(VoiceController.isStopPhrase("stop"))
        assertTrue(VoiceController.isStopPhrase("Cancel!"))
        assertFalse(VoiceController.isStopPhrase("open calendar"))
    }

    @Test
    fun updaterVersionComparisonAndManifestParsing() {
        assertTrue(AppUpdater.isNewerVersion("0.6.7", "0.6.6-android"))
        assertTrue(AppUpdater.isNewerVersion("v0.7.0", "0.6.9-android"))
        assertFalse(AppUpdater.isNewerVersion("0.6.6", "0.6.6-android"))
        assertFalse(AppUpdater.isNewerVersion("0.6.5", "0.6.6-android"))

        val gwJson = """
            {
              "version": "0.6.7",
              "release_notes": "Mobile auto-updater & redesigned CTA button",
              "platforms": {
                "android_apk": {
                  "filename": "QwenDive-Android-NoRoot-v0.6.7-debug.apk",
                  "url": "https://example.com/v0.6.7.apk",
                  "size": 13200000,
                  "sha256": "ABCDEF1234"
                }
              }
            }
        """.trimIndent()
        val gwInfo = AppUpdater.parseGatewayManifest(gwJson)
        assertNotNull(gwInfo)
        assertEquals("0.6.7", gwInfo?.version)
        assertEquals("abcdef1234", gwInfo?.sha256)
        assertEquals("https://example.com/v0.6.7.apk", gwInfo?.downloadUrl)

        val ghJson = """
            {
              "tag_name": "v0.7.7",
              "body": "Latest mobile build",
              "assets": [
                {"name": "QwenDive-Setup.exe", "browser_download_url": "https://example.com/a.exe", "size": 100},
                {"name": "QwenDive-v0.7.7.apk", "browser_download_url": "https://example.com/a.apk", "size": 14000000}
              ]
            }
        """.trimIndent()
        val ghInfo = AppUpdater.parseGithubRelease(ghJson)
        assertNotNull(ghInfo)
        assertEquals("0.7.7", ghInfo?.version)
        assertEquals("https://example.com/a.apk", ghInfo?.downloadUrl)
    }

    @Test
    fun zeroConfigAndUpdaterI18nStringsExist() {
        for (k in listOf("hosted.ready", "token.prefilled", "adv.show", "upd.found", "upd.ready", "upd.btn_install")) {
            assertFalse("EN missing $k", I18n.trLang("en", k) == k)
            assertFalse("ZH missing $k", I18n.trLang("zh", k) == k)
        }
    }
}
