package com.qwendive.mobile

import android.app.Activity
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.Settings
import androidx.core.content.FileProvider
import okhttp3.ConnectionPool
import okhttp3.Dispatcher
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.Callable
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

data class UpdateInfo(
    val version: String,
    val releaseNotes: String,
    val filename: String,
    val downloadUrl: String,
    val sizeBytes: Long,
    val sha256: String,
)

/**
 * High-speed 8-thread auto-updater for QwenDive Mobile (Android):
 *   1. Checks connected Gateway (`/api/client/latest`) first, falling back to GitHub Releases API.
 *   2. Downloads the APK into app-scoped storage using 8 concurrent HTTP Range threads
 *      (`FileChannel` lock-free positional writes + per-chunk retry + seamless single-stream fallback),
 *      with optional SHA-256 verification and `.part` atomic rename.
 *   3. Installs via Android's native `PackageInstaller.Session` (256 KB buffered streaming into the
 *      system install session, avoiding FileProvider Binder IPC copy overhead) with automatic
 *      `FileProvider` + `Intent.ACTION_VIEW` fallback for OEM compatibility.
 */
object AppUpdater {
    const val GITHUB_LATEST_API = "https://api.github.com/repos/SSS-Sunshine/QwenDive/releases/latest"
    const val CHECK_INTERVAL_MS = 60_000L
    const val DOWNLOAD_THREADS = 8
    const val MIN_MULTITHREAD_BYTES = 512L * 1024L
    const val ACTION_INSTALL_COMMIT = "com.qwendive.mobile.INSTALL_COMMIT"
    private const val CHUNK_MAX_RETRIES = 3
    private const val STREAM_BUF_BYTES = 256 * 1024

    fun parseVersionTuple(raw: String): List<Int> {
        val cleaned = raw.trim()
            .removePrefix("v")
            .removePrefix("V")
            .substringBefore("-")
            .substringBefore("+")
        if (cleaned.isEmpty()) return listOf(0)
        return cleaned.split(".").map { part ->
            part.takeWhile { it.isDigit() }.toIntOrNull() ?: 0
        }
    }

    fun isNewerVersion(remote: String, local: String): Boolean {
        val r = parseVersionTuple(remote)
        val l = parseVersionTuple(local)
        val n = maxOf(r.size, l.size)
        for (i in 0 until n) {
            val rv = r.getOrElse(i) { 0 }
            val lv = l.getOrElse(i) { 0 }
            if (rv != lv) return rv > lv
        }
        return false
    }

    /** Partition `totalBytes` into up to `threadCount` inclusive `[start, end]` byte ranges. */
    fun computeByteRanges(totalBytes: Long, threadCount: Int = DOWNLOAD_THREADS): List<Pair<Long, Long>> {
        if (totalBytes <= 0L) return emptyList()
        val parts = threadCount.coerceIn(1, 16).coerceAtMost(totalBytes.coerceAtMost(16L).toInt())
        val base = totalBytes / parts
        val rem = totalBytes % parts
        val ranges = ArrayList<Pair<Long, Long>>(parts)
        var offset = 0L
        for (i in 0 until parts) {
            val len = base + if (i < rem) 1L else 0L
            if (len <= 0L) continue
            ranges.add(offset to (offset + len - 1L))
            offset += len
        }
        return ranges
    }

    fun parseGatewayManifest(rawJson: String): UpdateInfo? {
        return try {
            val obj = JSONObject(rawJson)
            val version = obj.optString("version", "").trim().removePrefix("v").removePrefix("V")
            if (version.isEmpty()) return null
            val notes = obj.optString("release_notes", "").trim()
            val platforms = obj.optJSONObject("platforms") ?: return null
            val apk = platforms.optJSONObject("android_apk") ?: return null
            val url = apk.optString("url", "").trim()
            val filename = apk.optString("filename", "").trim().ifEmpty { "QwenDive-v$version.apk" }
            if (url.isEmpty()) return null
            UpdateInfo(
                version = version,
                releaseNotes = notes,
                filename = filename,
                downloadUrl = url,
                sizeBytes = apk.optLong("size", 0L),
                sha256 = apk.optString("sha256", "").trim().lowercase(),
            )
        } catch (_: Exception) {
            null
        }
    }

