package com.qwendive.mobile

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import android.util.Log
import java.text.Normalizer

data class InstalledAppEntry(
    val label: String,
    val packageName: String,
    val normLabel: String,
    val phonetic: String,
)

data class LaunchOutcome(
    val ok: Boolean,
    val status: String,
    val detail: String,
    val candidates: List<String> = emptyList(),
    val installedHints: List<String> = emptyList(),
)

/**
 * Dynamic, zero-overfitting Android app catalog using PackageManager launcher discovery
 * plus general English phonetic normalization (no hardcoded app/brand lookup tables).
 */
object AppCatalog {
    private const val TAG = "QwenDiveCatalog"
    @Volatile
    private var cached: List<InstalledAppEntry> = emptyList()
    @Volatile
    private var cachedAtMs: Long = 0L

    fun normalizeText(raw: String): String {
        val nfkc = Normalizer.normalize(raw, Normalizer.Form.NFKC).lowercase().trim()
        return nfkc.replace(Regex("[\\s\\p{Punct}_]+"), "")
    }

    /** General phonetic normalization for ASR consonant confusions (v/w, ph/f, c/k/q, z/s, repeats). */
    fun phoneticEn(raw: String): String {
        val ascii = normalizeText(raw).filter { it in 'a'..'z' || it in '0'..'9' }
        if (ascii.isEmpty()) return ""
        return ascii
            .replace("ph", "f")
            .replace("v", "w")
            .replace("c", "k")
            .replace("q", "k")
            .replace("z", "s")
            .replace(Regex("(.)\\1+"), "$1")
    }

    fun isOrderedSubsequence(needle: String, haystack: String): Boolean {
        if (needle.length < 3 || needle.length > haystack.length) return false
        var i = 0
        for (ch in haystack) {
            if (i < needle.length && needle[i] == ch) i++
        }
        return i == needle.length
    }

    fun getInstalledApps(ctx: Context, forceRefresh: Boolean = false): List<InstalledAppEntry> {
        val now = System.currentTimeMillis()
        if (!forceRefresh && cached.isNotEmpty() && now - cachedAtMs < 60_000L) {
            return cached
        }
        val pm = ctx.packageManager
        val intent = Intent(Intent.ACTION_MAIN, null).apply {
            addCategory(Intent.CATEGORY_LAUNCHER)
        }
        val resolved = try {
            pm.queryIntentActivities(intent, android.content.pm.PackageManager.MATCH_ALL)
        } catch (e: Exception) {
            Log.w(TAG, "queryIntentActivities failed: ${e.message}")
            emptyList()
        }
        val seen = HashSet<String>()
        val list = ArrayList<InstalledAppEntry>()
        for (ri in resolved) {
            val pkg = ri.activityInfo?.packageName ?: continue
            if (pkg == ctx.packageName || !seen.add(pkg)) continue
            val label = try {
                ri.loadLabel(pm)?.toString()?.trim().orEmpty()
            } catch (_: Exception) {
                ""
            }.ifEmpty { pkg.substringAfterLast('.') }
            list.add(
                InstalledAppEntry(
                    label = label,
                    packageName = pkg,
                    normLabel = normalizeText(label),
                    phonetic = phoneticEn(label).ifEmpty { phoneticEn(pkg.substringAfterLast('.')) },
                )
            )
        }
        // OEM fallback: scan installed applications with valid launch intents (catches apps hidden by strict launcher filters)
        try {
            val installed = pm.getInstalledApplications(0)
            for (ai in installed) {
                val pkg = ai.packageName ?: continue
                if (pkg == ctx.packageName || seen.contains(pkg)) continue
                if (pm.getLaunchIntentForPackage(pkg) == null) continue
                seen.add(pkg)
                val label = try {
                    pm.getApplicationLabel(ai)?.toString()?.trim().orEmpty()
                } catch (_: Exception) {
                    ""
                }.ifEmpty { pkg.substringAfterLast('.') }
                list.add(
                    InstalledAppEntry(
                        label = label,
                        packageName = pkg,
                        normLabel = normalizeText(label),
                        phonetic = phoneticEn(label).ifEmpty { phoneticEn(pkg.substringAfterLast('.')) },
                    )
                )
            }
        } catch (e: Exception) {
            Log.w(TAG, "getInstalledApplications fallback failed: ${e.message}")
        }
        list.sortBy { it.label.lowercase() }
        cached = list
        cachedAtMs = now
        return list
    }

