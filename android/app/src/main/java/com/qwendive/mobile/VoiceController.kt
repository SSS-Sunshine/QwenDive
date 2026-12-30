package com.qwendive.mobile

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import java.util.Locale

/**
 * Built-in zero-download Android voice front-end (SpeechRecognizer + optional silent-by-default TTS)
 * with instant mid-sentence stop-word preemption. Structured cleanly so offline sherpa-onnx
 * (Silero VAD + SenseVoice-Small int8) can be dropped in behind the same callbacks.
 */
class VoiceController(
    private val context: Context,
    private val onPartial: (String) -> Unit,
    private val onFinal: (String, Float) -> Unit,
    private val onStopIntent: () -> Unit,
    private val onStatus: (String) -> Unit,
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

    init {
        try {
            tts = TextToSpeech(context.applicationContext, this)
        } catch (_: Exception) {
            tts = null
        }
    }

    override fun onInit(status: Int) {
        ttsReady = status == TextToSpeech.SUCCESS
        if (ttsReady) {
            val loc = if (AppConfig.getLang(context) == "zh") Locale.SIMPLIFIED_CHINESE else Locale.US
            tts?.language = loc
        }
    }

    fun speakIfEnabled(text: String) {
        val clean = text.trim()
        if (!AppConfig.isTtsEnabled(context) || !ttsReady || clean.isEmpty()) return
        tts?.speak(clean, TextToSpeech.QUEUE_FLUSH, null, "qd-${System.currentTimeMillis()}")
    }

    fun stopSpeaking() {
        try {
            tts?.stop()
        } catch (_: Exception) {
        }
    }

    fun startListening(keepContinuous: Boolean = true) {
        continuous = keepContinuous
        mainHandler.post { startInternal() }
    }

    fun stopListening() {
        continuous = false
        listening = false
        mainHandler.post {
            mainHandler.removeCallbacksAndMessages(null)
            try {
                recognizer?.stopListening()
                recognizer?.cancel()
                recognizer?.destroy()
            } catch (_: Exception) {
            }
            recognizer = null
        }
    }

    fun release() {
        stopListening()
        stopSpeaking()
        try {
            tts?.shutdown()
        } catch (_: Exception) {
        }
        tts = null
    }

    private fun startInternal() {
        if (!SpeechRecognizer.isRecognitionAvailable(context)) {
            onStatus("SpeechRecognizer unavailable — use quick text input")
            return
        }
        try {
            recognizer?.destroy()
            val sr = SpeechRecognizer.createSpeechRecognizer(context)
            recognizer = sr
            peakRms = 0.04f
            sr.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {
                    listening = true
                    onStatus(I18n.tr(context, "pill.listening"))
                }

                override fun onBeginningOfSpeech() {
                    stopSpeaking()
                }

                override fun onRmsChanged(rmsdB: Float) {
                    // Convert SpeechRecognizer dB (-2..10) to normalized 0.01..0.12 RMS scale
                    val norm = ((rmsdB + 2f).coerceIn(0f, 12f) / 100f).coerceAtLeast(0.015f)
                    if (norm > peakRms) peakRms = norm
                }

                override fun onBufferReceived(buffer: ByteArray?) = Unit

                override fun onEndOfSpeech() {
                    listening = false
                }

                override fun onError(error: Int) {
                    listening = false
                    if (error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS) {
                        continuous = false
                        onStatus("⚠️ Microphone permission required")
                        return
                    }
                    if (error == SpeechRecognizer.ERROR_AUDIO) {
                        onStatus("⚠️ Mic busy or audio error")
                    }
                    if (continuous) {
                        val delay = when (error) {
                            SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> 700L
                            SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> 1200L
                            else -> 380L
                        }
                        mainHandler.postDelayed({ if (continuous) startInternal() }, delay)
                    }
                }

                override fun onResults(results: Bundle?) {
                    listening = false
                    val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()?.trim().orEmpty()
                    if (text.isNotEmpty()) {
                        if (isStopPhrase(text)) {
                            onStopIntent()
                        } else {
                            onFinal(text, peakRms)
                        }
                    }
                    if (continuous) {
                        mainHandler.postDelayed({ if (continuous) startInternal() }, 250L)
                    }
                }

                override fun onPartialResults(partialResults: Bundle?) {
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
        } catch (e: Exception) {
            listening = false
            onStatus("Mic error: ${e.message}")
        }
    }

    companion object {
        private val STOP_SET = setOf(
            "停", "停一下", "停止", "别动", "别点了", "暂停", "急停", "stop", "halt", "abort", "cancel"
        )

        fun isStopPhrase(text: String): Boolean {
            val clean = text.trim().lowercase().trimEnd('。', '.', '!', '！', ',', '，')
            return clean in STOP_SET
        }
    }
}
