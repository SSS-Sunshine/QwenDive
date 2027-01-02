package com.qwendive.mobile

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.net.InetAddress
import java.net.ServerSocket
import java.security.MessageDigest
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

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
    fun multiTokenVendorPrefixedAppResolutionAvoidsFalseAmbiguity() {
        val apps = listOf(
            InstalledAppEntry("Google", "com.google.android.googlequicksearchbox", "google", AppCatalog.phoneticEn("Google")),
            InstalledAppEntry("Maps", "com.google.android.apps.maps", "maps", AppCatalog.phoneticEn("Maps")),
            InstalledAppEntry("Photos", "com.google.android.apps.photos", "photos", AppCatalog.phoneticEn("Photos")),
            InstalledAppEntry("Samsung", "com.sec.android.app.samsungapps", "samsung", AppCatalog.phoneticEn("Samsung")),
            InstalledAppEntry("Notes", "com.samsung.android.app.notes", "notes", AppCatalog.phoneticEn("Notes")),
        )

        val (hitMaps, _) = AppCatalog.resolveApp("Google Maps", apps)
        assertNotNull(hitMaps)
        assertEquals("com.google.android.apps.maps", hitMaps?.packageName)

        val (hitPhotos, _) = AppCatalog.resolveApp("Google Photos", apps)
        assertNotNull(hitPhotos)
        assertEquals("com.google.android.apps.photos", hitPhotos?.packageName)

        val (hitNotes, _) = AppCatalog.resolveApp("Samsung Notes", apps)
        assertNotNull(hitNotes)
        assertEquals("com.samsung.android.app.notes", hitNotes?.packageName)

        // Bilingual accessibility anti-confusion guide & financial confirmation strings exist in both EN and ZH
        assertTrue(I18n.trLang("en", "a11y.guide_body").contains("QwenDive"))
        assertTrue(I18n.trLang("zh", "a11y.guide_body").contains("QwenDive"))
        assertEquals("Confirm", I18n.trLang("en", "approval.confirm"))
        assertEquals("确认继续", I18n.trLang("zh", "approval.confirm"))
    }

    @Test
    fun prefixTieBreakAndLocalizedContextRanking() {
        val apps = listOf(
            InstalledAppEntry("Copilot", "com.microsoft.copilot", "copilot", AppCatalog.phoneticEn("Copilot")),
            InstalledAppEntry("Opera", "com.opera.browser", "opera", AppCatalog.phoneticEn("Opera")),
            InstalledAppEntry("AlphaTool", "com.demo.alpha", "alphatool", AppCatalog.phoneticEn("AlphaTool")),
            InstalledAppEntry("BetaTool", "com.demo.beta", "betatool", AppCatalog.phoneticEn("BetaTool")),
            InstalledAppEntry("微信", "com.tencent.mm", "微信", ""),
            InstalledAppEntry("小米浏览器", "com.android.browser", "小米浏览器", ""),
            InstalledAppEntry("设置", "com.android.settings", "设置", ""),
        )

        // Prefix match ("Opera") MUST win over mid-word substring ("Copilot") for query "OP"
        val (opHit, _) = AppCatalog.resolveApp("OP", apps)
        assertNotNull(opHit)
        assertEquals("Opera", opHit?.label)

        // Package-segment fallback matches localized app when VLM passes package token
        val (browserHit, _) = AppCatalog.resolveApp("browser", listOf(
            InstalledAppEntry("浏览器", "com.android.browser", "浏览器", ""),
            InstalledAppEntry("微信", "com.tencent.mm", "微信", ""),
        ))
        assertNotNull(browserHit)
        assertEquals("com.android.browser", browserHit?.packageName)

        // Localized apps are never starved behind alphabetical ASCII names in context hints
        val manyAscii = (1..70).map { idx ->
            InstalledAppEntry("AppA${"%02d".format(idx)}", "com.demo.a$idx", "appa${"%02d".format(idx)}", "")
        } + apps
        val rankedDefault = AppCatalog.rankAppsForContext(manyAscii, queryHint = "", limit = 40)
        assertTrue("Localized apps must appear in top context hints", rankedDefault.contains("微信"))
        assertTrue("Localized apps must appear in top context hints", rankedDefault.contains("小米浏览器"))

        // Query-aware ranking puts directly relevant localized apps at the very top
        val rankedBrowser = AppCatalog.rankAppsForContext(manyAscii, queryHint = "打开我的小米浏览器", limit = 20)
        assertEquals("小米浏览器", rankedBrowser.firstOrNull())
    }

    @Test
    fun stopPhrasesPreemptImmediately() {
        assertTrue(VoiceController.isStopPhrase("停一下。"))
        assertTrue(VoiceController.isStopPhrase("stop"))
        assertTrue(VoiceController.isStopPhrase("Cancel!"))
        assertFalse(VoiceController.isStopPhrase("open calendar"))
        // Acoustic echo gate: drop ASR while TTS is speaking or within tail cooldown
        assertTrue(VoiceController.isEchoSuppressed(true, 1000L, 0L))
        assertTrue(VoiceController.isEchoSuppressed(false, 1200L, 1450L))
        assertFalse(VoiceController.isEchoSuppressed(false, 1500L, 1450L))

        // ITU-T G.711 u-law encoder + RMS sanity check (matches gateway _build_ulaw_table)
        assertEquals(0xFF.toByte(), VoiceController.pcm16SampleToUlaw(0))
        val sine = ShortArray(512) { i -> (kotlin.math.sin(i * 0.2) * 10000.0).toInt().toShort() }
        val rms = VoiceController.computeRms(sine)
        assertTrue("Expected RMS ~0.21, got $rms", rms > 0.15f && rms < 0.30f)
        val ulaw = VoiceController.encodePcm16ToUlaw(sine)
        assertEquals(512, ulaw.size)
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

    @Test
    fun eightThreadByteRangePartitionAndParallelDownload() {
        assertEquals(8, AppUpdater.DOWNLOAD_THREADS)
        val ranges = AppUpdater.computeByteRanges(1001L, 8)
        assertEquals(8, ranges.size)
        assertEquals(0L, ranges.first().first)
        assertEquals(1000L, ranges.last().second)
        for (i in 1 until ranges.size) {
            assertEquals(ranges[i - 1].second + 1L, ranges[i].first)
        }

        // Spin up a real local HTTP/1.1 ServerSocket supporting 206 Partial Content across 8 parallel threads
        val payload = ByteArray(1_200_123) { i -> ((i * 31 + 17) and 0xFF).toByte() }
        val expectedSha = MessageDigest.getInstance("SHA-256").digest(payload).joinToString("") { "%02x".format(it) }
        val rangeHits = AtomicInteger(0)
        val running = AtomicBoolean(true)
        val server = ServerSocket(0, 64, InetAddress.getByName("127.0.0.1"))
        val pool = Executors.newFixedThreadPool(12)
        val acceptThread = Thread {
            while (running.get()) {
                val sock = try {
                    server.accept()
                } catch (_: Exception) {
                    break
                }
                pool.submit {
                    sock.use { s ->
                        val reader = BufferedReader(InputStreamReader(s.getInputStream(), Charsets.ISO_8859_1))
                        val reqLine = reader.readLine() ?: return@use
                        val path = reqLine.split(" ").getOrNull(1) ?: "/"
                        var rangeHdr: String? = null
                        while (true) {
                            val line = reader.readLine() ?: break
                            if (line.isEmpty()) break
                            if (line.startsWith("Range:", ignoreCase = true)) {
                                rangeHdr = line.substringAfter(":").trim()
                            }
                        }
                        val out = s.getOutputStream()
                        if (path == "/app.apk" && rangeHdr != null && rangeHdr.startsWith("bytes=")) {
                            rangeHits.incrementAndGet()
                            val parts = rangeHdr.removePrefix("bytes=").split("-")
                            val start = parts[0].toLong()
                            val end = parts.getOrNull(1)?.takeIf { it.isNotBlank() }?.toLong() ?: (payload.size - 1L)
                            val sliceLen = (end - start + 1L).toInt()
                            val hdr = "HTTP/1.1 206 Partial Content\r\n" +
                                "Accept-Ranges: bytes\r\n" +
                                "Content-Range: bytes $start-$end/${payload.size}\r\n" +
                                "Content-Length: $sliceLen\r\n" +
                                "Connection: close\r\n\r\n"
                            out.write(hdr.toByteArray(Charsets.ISO_8859_1))
                            out.write(payload, start.toInt(), sliceLen)
                            out.flush()
                        } else {
                            val hdr = "HTTP/1.1 200 OK\r\n" +
                                "Content-Length: ${payload.size}\r\n" +
                                "Connection: close\r\n\r\n"
                            out.write(hdr.toByteArray(Charsets.ISO_8859_1))
                            out.write(payload)
                            out.flush()
                        }
                    }
                }
            }
        }
        acceptThread.isDaemon = true
        acceptThread.start()

        val tmpDir = File(System.getProperty("java.io.tmpdir"), "qd-updater-test-${System.nanoTime()}")
        try {
            val port = server.localPort
            val outParallel = File(tmpDir, "parallel.apk")
            val progressSeen = mutableListOf<Int>()
            AppUpdater.downloadFileParallel(
                url = "http://127.0.0.1:$port/app.apk",
                target = outParallel,
                expectedSha256 = expectedSha,
                threads = 8,
                minParallelBytes = 100_000L,
                onProgress = { pct -> synchronized(progressSeen) { progressSeen.add(pct) } },
            )
            assertTrue("Expected 1 probe + 8 chunk Range requests, got ${rangeHits.get()}", rangeHits.get() >= 9)
            assertArrayEquals(payload, outParallel.readBytes())
            assertEquals(100, progressSeen.lastOrNull())

            // Verify graceful fallback when server does not support Range requests
            val outSingle = File(tmpDir, "single.apk")
            AppUpdater.downloadFileParallel(
                url = "http://127.0.0.1:$port/single.apk",
                target = outSingle,
                expectedSha256 = expectedSha,
                threads = 8,
                minParallelBytes = 100_000L,
            )
            assertArrayEquals(payload, outSingle.readBytes())
        } finally {
            running.set(false)
            try { server.close() } catch (_: Exception) {}
            pool.shutdownNow()
            tmpDir.deleteRecursively()
        }
    }
}
