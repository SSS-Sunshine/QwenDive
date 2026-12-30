package com.qwendive.mobile

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.Settings
import androidx.core.content.FileProvider
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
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
 * Auto-updater for QwenDive Mobile (Android):
 *   1. Checks connected Gateway (`/api/client/latest`) first, falling back to GitHub Releases API.
 *   2. Downloads the APK into app-scoped storage with `.part` atomic rename & optional SHA-256 check.
 *   3. Launches Android's standard PackageInstaller via FileProvider (guiding user to grant
 *      "Install unknown apps" permission if not yet enabled).
 */
object AppUpdater {
    const val GITHUB_LATEST_API = "https://api.github.com/repos/SSS-Sunshine/QwenDive/releases/latest"
    const val CHECK_INTERVAL_MS = 60_000L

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

    fun parseGatewayManifest(rawJson: String): UpdateInfo? {
        return try {
            val obj = JSONObject(rawJson)
            val version = obj.optString("version", "").trim().removePrefix("v").removePrefix("V")
            if (version.isEmpty()) return null
            val notes = obj.optString("release_notes", "").trim()
            val platforms = obj.optJSONObject("platforms") ?: return null
            val apk = platforms.optJSONObject("android_apk") ?: return null
            val url = apk.optString("url", "").trim()
            val filename = apk.optString("filename", "").trim().ifEmpty { "QwenDive-Android-v$version.apk" }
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

    private fun buildClient(trustSelfSigned: Boolean, readTimeoutSec: Long = 15L): OkHttpClient {
        val b = OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(readTimeoutSec, TimeUnit.SECONDS)
            .followRedirects(true)
            .followSslRedirects(true)
        if (trustSelfSigned) {
            val trustAll = object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) = Unit
                override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) = Unit
                override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
            }
            val sslCtx = SSLContext.getInstance("TLS")
            sslCtx.init(null, arrayOf<TrustManager>(trustAll), SecureRandom())
            b.sslSocketFactory(sslCtx.socketFactory, trustAll)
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
                val client = buildClient(AppConfig.isTrustSelfSigned(ctx), readTimeoutSec = 8L)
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
                        if (info != null) return null
                    }
                }
            } catch (_: Exception) {
                // Fall through cleanly to GitHub Releases API
            }
        }

        // 2. Fallback feed: GitHub Releases latest
        return try {
            val client = buildClient(trustSelfSigned = false, readTimeoutSec = 10L)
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

    private fun sha256Hex(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { inp ->
            val buf = ByteArray(16 * 1024)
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

    fun downloadApk(ctx: Context, info: UpdateInfo, onProgress: (Int) -> Unit): File {
        val target = targetApkFile(ctx, info)
        if (target.isFile && target.length() > 100_000L) {
            if (info.sha256.isEmpty() || sha256Hex(target) == info.sha256) {
                onProgress(100)
                return target
            }
            target.delete()
        }

        val part = File(target.parentFile, "${target.name}.part")
        if (part.exists()) part.delete()

        val trustSelf = AppConfig.isTrustSelfSigned(ctx) &&
            !info.downloadUrl.contains("github.com", ignoreCase = true) &&
            !info.downloadUrl.contains("githubusercontent.com", ignoreCase = true)
        val client = buildClient(trustSelfSigned = trustSelf, readTimeoutSec = 60L)
        val req = Request.Builder()
            .url(info.downloadUrl)
            .header("User-Agent", "QwenDive-Android/${BuildConfig.VERSION_NAME}")
            .build()

        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw IllegalStateException("HTTP ${resp.code}")
            }
            val body = resp.body ?: throw IllegalStateException("Empty response body")
            val total = maxOf(body.contentLength(), info.sizeBytes)
            val md = MessageDigest.getInstance("SHA-256")
            var downloaded = 0L
            var lastPct = -1

            body.byteStream().use { inp ->
                FileOutputStream(part).use { out ->
                    val buf = ByteArray(32 * 1024)
                    while (true) {
                        val n = inp.read(buf)
                        if (n <= 0) break
                        out.write(buf, 0, n)
                        md.update(buf, 0, n)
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

            if (info.sha256.isNotEmpty()) {
                val actual = md.digest().joinToString("") { "%02x".format(it) }
                if (actual != info.sha256) {
                    part.delete()
                    throw IllegalStateException("SHA-256 mismatch")
                }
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

    /**
     * Trigger system APK installer. Returns `false` if the user must first grant
     * "Install unknown apps" permission (the settings page is opened automatically).
     */
    fun launchApkInstaller(activity: Activity, apkFile: File): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
            !activity.packageManager.canRequestPackageInstalls()
        ) {
            val permIntent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${activity.packageName}"),
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            activity.startActivity(permIntent)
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
}