    fun tokenizeQuery(raw: String): List<String> {
        val nfkc = Normalizer.normalize(raw, Normalizer.Form.NFKC).lowercase().trim()
        return nfkc.split(Regex("[\\s\\p{Punct}_]+")).filter { it.length >= 2 }
    }

    fun resolveApp(query: String, apps: List<InstalledAppEntry>): Pair<InstalledAppEntry?, List<String>> {
        val qRaw = query.trim()
        val qNorm = normalizeText(qRaw)
        val qPhon = phoneticEn(qRaw)
        val qTokens = tokenizeQuery(qRaw)
        if (qNorm.isEmpty()) return Pair(null, emptyList())

        // 1. Exact package name or exact normalized display label
        apps.firstOrNull { it.packageName.equals(qRaw, ignoreCase = true) || it.normLabel == qNorm }
            ?.let { return Pair(it, listOf(it.label)) }

        // 2. Multi-token vendor+product scoring (e.g. "Google Maps" -> "Maps" / com.google.android.apps.maps
        // beats generic "Google" / com.google.android.googlequicksearchbox with ZERO app hardcoding!)
        if (qTokens.size >= 2) {
            val scoredMulti = apps.mapNotNull { entry ->
                val labelTokens = tokenizeQuery(entry.label).toSet()
                val pkgSegs = entry.packageName.lowercase().split('.').filter { it.length >= 2 }.toSet()
                val allSegs = labelTokens + pkgSegs
                val matchedTokens = qTokens.count { tok ->
                    tok in allSegs || entry.normLabel.contains(tok) || pkgSegs.any { it == tok }
                }
                if (matchedTokens == 0) return@mapNotNull null
                val lastTok = qTokens.last()
                val exactLastLabel = entry.normLabel == lastTok || lastTok in labelTokens
                val exactLastPkg = lastTok in pkgSegs
                val fullCover = matchedTokens == qTokens.size
                if (!fullCover && !exactLastLabel) return@mapNotNull null
                val score = (if (fullCover) 100 else 0) +
                    matchedTokens * 20 +
                    (if (exactLastLabel) 30 else 0) +
                    (if (exactLastPkg) 15 else 0) +
                    entry.normLabel.length.coerceAtMost(16)
                Pair(score, entry)
            }.sortedByDescending { it.first }

            if (scoredMulti.size == 1) {
                return Pair(scoredMulti[0].second, listOf(scoredMulti[0].second.label))
            }
            if (scoredMulti.size >= 2 && scoredMulti[0].first > scoredMulti[1].first + 10) {
                return Pair(scoredMulti[0].second, listOf(scoredMulti[0].second.label))
            }
        }

        // 3. Substring match on normalized display label or package-name segments
        val subMatches = apps.filter {
            (qNorm.length >= 2 && (it.normLabel.contains(qNorm) || (qNorm.contains(it.normLabel) && it.normLabel.length >= 2))) ||
                it.packageName.substringAfterLast('.').equals(qNorm, ignoreCase = true)
        }
        if (subMatches.size == 1) return Pair(subMatches[0], listOf(subMatches[0].label))
        if (subMatches.size > 1) {
            // Break ties when one candidate matches the specific trailing noun or full package segments
            if (qTokens.size >= 2) {
                val lastTok = qTokens.last()
                val specific = subMatches.filter {
                    it.normLabel == lastTok || it.packageName.substringAfterLast('.').equals(lastTok, ignoreCase = true)
                }
                if (specific.size == 1) return Pair(specific[0], listOf(specific[0].label))
            }
            // Prefer prefix / word-start matches over mid-word substring matches (e.g. "OP" -> "Opera" beats "Copilot")
            val prefixHits = subMatches.filter { entry ->
                entry.normLabel.startsWith(qNorm) ||
                    tokenizeQuery(entry.label).any { tok -> tok.startsWith(qNorm) }
            }
            if (prefixHits.size == 1) return Pair(prefixHits[0], listOf(prefixHits[0].label))
            if (prefixHits.size > 1) return Pair(null, prefixHits.take(6).map { it.label })
            return Pair(null, subMatches.take(6).map { it.label })
        }

        // 3.5 Package-name segment exact match fallback (helps when VLM uses English name on a localized ROM)
        if (qNorm.length >= 3) {
            val pkgSegHits = apps.filter { entry ->
                entry.packageName.lowercase().split('.').any { seg ->
                    seg.length >= 3 && seg != "com" && seg != "org" && seg != "net" && seg != "android" && seg != "apps" &&
                        (seg == qNorm || (qPhon.length >= 3 && phoneticEn(seg) == qPhon))
                }
            }
            if (pkgSegHits.size == 1) return Pair(pkgSegHits[0], listOf(pkgSegHits[0].label))
        }

        // 4. General phonetic / ordered-subsequence match (e.g. ASR consonant confusion)
        if (qPhon.length >= 3) {
            val phonExact = apps.filter { it.phonetic == qPhon }
            if (phonExact.size == 1) return Pair(phonExact[0], listOf(phonExact[0].label))
            val phonSub = apps.filter {
                it.phonetic.isNotEmpty() && (
                    it.phonetic.contains(qPhon) ||
                        qPhon.contains(it.phonetic) && it.phonetic.length >= 3 ||
                        isOrderedSubsequence(qPhon, it.phonetic)
                    )
            }
            if (phonSub.size == 1) return Pair(phonSub[0], listOf(phonSub[0].label))
            if (phonSub.isNotEmpty()) return Pair(null, phonSub.take(6).map { it.label })
        }

        return Pair(null, emptyList())
    }

