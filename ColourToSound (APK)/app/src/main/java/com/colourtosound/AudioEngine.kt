package com.colourtosound

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.util.Log
import kotlin.math.max

/** Streams the oscillator bank to the speaker from its own high-priority thread. */
class AudioEngine(private val p: Params) {
    /** Latest voice targets from the camera thread. Replaced atomically as one object. */
    @Volatile var targets: Targets? = null
    @Volatile private var running = false
    private var thread: Thread? = null

    fun start() {
        if (running) return
        running = true
        thread = Thread({ loop() }, "colour-audio").also { it.priority = Thread.MAX_PRIORITY; it.start() }
    }

    fun stop() {
        running = false
        thread?.join(800)
        thread = null
    }

    private fun freqs(notes: IntArray) = DoubleArray(notes.size) { Music.hz(notes[it]) }

    private fun loop() {
        val channel = AudioFormat.CHANNEL_OUT_STEREO
        val encoding = AudioFormat.ENCODING_PCM_FLOAT
        val track = try {
            val minBuf = AudioTrack.getMinBufferSize(SR, channel, encoding)
            AudioTrack.Builder()
                .setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build())
                .setAudioFormat(
                    AudioFormat.Builder().setEncoding(encoding).setSampleRate(SR).setChannelMask(channel).build())
                .setBufferSizeInBytes(max(minBuf, BLOCK * 2 * 4 * 3))
                .setTransferMode(AudioTrack.MODE_STREAM)
                .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
                .build()
        } catch (e: Exception) {
            Log.e("ColourToSound", "audio init failed", e)
            running = false
            return
        }
        track.play()

        val out = FloatArray(BLOCK * 2)
        var bank: Bank? = null
        while (running) {
            val t = targets
            if (t == null) {
                java.util.Arrays.fill(out, 0f)
            } else {
                var b = bank
                if (b == null) {
                    b = Bank(freqs(t.notes), SR, p.attack, p.release, p.master, p.glide)
                    bank = b
                } else {
                    b.setFreqs(freqs(t.notes))
                }
                b.master = p.master; b.attack = p.attack; b.release = p.release; b.glide = p.glide
                b.render(t.L, t.R, BLOCK, out)
            }
            val written = track.write(out, 0, out.size, AudioTrack.WRITE_BLOCKING)
            if (written < 0) { Log.e("ColourToSound", "audio write error $written"); break }
        }
        try { track.stop() } catch (_: Exception) {}
        track.release()
    }
}
