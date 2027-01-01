package com.qwendive.mobile

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import java.io.ByteArrayOutputStream
import java.util.Locale
import kotlin.math.sqrt

/**
 * China-proof, zero-Google-dependency Android voice front-end:
 *   - Captures 16 kHz mono PCM directly via Android `AudioRecord` (with hardware AEC/NS when available).
 *   - Runs lightweight adaptive-noise-floor energy VAD on-device with a 320 ms pre-roll ring buffer
 *     so speech starts are never clipped and zero silent traffic is sent when idle.
 *   - Compresses each completed utterance to G.711 u-law (~16 KB/s) and streams it over QwenDive's
 *     existing WSS connection to the Gateway's CPU SenseVoice-int8 ASR engine — eliminating OEM /
 *     Google SpeechRecognizer `ERROR_NETWORK (err=2)` failures completely while keeping the APK ~1 MB.
 *   - Includes a strict TTS acoustic echo gate (`UtteranceProgressListener` + 450 ms tail cooldown)
 *     so spoken replies never loop back into the microphone.
 */
class VoiceController(
    private val context: Context,
    private val onAudioUtterance: (ByteArray, Float) -> Unit,
    private val onStatus: (String) -> Unit,
    private val onMicStopped: () -> Unit = {},
) : TextToSpeech.OnInitListener {

    private val mainHandler = Handler(Looper.getMainLooper())
    private var tts: TextToSpeech? = null
    private var ttsReady = false

    @Volatile
    private var continuous = false

    @Volatile
    private var captureThread: Thread? = null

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
            applyTtsLocale(AppConfig.getLang(context))
            try {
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
        }
    }

    fun setLanguage(lang: String) {
        applyTtsLocale(lang)
    }

    private fun applyTtsLocale(lang: String) {
        if (!ttsReady) return
        val loc = if (lang.trim().lowercase().startsWith("zh")) Locale.SIMPLIFIED_CHINESE else Locale.US
        try {
            tts?.language = loc
        } catch (_: Throwable) {
        }
    }

    fun speakIfEnabled(text: String, langOverride: String = "") {
        val clean = text.trim()
        if (!AppConfig.isTtsEnabled(context) || !ttsReady || clean.isEmpty()) return
        val effLang = langOverride.ifBlank { AppConfig.getLang(context) }
        val hasCjk = clean.any { it in '\u4e00'..'\u9fff' }
        applyTtsLocale(if (hasCjk) "zh" else effLang)
        val uttId = "qd-${System.currentTimeMillis()}"
        activeTtsUtteranceId = uttId
        ttsSpeaking = true
        mainHandler.post {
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
    }

    fun hasMicPermission(): Boolean {
        return context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
    }

    fun startListening(keepContinuous: Boolean = true) {
        if (!hasMicPermission()) {
            continuous = false
            onStatus("⚠️ Mic permission required — tap ⌨ to type")
            mainHandler.post { onMicStopped() }
            return
        }
        continuous = keepContinuous
        val tok = ++sessionToken
        stopCaptureThreadOnly()

        val worker = Thread({ runAudioCaptureLoop(tok) }, "QwenDive-AudioVAD")
        worker.isDaemon = true
        captureThread = worker
        worker.start()
    }

    fun stopListening() {
        continuous = false
        sessionToken++
        stopCaptureThreadOnly()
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

    private fun stopCaptureThreadOnly() {
        val prev = captureThread
        captureThread = null
        if (prev != null && prev !== Thread.currentThread()) {
            try {
                prev.interrupt()
            } catch (_: Throwable) {
            }
        }
    }

    private fun createAudioRecord(): AudioRecord? {
        val minBuf = AudioRecord.getMinBufferSize(
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        if (minBuf <= 0) return null
        val bufBytes = maxOf(minBuf * 2, FRAME_SAMPLES * 2 * 16)
        val sources = intArrayOf(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
            MediaRecorder.AudioSource.VOICE_RECOGNITION,
            MediaRecorder.AudioSource.MIC,
        )
        for (src in sources) {
            var rec: AudioRecord? = null
            try {
                rec = AudioRecord(
                    src,
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufBytes,
                )
                if (rec.state == AudioRecord.STATE_INITIALIZED) {
                    return rec
                }
                rec.release()
            } catch (_: Throwable) {
                try {
                    rec?.release()
                } catch (_: Throwable) {
                }
            }
        }
        return null
    }

    private fun runAudioCaptureLoop(tok: Int) {
        val recorder = createAudioRecord()
        if (recorder == null) {
            SessionLogBus.post("⚠️ Failed to open Android microphone — tap ⌨ to type")
            onStatus("⚠️ Mic unavailable — tap ⌨")
            mainHandler.post { onMicStopped() }
            return
        }

        var aec: AcousticEchoCanceler? = null
        var ns: NoiseSuppressor? = null
        try {
            if (AcousticEchoCanceler.isAvailable()) {
                aec = AcousticEchoCanceler.create(recorder.audioSessionId)?.apply { enabled = true }
            }
        } catch (_: Throwable) {
        }
        try {
            if (NoiseSuppressor.isAvailable()) {
                ns = NoiseSuppressor.create(recorder.audioSessionId)?.apply { enabled = true }
            }
        } catch (_: Throwable) {
        }

        val frame = ShortArray(FRAME_SAMPLES)
        val preRoll = ArrayDeque<ByteArray>(PRE_ROLL_FRAMES + 2)
        val speechBuf = ByteArrayOutputStream(SAMPLE_RATE * 4)

        var noiseFloor = 0.010f
        var onsetStreak = 0
        var inSpeech = false
        var speechFrames = 0
        var voicedFrames = 0
        var silenceFrames = 0
        var peakRms = 0f

        try {
            recorder.startRecording()
            onStatus(I18n.tr(context, "pill.listening"))

            while (continuous && tok == sessionToken && !Thread.currentThread().isInterrupted) {
                val read = recorder.read(frame, 0, FRAME_SAMPLES)
                if (read <= 0) {
                    if (read == AudioRecord.ERROR_INVALID_OPERATION || read == AudioRecord.ERROR_BAD_VALUE) {
                        break
                    }
                    continue
                }

                // Strictly mute mic input while Android TTS speaks + 450 ms room-reverb cooldown!
                if (isEchoSuppressed(ttsSpeaking, System.currentTimeMillis(), echoCooldownUntilMs)) {
                    if (inSpeech) {
                        inSpeech = false
                        speechBuf.reset()
                        speechFrames = 0
                        voicedFrames = 0
                        silenceFrames = 0
                        onsetStreak = 0
                    }
                    preRoll.clear()
                    continue
                }

                val rms = computeRms(frame, read)
                val ulawFrame = encodePcm16ToUlaw(frame, read)
                val startThresh = maxOf(SPEECH_MIN_RMS, noiseFloor * 2.5f)
                val contThresh = maxOf(SPEECH_MIN_RMS * 0.65f, noiseFloor * 1.75f)

                if (!inSpeech) {
                    if (preRoll.size >= PRE_ROLL_FRAMES) preRoll.removeFirst()
                    preRoll.addLast(ulawFrame)

                    if (rms >= startThresh) {
                        onsetStreak++
                        if (onsetStreak >= ONSET_CONFIRM_FRAMES) {
                            inSpeech = true
                            speechBuf.reset()
                            for (p in preRoll) speechBuf.write(p)
                            preRoll.clear()
                            speechFrames = onsetStreak
                            voicedFrames = onsetStreak
                            silenceFrames = 0
                            peakRms = rms
                            onsetStreak = 0
                            onStatus("🎙️ …")
                        }
                    } else {
                        onsetStreak = 0
                        noiseFloor = (noiseFloor * 0.95f + rms * 0.05f).coerceIn(0.004f, 0.030f)
                    }
                } else {
                    speechBuf.write(ulawFrame)
                    speechFrames++
                    if (rms > peakRms) peakRms = rms
                    if (rms >= contThresh) {
                        voicedFrames++
                        silenceFrames = 0
                    } else {
                        silenceFrames++
                    }

                    val reachedEnd = silenceFrames >= END_SILENCE_FRAMES || speechFrames >= MAX_SPEECH_FRAMES
                    if (reachedEnd) {
                        val payload = speechBuf.toByteArray()
                        val hadEnoughVoice = voicedFrames >= MIN_VOICED_FRAMES && peakRms >= SPEECH_MIN_RMS
                        val finalPeak = peakRms

                        inSpeech = false
                        speechBuf.reset()
                        speechFrames = 0
                        voicedFrames = 0
                        silenceFrames = 0
                        peakRms = 0f

                        if (hadEnoughVoice && payload.size >= MIN_UTTERANCE_BYTES) {
                            onAudioUtterance(payload, finalPeak)
                        } else {
                            onStatus(I18n.tr(context, "pill.listening"))
                        }
                    }
                }
            }
        } catch (e: Throwable) {
            if (continuous && tok == sessionToken) {
                SessionLogBus.post("⚠️ Mic capture error: ${e.message ?: e.javaClass.simpleName}")
                onStatus("⚠️ Mic error — tap ⌨")
                mainHandler.post { onMicStopped() }
            }
        } finally {
            try {
                recorder.stop()
            } catch (_: Throwable) {
            }
            try {
                recorder.release()
            } catch (_: Throwable) {
            }
            try {
                aec?.release()
            } catch (_: Throwable) {
            }
            try {
                ns?.release()
            } catch (_: Throwable) {
            }
        }
    }

    companion object {
        const val SAMPLE_RATE = 16000
        const val FRAME_SAMPLES = 512 // 32 ms @ 16 kHz
        const val PRE_ROLL_FRAMES = 10 // 320 ms pre-roll
        const val ONSET_CONFIRM_FRAMES = 2 // 64 ms speech onset confirmation
        const val END_SILENCE_FRAMES = 20 // 640 ms trailing silence -> avoid mid-sentence chopping
        const val MIN_VOICED_FRAMES = 6 // >= 192 ms real speech energy (reject brief transient noise)
        const val MAX_SPEECH_FRAMES = 375 // 12 s max utterance cap
        const val MIN_UTTERANCE_BYTES = 2400 // >= 150 ms u-law @ 16 kHz
        const val SPEECH_MIN_RMS = 0.022f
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

        fun computeRms(samples: ShortArray, count: Int = samples.size): Float {
            if (count <= 0) return 0f
            var sumSq = 0.0
            for (i in 0 until count) {
                val f = samples[i].toDouble() / 32768.0
                sumSq += f * f
            }
            return sqrt(sumSq / count.toDouble()).toFloat()
        }

        /** ITU-T G.711 u-law sample encoder matching Gateway `_build_ulaw_table()` bit-for-bit. */
        fun pcm16SampleToUlaw(sample: Int): Byte {
            var pcm = sample
            var sign = 0
            if (pcm < 0) {
                sign = 0x80
                pcm = -pcm
            }
            if (pcm > 32635) pcm = 32635
            pcm += 0x84
            var exp = 7
            var mask = 0x4000
            while (exp > 0 && (pcm and mask) == 0) {
                exp--
                mask = mask shr 1
            }
            val mant = (pcm shr (exp + 3)) and 0x0F
            return ((sign or (exp shl 4) or mant).inv() and 0xFF).toByte()
        }

        fun encodePcm16ToUlaw(samples: ShortArray, count: Int = samples.size): ByteArray {
            val out = ByteArray(count)
            for (i in 0 until count) {
                out[i] = pcm16SampleToUlaw(samples[i].toInt())
            }
            return out
        }
    }
}