    /**
     * Rank installed apps for VLM `INSTALLED_APPS` context without starving non-ASCII / localized apps
     * behind alphabetical `A..F` ASCII entries:
     *   1) Apps whose label or package segments overlap with `queryHint` come FIRST
     *   2) Non-ASCII (localized) & ASCII apps are interleaved fairly so CJK/Arabic/Cyrillic apps are always visible
     */
    fun rankAppsForContext(
        apps: List<InstalledAppEntry>,
        queryHint: String = "",
        limit: Int = 96,
    ): List<String> {
        if (apps.isEmpty()) return emptyList()
        val qNorm = normalizeText(queryHint)
        val qTokens = tokenizeQuery(queryHint)
        val qPhon = phoneticEn(queryHint)
        val out = ArrayList<String>(limit.coerceAtMost(apps.size))
        val seen = HashSet<String>()

        fun addLabel(entry: InstalledAppEntry) {
            if (out.size < limit && seen.add(entry.packageName)) {
                out.add(entry.label)
            }
        }

        if (qNorm.isNotEmpty()) {
            val scored = apps.mapNotNull { entry ->
                var score = 0
                if (entry.normLabel == qNorm) score += 200
                else if (entry.normLabel.isNotEmpty() && (qNorm.contains(entry.normLabel) || entry.normLabel.contains(qNorm))) score += 120
                for (tok in qTokens) {
                    if (tok.length >= 2 && (entry.normLabel.contains(tok) || entry.packageName.lowercase().contains(tok))) {
                        score += 50
                    }
                }
                // CJK character overlap boost for short localized phrases (e.g. "打开我的小米浏览器" -> "浏览器")
                if (score == 0 && entry.normLabel.length >= 2) {
                    var overlap = 0
                    for (ch in entry.normLabel) {
                        if (ch in '\u4e00'..'\u9fff' && qNorm.contains(ch)) overlap++
                    }
                    if (overlap >= 2) score += overlap * 35
                }
                if (score == 0 && qPhon.length >= 3 && entry.phonetic.isNotEmpty() &&
                    (entry.phonetic.contains(qPhon) || qPhon.contains(entry.phonetic))
                ) {
                    score += 40
                }
                if (score > 0) Pair(score, entry) else null
            }.sortedByDescending { it.first }
            for ((_, e) in scored) addLabel(e)
        }

        val localized = apps.filter { it.label.any { ch -> ch.code > 127 } }
        val ascii = apps.filter { it.label.all { ch -> ch.code <= 127 } }
        val maxN = maxOf(localized.size, ascii.size)
        for (i in 0 until maxN) {
            if (out.size >= limit) break
            if (i < localized.size) addLabel(localized[i])
            if (i < ascii.size) addLabel(ascii[i])
        }
        return out
    }

