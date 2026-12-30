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
        assertTrue(I18n.trLang("en", "title").contains("No-Root"))
        assertTrue(I18n.trLang("zh", "title").contains("免 Root"))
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
}