    fun parseGithubRelease(rawJson: String): UpdateInfo? {
        return try {
            val obj = JSONObject(rawJson)
            val tag = obj.optString("tag_name", "").trim()
            val version = tag.removePrefix("v").removePrefix("V")
            if (version.isEmpty()) return null
            val notes = obj.optString("body", "").trim().take(280)
            val assets = obj.optJSONArray("assets") ?: return null
            for (i in 0 until assets.length()) {
                val a = assets.optJSONObject(i) ?: continue
                val name = a.optString("name", "").trim()
                val url = a.optString("browser_download_url", "").trim()
                if (name.lowercase().endsWith(".apk") && url.isNotEmpty()) {
                    return UpdateInfo(
                        version = version,
                        releaseNotes = notes,
                        filename = name,
                        downloadUrl = url,
                        sizeBytes = a.optLong("size", 0L),
                        sha256 = "",
                    )
                }
            }
            null
        } catch (_: Exception) {
            null
        }
    }

    private fun buildClient(trustSelfSigned: Boolean, readTimeoutSec: Long = 15L, maxConcurrency: Int = DOWNLOAD_THREADS): OkHttpClient {
        val dispatcher = Dispatcher().apply {
            maxRequests = maxOf(32, maxConcurrency * 4)
            maxRequestsPerHost = maxOf(16, maxConcurrency * 2)
        }
        val b = OkHttpClient.Builder()
            .dispatcher(dispatcher)
            .connectionPool(ConnectionPool(maxOf(8, maxConcurrency), 30, TimeUnit.SECONDS))
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(readTimeoutSec, TimeUnit.SECONDS)
            .followRedirects(true)
            .followSslRedirects(true)
        if (trustSelfSigned) {
            val expectedPin = AppConfig.builtInCertSha256()
            val trustManager = object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) = Unit
                override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                    if (expectedPin.isNotEmpty()) {
                        val leaf = chain?.firstOrNull()
                            ?: throw CertificateException("Server presented no TLS certificate")
                        val digest = MessageDigest.getInstance("SHA-256").digest(leaf.encoded)
                            .joinToString("") { "%02x".format(it) }
                        if (!MessageDigest.isEqual(digest.toByteArray(), expectedPin.toByteArray())) {
                            throw CertificateException("Server TLS certificate SHA-256 pin mismatch")
                        }
                    }
                }
                override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
            }
            val sslCtx = SSLContext.getInstance("TLS")
            sslCtx.init(null, arrayOf<TrustManager>(trustManager), SecureRandom())
            b.sslSocketFactory(sslCtx.socketFactory, trustManager)
            b.hostnameVerifier { _, _ -> true }
        }
        return b.build()
    }

    fun fetchLatestUpdate(ctx: Context): UpdateInfo? {
        val localVer = BuildConfig.VERSION_NAME
        val ua = "QwenDive-Android/$localVer"

        // 1. Primary feed: hosted Gateway `/api/client/latest`
        val srv = AppConfig.getServerUrl(ctx)
        if (srv.isNotBlank() && !srv.contains("YOUR_SERVER_HOST", ignoreCase = true)) {
            val gwUrl = AppConfig.buildHttpApiUrl(srv, "/api/client/latest")
            try {
                val client = buildClient(AppConfig.isTrustSelfSigned(ctx), readTimeoutSec = 8L, maxConcurrency = 2)
                val req = Request.Builder()
                    .url(gwUrl)
                    .header("Accept", "application/json")
                    .header("User-Agent", ua)
                    .build()
                client.newCall(req).execute().use { resp ->
                    if (resp.isSuccessful) {
                        val body = resp.body?.string().orEmpty()
                        val info = parseGatewayManifest(body)
                        if (info != null && isNewerVersion(info.version, localVer)) {
                            return info
                        }
                    }
                }
            } catch (_: Exception) {
                // Fall through cleanly to GitHub Releases API
            }
        }

        // 2. Fallback feed: GitHub Releases latest
        return try {
            val client = buildClient(trustSelfSigned = false, readTimeoutSec = 10L, maxConcurrency = 2)
            val req = Request.Builder()
                .url(GITHUB_LATEST_API)
                .header("Accept", "application/vnd.github+json")
                .header("User-Agent", ua)
                .build()
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return null
                val body = resp.body?.string().orEmpty()
                val info = parseGithubRelease(body)
                if (info != null && isNewerVersion(info.version, localVer)) info else null
            }
        } catch (_: Exception) {
            null
        }
    }

    internal fun sha256Hex(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { inp ->
            val buf = ByteArray(STREAM_BUF_BYTES)
            while (true) {
                val n = inp.read(buf)
                if (n <= 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    fun targetApkFile(ctx: Context, info: UpdateInfo): File {
        val baseDir = ctx.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: ctx.cacheDir
        val dir = File(baseDir, "updates/${info.version}")
        if (!dir.exists()) dir.mkdirs()
        return File(dir, info.filename)
    }

    private data class RangeProbe(
        val finalUrl: String,
        val totalBytes: Long,
        val supportsRanges: Boolean,
    )

    private fun probeRangeSupport(client: OkHttpClient, url: String, userAgent: String, hintSize: Long): RangeProbe {
        // Probe with a 1-byte Range GET (works uniformly across GitHub CDN, S3, Nginx, and FastAPI,
        // even on servers that reject HEAD or strip Accept-Ranges on HEAD).
        try {
            val req = Request.Builder()
                .url(url)
                .header("User-Agent", userAgent)
                .header("Range", "bytes=0-0")
                .get()
                .build()
            client.newCall(req).execute().use { resp ->
                val resolvedUrl = resp.request.url.toString()
                if (resp.code == 206) {
                    val cr = resp.header("Content-Range").orEmpty()
                    val slashIdx = cr.lastIndexOf('/')
                    val total = if (slashIdx > 0) cr.substring(slashIdx + 1).trim().toLongOrNull() ?: -1L else -1L
                    val effective = if (total > 0L) total else hintSize
                    if (effective > 0L) {
                        return RangeProbe(resolvedUrl, effective, true)
                    }
                }
                if (resp.isSuccessful) {
                    val cl = resp.header("Content-Length")?.toLongOrNull() ?: resp.body?.contentLength() ?: -1L
                    val acceptRanges = resp.header("Accept-Ranges").orEmpty().contains("bytes", ignoreCase = true)
                    val effective = maxOf(cl, hintSize)
                    return RangeProbe(resolvedUrl, effective, acceptRanges && effective > 0L)
                }
            }
        } catch (_: Exception) {
            // Fall back cleanly to single-stream download
        }
        return RangeProbe(url, hintSize, false)
    }

    /**
     * Core 8-thread parallel HTTP Range downloader (pure JVM / OkHttp, unit-testable without Android Context).
     * Automatically falls back to single-stream when the server doesn't advertise byte ranges or for small files.
     */
    internal fun downloadFileParallel(
        url: String,
        target: File,
        expectedSha256: String = "",
        hintSize: Long = 0L,
        trustSelfSigned: Boolean = false,
        userAgent: String = "QwenDive-Android/${BuildConfig.VERSION_NAME}",
        threads: Int = DOWNLOAD_THREADS,
        minParallelBytes: Long = MIN_MULTITHREAD_BYTES,
        onProgress: (Int) -> Unit = {},
    ): File {
        target.parentFile?.let { if (!it.exists()) it.mkdirs() }
        val cleanSha = expectedSha256.trim().lowercase()
        val part = File(target.parentFile, "${target.name}.part")
        if (part.exists()) part.delete()

        val effectiveThreads = threads.coerceIn(1, 16)
        val client = buildClient(
            trustSelfSigned = trustSelfSigned,
            readTimeoutSec = 60L,
            maxConcurrency = effectiveThreads,
        )

        val probe = if (effectiveThreads > 1) {
            probeRangeSupport(client, url, userAgent, hintSize)
        } else {
            RangeProbe(url, hintSize, false)
        }

        val usedParallel = probe.supportsRanges && probe.totalBytes >= minParallelBytes && effectiveThreads > 1
        if (usedParallel) {
            downloadWithThreads(
                client = client,
                url = probe.finalUrl,
                part = part,
                totalBytes = probe.totalBytes,
                userAgent = userAgent,
                threads = effectiveThreads,
                onProgress = onProgress,
            )
        } else {
            downloadSingleStream(
                client = client,
                url = probe.finalUrl,
                part = part,
                hintSize = maxOf(probe.totalBytes, hintSize),
                userAgent = userAgent,
                onProgress = onProgress,
            )
        }

        if (cleanSha.isNotEmpty()) {
            val actual = sha256Hex(part)
            if (actual != cleanSha) {
                part.delete()
                throw IllegalStateException("SHA-256 mismatch")
            }
        }

        if (target.exists()) target.delete()
        if (!part.renameTo(target)) {
            part.copyTo(target, overwrite = true)
            part.delete()
        }
        onProgress(100)
        return target
    }

    private fun downloadWithThreads(
        client: OkHttpClient,
        url: String,
        part: File,
        totalBytes: Long,
        userAgent: String,
        threads: Int,
        onProgress: (Int) -> Unit,
    ) {
        val ranges = computeByteRanges(totalBytes, threads)
        val downloaded = AtomicLong(0L)
        val lastPctLock = Any()
        var lastPct = -1

        fun reportDelta(delta: Int) {
            val cur = downloaded.addAndGet(delta.toLong())
            val pct = ((cur * 100L) / totalBytes).toInt().coerceIn(0, 99)
            synchronized(lastPctLock) {
                if (pct > lastPct) {
                    lastPct = pct
                    onProgress(pct)
                }
            }
        }

        val raf = RandomAccessFile(part, "rw")
        val pool = Executors.newFixedThreadPool(ranges.size)
        try {
            raf.setLength(totalBytes)
            val channel = raf.channel
            val futures = ranges.map { (start, end) ->
                pool.submit(
                    Callable<Long> {
                        val expectedLen = end - start + 1L
                        var lastErr: Exception? = null
                        for (attempt in 1..CHUNK_MAX_RETRIES) {
                            var writtenInAttempt = 0L
                            try {
                                val req = Request.Builder()
                                    .url(url)
                                    .header("User-Agent", userAgent)
                                    .header("Range", "bytes=$start-$end")
                                    .build()
                                client.newCall(req).execute().use { resp ->
                                    if (resp.code != 206 && !(resp.isSuccessful && start == 0L && expectedLen == totalBytes)) {
                                        throw IllegalStateException("Range chunk HTTP ${resp.code}")
                                    }
                                    val body = resp.body ?: throw IllegalStateException("Empty chunk body")
                                    body.byteStream().use { inp ->
                                        val buf = ByteArray(64 * 1024)
                                        var pos = start
                                        while (true) {
                                            val n = inp.read(buf)
                                            if (n <= 0) break
                                            val remaining = (end - pos + 1L).coerceAtLeast(0L)
                                            if (remaining == 0L) break
                                            val toWrite = minOf(n.toLong(), remaining).toInt()
                                            val bb = ByteBuffer.wrap(buf, 0, toWrite)
                                            while (bb.hasRemaining()) {
                                                val w = channel.write(bb, pos)
                                                pos += w.toLong()
                                            }
                                            writtenInAttempt += toWrite.toLong()
                                            reportDelta(toWrite)
                                        }
                                    }
                                }
                                if (writtenInAttempt != expectedLen) {
                                    throw IllegalStateException("Short chunk read: $writtenInAttempt/$expectedLen")
                                }
                                return@Callable writtenInAttempt
                            } catch (e: Exception) {
                                lastErr = e
                                if (writtenInAttempt > 0L) {
                                    downloaded.addAndGet(-writtenInAttempt)
                                }
                                if (attempt < CHUNK_MAX_RETRIES) {
                                    try {
                                        Thread.sleep(300L * attempt)
                                    } catch (_: InterruptedException) {
                                        Thread.currentThread().interrupt()
                                        throw e
                                    }
                                }
                            }
                        }
                        throw lastErr ?: IllegalStateException("Chunk download failed")
                    }
                )
            }

            var sum = 0L
            for (f in futures) {
                sum += f.get()
            }
            if (sum != totalBytes) {
                throw IllegalStateException("Parallel download size mismatch: $sum/$totalBytes")
            }
            channel.force(false)
        } catch (e: Exception) {
            pool.shutdownNow()
            try { raf.close() } catch (_: Exception) {}
            part.delete()
            throw e
        } finally {
            pool.shutdown()
            try { raf.close() } catch (_: Exception) {}
        }
    }

    private fun downloadSingleStream(
        client: OkHttpClient,
        url: String,
        part: File,
        hintSize: Long,
        userAgent: String,
        onProgress: (Int) -> Unit,
    ) {
        val req = Request.Builder()
            .url(url)
            .header("User-Agent", userAgent)
            .build()
        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw IllegalStateException("HTTP ${resp.code}")
            }
            val body = resp.body ?: throw IllegalStateException("Empty response body")
            val total = maxOf(body.contentLength(), hintSize)
            var downloaded = 0L
            var lastPct = -1

            body.byteStream().use { inp ->
                FileOutputStream(part).use { out ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        val n = inp.read(buf)
                        if (n <= 0) break
                        out.write(buf, 0, n)
                        downloaded += n
                        if (total > 0L) {
                            val pct = ((downloaded * 100L) / total).toInt().coerceIn(0, 99)
                            if (pct != lastPct) {
                                lastPct = pct
                                onProgress(pct)
                            }
                        }
                    }
                    out.flush()
                }
            }
        }
    }

    fun downloadApk(ctx: Context, info: UpdateInfo, onProgress: (Int) -> Unit): File {
        val target = targetApkFile(ctx, info)
        if (target.isFile && target.length() > 100_000L) {
            if (info.sha256.isEmpty() || sha256Hex(target) == info.sha256) {
                onProgress(100)
                return target
            }
            target.delete()
        }

        val trustSelf = AppConfig.isTrustSelfSigned(ctx) &&
            !info.downloadUrl.contains("github.com", ignoreCase = true) &&
            !info.downloadUrl.contains("githubusercontent.com", ignoreCase = true)
        val cleanSha = info.sha256.trim().lowercase()
        if (trustSelf && !(cleanSha.length == 64 && cleanSha.all { it in '0'..'9' || it in 'a'..'f' })) {
            throw IllegalStateException("Refusing self-signed gateway APK without valid SHA-256 digest")
        }
        return downloadFileParallel(
            url = info.downloadUrl,
            target = target,
            expectedSha256 = info.sha256,
            hintSize = info.sizeBytes,
            trustSelfSigned = trustSelf,
            userAgent = "QwenDive-Android/${BuildConfig.VERSION_NAME}",
            threads = DOWNLOAD_THREADS,
            onProgress = onProgress,
        )
    }

    fun hasInstallPermission(activity: Activity): Boolean {
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.O ||
            activity.packageManager.canRequestPackageInstalls()
    }

    fun requestInstallPermission(activity: Activity) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val permIntent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${activity.packageName}"),
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            activity.startActivity(permIntent)
        }
    }

    /**
     * Stream the downloaded APK directly into Android's native `PackageInstaller.Session` (256 KB buffer),
     * avoiding the slow legacy FileProvider Binder IPC copy path. Should be called off the UI thread.
     * Returns `true` if the session was committed to PackageInstaller (result arrives at `MainActivity.onNewIntent`).
     */
    fun commitPackageInstallerSession(activity: Activity, apkFile: File): Boolean {
        if (!hasInstallPermission(activity)) return false
        var session: PackageInstaller.Session? = null
        return try {
            val installer = activity.packageManager.packageInstaller
            val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
                setAppPackageName(activity.packageName)
                setSize(apkFile.length())
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
                }
            }
            val sessionId = installer.createSession(params)
            session = installer.openSession(sessionId)
            BufferedInputStream(FileInputStream(apkFile), STREAM_BUF_BYTES).use { inp ->
                session.openWrite("base.apk", 0, apkFile.length()).use { out ->
                    val buf = ByteArray(STREAM_BUF_BYTES)
                    while (true) {
                        val n = inp.read(buf)
                        if (n <= 0) break
                        out.write(buf, 0, n)
                    }
                    session.fsync(out)
                }
            }
            val callbackIntent = Intent(activity, MainActivity::class.java).apply {
                action = ACTION_INSTALL_COMMIT
                addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
            }
            val piFlags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE
            } else {
                PendingIntent.FLAG_UPDATE_CURRENT
            }
            val pendingIntent = PendingIntent.getActivity(activity, sessionId, callbackIntent, piFlags)
            session.commit(pendingIntent.intentSender)
            true
        } catch (_: Exception) {
            try { session?.abandon() } catch (_: Exception) {}
            false
        } finally {
            try { session?.close() } catch (_: Exception) {}
        }
    }

    /** Fallback legacy FileProvider + Intent.ACTION_VIEW installer for OEM ROMs that restrict PackageInstaller sessions. */
    fun launchLegacyApkInstaller(activity: Activity, apkFile: File): Boolean {
        if (!hasInstallPermission(activity)) {
            requestInstallPermission(activity)
            return false
        }
        val uri = FileProvider.getUriForFile(
            activity,
            "${BuildConfig.APPLICATION_ID}.fileprovider",
            apkFile,
        )
        val installIntent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        activity.startActivity(installIntent)
        return true
    }

    /**
     * Trigger system APK installer. Returns `false` if the user must first grant
     * "Install unknown apps" permission (the settings page is opened automatically).
     */
    fun launchApkInstaller(activity: Activity, apkFile: File): Boolean {
        return launchLegacyApkInstaller(activity, apkFile)
    }
}
