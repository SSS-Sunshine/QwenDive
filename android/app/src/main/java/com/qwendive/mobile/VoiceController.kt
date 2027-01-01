package com.qwendive.mobile

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognitionService
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import java.util.Locale

/**
 * ANR-proof Android voice front-end (SpeechRecognizer + optional silent-by-default TTS)
 * with runtime permission checks, OEM RecognitionService availability probing, exponential
 * backoff, and automatic 3-strike circuit breaking so missing/broken OEM speech engines
 * NEVER freeze the UI thread or trigger crash-restart loops.
 */
class VoiceController(
    private val context: Context,
    private val onPartial: (String) -> Unit,
    private val onFinal: (String, Float) -> Unit,
    private val onStopIntent: () -> Unit,
    private val onStatus: (String) -> Unit,
    private val onMicStopped: () -> Unit = {},
) : TextToSpeech.OnInitListener {

    private val mainHandler = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    @Volatile
    private var continuous = false
    @Volatile
    private var listening = false
    @Volatile
    private var peakRms = 0.04f
    @Volatile
    private var lastStartMs = 0L
    @Volatile
    private var consecutiveFastErrors = 0
    @Volatile
    private var sessionToken = 0
    @Volatile
    private var ttsSpeaking = false
    @Volatile
    private var echoCooldownUntilMs = 0L
    @Volatile
    private var activeTtsUtteranceId = ""
    private var ttsSafetyRunnable: Runnable? = null

    init {
        try {
            tts = TextToSpeech(context.applicationContext, this)
        } catch (_: Throwable) {
            tts = null
        }
    }

    override fun onInit(status: Int) {
        ttsReady = status == TextToSpeech.SUCCESS
        if (ttsReady) {
            val loc = if (AppConfig.getLang(context) == "zh") Locale.SIMPLIFIED_CHINESE else Locale.US
            try {
                tts?.language = loc
                tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) {
                        ttsSpeaking = true
                    }

                    override fun onDone(utteranceId: String?) {
                        onTtsFinished(utteranceId)
                    }

                    @Deprecated("Deprecated in Android API")
                    override fun onError(utteranceId: String?) {
                        onTtsFinished(utteranceId)
                    }

                    override fun onError(utteranceId: String?, errorCode: Int) {
                        onTtsFinished(utteranceId)
                    }

                    override fun onStop(utteranceId: String?, interrupted: Boolean) {
                        onTtsFinished(utteranceId)
                    }
                })
            } catch (_: Throwable) {
            }
        }
    }

    private fun onTtsFinished(utteranceId: String?) {
        if (utteranceId != null && activeTtsUtteranceId.isNotEmpty() && utteranceId != activeTtsUtteranceId) {
            return
        }
        ttsSpeaking = false
        echoCooldownUntilMs = System.currentTimeMillis() + TTS_ECHO_TAIL_COOLDOWN_MS
        mainHandler.post {
            ttsSafetyRunnable?.let { mainHandler.removeCallbacks(it) }
            ttsSafetyRunnable = null
            if (continuous) {
                val tok = ++sessionToken
                mainHandler.postDelayed({
                    if (continuous && !ttsSpeaking && tok == sessionToken) {
                        startInternal(tok)
                    }
                }, TTS_ECHO_TAIL_COOLDOWN_MS)
            }
        }
    }

    fun speakIfEnabled(text: String) {
        val clean = text.trim()
        if (!AppConfig.isTtsEnabled(context) || !ttsReady || clean.isEmpty()) return
        val uttId = "qd-${System.currentTimeMillis()}"
        activeTtsUtteranceId = uttId
        ttsSpeaking = true
        mainHandler.post {
            // Suspend SpeechRecognizer while TTS plays so Android speaker output NEVER loops back into ASR!
            sessionToken++
            listening = false
            destroyRecognizerSafely()
            ttsSafetyRunnable?.let { mainHandler.removeCallbacks(it) }
            val fallbackMs = (clean.length * 320L).coerceIn(2500L, 15_000L)
            val watchdog = Runnable {
                if (activeTtsUtteranceId == uttId && ttsSpeaking) {
                    onTtsFinished(uttId)
                }
            }
            ttsSafetyRunnable = watchdog
            mainHandler.postDelayed(watchdog, fallbackMs)
            try {
                val rc = tts?.speak(clean, TextToSpeech.QUEUE_FLUSH, null, uttId)
                if (rc != TextToSpeech.SUCCESS) {
                    onTtsFinished(uttId)
                }
            } catch (_: Throwable) {
                onTtsFinished(uttId)
            }
        }
    }

    fun stopSpeaking() {
        val wasSpeaking = ttsSpeaking
        ttsSpeaking = false
        echoCooldownUntilMs = System.currentTimeMillis() + 250L
        mainHandler.post {
            ttsSafetyRunnable?.let { mainHandler.removeCallbacks(it) }
            ttsSafetyRunnable = null
        }
        try {
            tts?.stop()
        } catch (_: Throwable) {
        }
        if (wasSpeaking && continuous) {
            val tok = ++sessionToken
            mainHandler.postDelayed({
                if (continuous && !ttsSpeaking && tok == sessionToken) {
                    startInternal(tok)
                }
            }, 250L)
        }
    }

    fun hasMicPermission(): Boolean {
        return context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
    }

    fun hasSpeechService(): Boolean {
        return try {
            if (!SpeechRecognizer.isRecognitionAvailable(context)) return false
            val services = context.packageManager.queryIntentServices(
                Intent(RecognitionService.SERVICE_INTERFACE),
                0,
            )
            services.isNotEmpty()
        } catch (_: Throwable) {
            false
        }
    }

    fun startListening(keepContinuous: Boolean = true) {
        if (!hasMicPermission()) {
            continuous = false
            listening = false
            onStatus("⚠️ Mic permission required — tap ⌨ to type")
            mainHandler.post { onMicStopped() }
            return
        }
        continuous = keepContinuous
        consecutiveFastErrors = 0
        val tok = ++sessionToken
        mainHandler.post {
            if (tok == sessionToken) startInternal(tok)
        }
    }

    fun stopListening() {
        continuous = false
        listening = false
        sessionToken++
        mainHandler.post {
            mainHandler.removeCallbacksAndMessages(null)
            destroyRecognizerSafely()
        }
    }

    fun release() {
        stopListening()
        stopSpeaking()
        try {
            tts?.shutdown()
        } catch (_: Throwable) {
        }
        tts = null
    }

    private fun destroyRecognizerSafely() {
        val sr = recognizer
        recognizer = null
        if (sr != null) {
            try {
                sr.cancel()
            } catch (_: Throwable) {
            }
            try {
                sr.destroy()
            } catch (_: Throwable) {
            }
        }
    }

    private fun tripCircuitBreaker(reason: String) {
        continuous = false
        listening = false
        sessionToken++
        mainHandler.removeCallbacksAndMessages(null)
        destroyRecognizerSafely()
        onStatus(reason)
        onMicStopped()
    }

    private fun startInternal(tok: Int) {
        if (tok != sessionToken) return
        if (!hasMicPermission()) {
            tripCircuitBreaker("⚠️ Mic permission required")
            return
        }
        if (!hasSpeechService()) {
            tripCircuitBreaker("⚠️ No system speech engine — use ⌨ keyboard")
            return
        }
        try {
            destroyRecognizerSafely()
            val sr = SpeechRecognizer.createSpeechRecognizer(context)
            recognizer = sr
            peakRms = 0.04f
            lastStartMs = System.currentTimeMillis()
            sr.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {
                    if (tok != sessionToken) return
                    listening = true
                    onStatus(I18n.tr(context, "pill.listening"))
                }

                override fun onBeginningOfSpeech() {
                    if (tok != sessionToken) return
                    consecutiveFastErrors = 0
                    stopSpeaking()
                }

                override fun onRmsChanged(rmsdB: Float) {
                    if (tok != sessionToken) return
                    val norm = ((rmsdB + 2f).coerceIn(0f, 12f) / 100f).coerceAtLeast(0.015f)
                    if (norm > peakRms) peakRms = norm
                }

                override fun onBufferReceived(buffer: ByteArray?) = Unit

                override fun onEndOfSpeech() {
                    listening = false
                }

                override fun onError(error: Int) {
                    if (tok != sessionToken) return
                    listening = false
                    val elapsed = System.currentTimeMillis() - lastStartMs

                    if (error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS) {
                        tripCircuitBreaker("⚠️ Microphone permission required")
                        return
                    }

                    // Benign silence / timeout errors do not count as engine crashes
                    val isSilenceTimeout = (
                        error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT ||
                            error == SpeechRecognizer.ERROR_NO_MATCH
                        )
                    if (!isSilenceTimeout || elapsed < 600L) {
                        consecutiveFastErrors++
                    } else {
                        consecutiveFastErrors = 0
                    }

                    // Circuit breaker: stop infinite UI-freezing restart loops on broken OEM speech engines!
                    if (consecutiveFastErrors >= MAX_CONSECUTIVE_ERRORS) {
                        SessionLogBus.post("⚠️ System speech engine failed $consecutiveFastErrors times (err=$error) — switched to text mode")
                        tripCircuitBreaker("⚠️ Voice engine unavailable — tap ⌨ to type")
                        return
                    }

                    if (error == SpeechRecognizer.ERROR_AUDIO) {
                        onStatus("⚠️ Mic busy — retrying…")
                    }

                    if (continuous) {
                        val backoff = when {
                            consecutiveFastErrors >= 2 -> 2000L
                            error == SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> 1100L
                            error == SpeechRecognizer.ERROR_NETWORK || error == SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> 1600L
                            isSilenceTimeout -> 450L
                            else -> 900L
                        }
                        mainHandler.postDelayed({
                            if (continuous && tok == sessionToken) startInternal(tok)
                        }, backoff)
                    }
                }

                override fun onResults(results: Bundle?) {
                    if (tok != sessionToken) return
                    listening = false
                    consecutiveFastErrors = 0
                    val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()?.trim().orEmpty()
                    if (text.isNotEmpty() && !isEchoSuppressed(ttsSpeaking, System.currentTimeMillis(), echoCooldownUntilMs)) {
                        if (isStopPhrase(text)) {
                            onStopIntent()
                        } else {
                            onFinal(text, peakRms)
                        }
                    }
                    if (continuous && !ttsSpeaking) {
                        mainHandler.postDelayed({
                            if (continuous && !ttsSpeaking && tok == sessionToken) startInternal(tok)
                        }, 350L)
                    }
                }

                override fun onPartialResults(partialResults: Bundle?) {
                    if (tok != sessionToken) return
                    if (isEchoSuppressed(ttsSpeaking, System.currentTimeMillis(), echoCooldownUntilMs)) return
                    val text = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()?.trim().orEmpty()
                    if (text.isNotEmpty()) {
                        onPartial(text)
                        if (isStopPhrase(text)) {
                            onStopIntent()
                        }
                    }
                }

                override fun onEvent(eventType: Int, params: Bundle?) = Unit
            })

            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                val sysIsZh = Locale.getDefault().language.startsWith("zh", ignoreCase = true)
                val langTag = if (AppConfig.getLang(context) == "zh" || sysIsZh) "zh-CN" else "en-US"
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, langTag)
            }
            sr.startListening(intent)
        } catch (e: Throwable) {
            listening = false
            consecutiveFastErrors++
            if (consecutiveFastErrors >= MAX_CONSECUTIVE_ERRORS) {
                tripCircuitBreaker("⚠️ Voice engine error — tap ⌨ to type")
            } else {
                onStatus("Mic error: ${e.message}")
            }
        }
    }

    companion object {
        const val MAX_CONSECUTIVE_ERRORS = 3
        const val TTS_ECHO_TAIL_COOLDOWN_MS = 450L

        private val STOP_SET = setOf(
            "停", "停一下", "停止", "别动", "别点了", "暂停", "急停", "stop", "halt", "abort", "cancel"
        )

        fun isEchoSuppressed(ttsSpeaking: Boolean, nowMs: Long, echoCooldownUntilMs: Long): Boolean {
            return ttsSpeaking || nowMs < echoCooldownUntilMs
        }

        fun isStopPhrase(text: String): Boolean {
            val clean = text.trim().lowercase().trimEnd('。', '.', '!', '！', ',', '，')
            return clean in STOP_SET
        }
    }
}