    fun launch(ctx: Context, query: String): LaunchOutcome {
        val raw = query.trim()
        if (raw.isEmpty()) {
            return LaunchOutcome(false, "empty", "Empty app target")
        }
        // Direct URL launch
        if (raw.startsWith("http://", true) || raw.startsWith("https://", true)) {
            return try {
                val intent = Intent(Intent.ACTION_VIEW, Uri.parse(raw)).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                ctx.startActivity(intent)
                LaunchOutcome(true, "launched", "Opened URL $raw")
            } catch (e: Exception) {
                LaunchOutcome(false, "error", "Failed to open URL: ${e.message}")
            }
        }

        // Direct Android Settings intent (works reliably even when OEM privacy guards filter launcher list)
        if (raw.equals("com.android.settings", true) || raw.equals("settings", true) || raw == "设置") {
            return try {
                val intent = Intent(Settings.ACTION_SETTINGS).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                ctx.startActivity(intent)
                LaunchOutcome(true, "launched", "Opened System Settings")
            } catch (e: Exception) {
                LaunchOutcome(false, "error", "Failed to open Settings: ${e.message}")
            }
        }

        // Direct package-name launch fallback (works even if OEM restricts queryIntentActivities)
        if (raw.contains('.') && !raw.contains(' ')) {
            val directIntent = ctx.packageManager.getLaunchIntentForPackage(raw)
            if (directIntent != null) {
                directIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED)
                return try {
                    ctx.startActivity(directIntent)
                    LaunchOutcome(true, "launched", "Launched package $raw")
                } catch (e: Exception) {
                    LaunchOutcome(false, "error", "Launch error for $raw: ${e.message}")
                }
            }
        }

        val apps = getInstalledApps(ctx)
        val (hit, candidates) = resolveApp(raw, apps)
        if (hit != null) {
            val launchIntent = ctx.packageManager.getLaunchIntentForPackage(hit.packageName)
            if (launchIntent != null) {
                launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED)
                return try {
                    ctx.startActivity(launchIntent)
                    LaunchOutcome(true, "launched", "Launched ${hit.label} (${hit.packageName})")
                } catch (e: Exception) {
                    LaunchOutcome(false, "error", "Launch error for ${hit.label}: ${e.message}")
                }
            }
        }

        val hints = rankAppsForContext(apps, queryHint = raw, limit = 60)
        val status = if (candidates.isNotEmpty()) "ambiguous" else "not_found"
        val detail = if (candidates.isNotEmpty()) {
            "Multiple apps match '$raw': ${candidates.joinToString(", ")}"
        } else {
            "App '$raw' not found among ${apps.size} launcher apps"
        }
        return LaunchOutcome(false, status, detail, candidates = candidates, installedHints = hints)
    }
}
