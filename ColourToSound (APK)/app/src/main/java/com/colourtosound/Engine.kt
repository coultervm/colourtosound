package com.colourtosound

// Pure-Kotlin port of colour_to_sound.py (no Android imports, so it can be unit-checked on a JVM).

import kotlin.math.*

const val SR = 48000
const val BLOCK = 512
private const val TWO_PI = 2.0 * PI

// ================================================================ music ====

object Music {
    val SCALES: Array<IntArray> = arrayOf(
        intArrayOf(0, 2, 4, 7, 9),
        intArrayOf(0, 3, 5, 7, 10),
        intArrayOf(0, 2, 4, 5, 7, 9, 11),
        intArrayOf(0, 2, 3, 5, 7, 8, 10),
        IntArray(12) { it },
    )
    val SCALE_LABELS = arrayOf(
        "Pentatonic major (5 notes, bright)",
        "Pentatonic minor (5 notes, dark)",
        "Major (7 notes, bright)",
        "Minor (7 notes, expressive)",
        "Chromatic (all 12 notes)",
    )
    val MODE_LABELS = arrayOf(
        "Hybrid (bass drone + triggered notes)",
        "Hold (a colour keeps sounding)",
        "Trigger (a note when a colour changes)",
        "Majority pluck (big colour areas pluck)",
    )
    val MODE_HINTS = arrayOf(
        "Low notes sustain like a drone; higher notes fire when a tile changes colour.",
        "Every colour you see sounds continuously, like an organ.",
        "Silence until a tile changes colour, then it plays a note that rings out.",
        "Large areas of one colour are plucked rather than droning; small spots sustain.",
    )
    // mode indices
    const val HYBRID = 0
    const val HOLD = 1
    const val TRIGGER = 2
    const val MAJORITY = 3

    private val NOTE_NAMES = arrayOf("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

    fun noteName(midi: Int): String =
        NOTE_NAMES[Math.floorMod(midi, 12)] + (Math.floorDiv(midi, 12) - 1)

    fun hz(midi: Int): Double = 440.0 * 2.0.pow((midi - 69) / 12.0)

    fun scaleNotes(root: Int, octaves: Int, scale: Int): IntArray {
        val steps = SCALES[scale]
        return IntArray(octaves * steps.size) { root + 12 * (it / steps.size) + steps[it % steps.size] }
    }

    class Key(val name: String, val pc: Int, val colour: String, val h: Double, val s: Double, val v: Double)

    // Scriabin's twelve keys in circle-of-fifths order, with his colours (hue deg, sat, value).
    val KEYS = listOf(
        Key("C", 0, "red", 0.0, 1.00, 1.00),
        Key("G", 7, "orange-pink", 20.0, 0.60, 1.00),
        Key("D", 2, "yellow", 55.0, 0.90, 1.00),
        Key("A", 9, "green", 120.0, 0.80, 0.80),
        Key("E", 4, "pearly blue-white", 200.0, 0.30, 1.00),
        Key("B", 11, "pale blue", 215.0, 0.55, 0.90),
        Key("F#", 6, "bright blue", 230.0, 0.90, 1.00),
        Key("Db", 1, "violet", 270.0, 0.75, 0.85),
        Key("Ab", 8, "purple-violet", 290.0, 0.55, 0.70),
        Key("Eb", 3, "steel", 215.0, 0.18, 0.75),
        Key("Bb", 10, "dark steel", 225.0, 0.30, 0.50),
        Key("F", 5, "dark red", 0.0, 1.00, 0.55),
    )
    val KEY_PC = IntArray(KEYS.size) { KEYS[it].pc }

    fun hsvToRgb(h: Double, s: Double, v: Double): DoubleArray {
        if (s == 0.0) return doubleArrayOf(v, v, v)
        val i = floor(h * 6.0).toInt()
        val f = h * 6.0 - i
        val p = v * (1.0 - s)
        val q = v * (1.0 - s * f)
        val t = v * (1.0 - s * (1.0 - f))
        return when (i % 6) {
            0 -> doubleArrayOf(v, t, p)
            1 -> doubleArrayOf(q, v, p)
            2 -> doubleArrayOf(p, v, t)
            3 -> doubleArrayOf(p, q, v)
            4 -> doubleArrayOf(t, p, v)
            else -> doubleArrayOf(v, p, q)
        }
    }

    /** ARGB colour of each key, for the little swatch in the preview. */
    val KEY_ARGB = IntArray(KEYS.size) {
        val k = KEYS[it]
        val c = hsvToRgb(k.h / 360.0, k.s, k.v)
        (0xFF shl 24) or ((255 * c[0]).toInt() shl 16) or ((255 * c[1]).toInt() shl 8) or (255 * c[2]).toInt()
    }
}

// ============================================================== parameters ==

/** Everything the UI can change. Fields are @Volatile: the UI, camera and audio threads all read them. */
class Params {
    // --- exposed in the settings screen ---
    @Volatile var master = 0.8
    @Volatile var mode = Music.HYBRID
    @Volatile var scale = 2                 // major
    @Volatile var keyFollowsColour = true   // Scriabin tuning vs plain hue spread
    @Volatile var octaveShift = 0
    @Volatile var sensitivity = 1.0         // 1.0 = original exposure of 0.35
    @Volatile var noteLen = 0.5
    @Volatile var change = 0.12
    @Volatile var detail = 1                // index into DETAIL

    // --- fixed at the original script's defaults (the "advanced" knobs are gone from the UI) ---
    val root = 48
    val octaves = 3
    val gate = 0.03
    val gamma = 1.7
    val keyHold = 1.0
    val retrigger = 0.08
    val majority = 0.25
    val bed = 0.18
    val droneMaxNote = 60
    val attack = 0.03
    val release = 0.25
    val glide = 0.06
    var brightnessLuma = false

    val exposure: Double get() = BASE_EXPOSURE / max(sensitivity, 0.05)

    fun resetToDefaults() {
        master = 0.8; mode = Music.HYBRID; scale = 2; keyFollowsColour = true; octaveShift = 0
        sensitivity = 1.0; noteLen = 0.5; change = 0.12; detail = 1
    }

    companion object {
        const val BASE_EXPOSURE = 0.35
        /** (short side, long side) tile counts. Index 1 = the original 6x8 grid. */
        val DETAIL = arrayOf(intArrayOf(3, 4), intArrayOf(6, 8), intArrayOf(9, 12), intArrayOf(12, 16))
        val DETAIL_LABELS = arrayOf("Coarse", "Medium", "Fine", "Very fine")
    }
}

// ================================================================ colour ====

private fun srgbToLinear(c: Double) = if (c <= 0.04045) c / 12.92 else ((c + 0.055) / 1.055).pow(2.4)
private fun linearToSrgb(c0: Double): Double {
    val c = max(c0, 0.0)
    return if (c <= 0.0031308) c * 12.92 else 1.055 * c.pow(1 / 2.4) - 0.055
}

class Cells(val gy: Int, val gx: Int) {
    val n = gy * gx
    val hue = DoubleArray(n)       // 0..360, NaN = grey
    val bright = DoubleArray(n)    // brightness measured on linear light
    val sat = DoubleArray(n)
    val pan = DoubleArray(n)       // -1..1
    val rgb = DoubleArray(n * 3)   // mean sRGB 0..1 per tile
}

/** small = per-tile mean sRGB (0..1), 3 values per tile, row-major. */
fun analyse(small: DoubleArray, gy: Int, gx: Int, luma: Boolean): Cells {
    val c = Cells(gy, gx)
    for (k in 0 until c.n) {
        val r = small[3 * k]; val g = small[3 * k + 1]; val b = small[3 * k + 2]
        c.rgb[3 * k] = r; c.rgb[3 * k + 1] = g; c.rgb[3 * k + 2] = b
        val lr = srgbToLinear(r); val lg = srgbToLinear(g); val lb = srgbToLinear(b)
        c.bright[k] = if (luma) 0.2126 * lr + 0.7152 * lg + 0.0722 * lb else max(lr, max(lg, lb))
        val er = linearToSrgb(lr); val eg = linearToSrgb(lg); val eb = linearToSrgb(lb)
        val mx = max(er, max(eg, eb)); val mn = min(er, min(eg, eb))
        val d = mx - mn
        val sd = max(d, 1e-12)
        val h6 = when {
            mx == er -> (((eg - eb) / sd) % 6.0 + 6.0) % 6.0
            mx == eg -> (eb - er) / sd + 2.0
            else -> (er - eg) / sd + 4.0
        } * 60.0
        val hue = if (d <= 1e-9) 0.0 else ((h6 % 360.0) + 360.0) % 360.0
        val sat = if (mx > 1e-9) (d / max(mx, 1e-12)).coerceIn(0.0, 1.0) else 0.0
        c.sat[k] = sat
        c.hue[k] = if (sat > 0.05) hue else Double.NaN
        c.pan[k] = if (gx > 1) -1.0 + 2.0 * (k % gx) / (gx - 1) else 0.0
    }
    return c
}

fun amplitudes(bright: DoubleArray, exposure: Double, gate: Double, gamma: Double): DoubleArray =
    DoubleArray(bright.size) {
        val v = (bright[it] / max(exposure, 1e-6)).coerceIn(0.0, 1.0)
        if (v < gate) 0.0 else ((v - gate) / max(1.0 - gate, 1e-6)).coerceAtLeast(0.0).pow(gamma)
    }

class LR(val L: DoubleArray, val R: DoubleArray)

fun cellsToTargets(cells: Cells, nVoices: Int, exposure: Double, gate: Double, gamma: Double, idx: IntArray): LR {
    val amp = amplitudes(cells.bright, exposure, gate, gamma)
    val count = DoubleArray(nVoices)
    for (k in 0 until cells.n) if (idx[k] >= 0 && amp[k] > 0) count[idx[k]] += 1.0
    val L = DoubleArray(nVoices); val R = DoubleArray(nVoices)
    for (k in 0 until cells.n) {
        if (idx[k] < 0 || amp[k] <= 0) continue
        val v = idx[k]
        val p = (cells.pan[k] + 1.0) * 0.25 * PI
        val share = 1.0 / count[v]
        L[v] += cos(p) * amp[k] * share
        R[v] += sin(p) * amp[k] * share
    }
    var busy = 0
    for (v in 0 until nVoices) if (L[v] + R[v] > 0.02) busy++
    val quiet = 1.0 / sqrt(max(1, busy).toDouble())
    for (v in 0 until nVoices) { L[v] *= quiet; R[v] *= quiet }
    return LR(L, R)
}

// ================================================================= tuner ====

class Tuner(gy: Int, gx: Int, root: Int, octaves: Int, scale: Int, rowOctaves: Boolean = true) {
    var key = 0
    private var cand = -1
    private var since = 0.0
    private var seen = false
    private var sig: List<Int>? = null

    var gy = 0; var gx = 0; var root = 0; var octaves = 0; var scale = 0
    var steps = IntArray(0); var m = 0; var n = 0
    var notes = IntArray(0)
    private var rowOctOn = IntArray(0)
    private var rowOctOff = IntArray(0)
    private var degree = IntArray(12)
    private var rowOct = IntArray(0)
    private var rowOctaves = true

    init { configure(gy, gx, root, octaves, scale, rowOctaves) }

    fun configure(gy: Int, gx: Int, root: Int, octaves: Int, scale: Int, rowOctaves: Boolean = true) {
        this.rowOctaves = rowOctaves
        val s = listOf(gy, gx, root, octaves, scale)
        if (s != sig) {
            sig = s
            this.gy = gy; this.gx = gx; this.root = root; this.octaves = octaves; this.scale = scale
            steps = Music.SCALES[scale]
            m = steps.size
            n = m * octaves
            notes = Music.scaleNotes(root, octaves, scale)
            rowOctOn = IntArray(gy) {
                val r = (it + 0.5) / gy
                min(((1.0 - r) * octaves).toInt(), octaves - 1)
            }
            rowOctOff = IntArray(gy)
            val cand = steps + steps.map { it + 12 }
            degree = IntArray(12) { r ->
                var best = 0; var bd = Int.MAX_VALUE
                for (i in cand.indices) { val d = abs(cand[i] - r); if (d < bd) { bd = d; best = i } }
                best
            }
        }
        rowOct = if (this.rowOctaves) rowOctOn else rowOctOff
    }

    /** colour -> index of the nearest Scriabin key, -1 = no colour */
    fun classify(cells: Cells): IntArray {
        val out = IntArray(cells.n) { -1 }
        for (k in 0 until cells.n) {
            val h = cells.hue[k]
            if (h.isNaN()) continue
            val s = cells.sat[k]
            val v = max(cells.rgb[3 * k], max(cells.rgb[3 * k + 1], cells.rgb[3 * k + 2]))
            val wh = (s / 0.35).coerceIn(0.15, 1.0)
            var best = 0; var bd = Double.MAX_VALUE
            for (i in Music.KEYS.indices) {
                val key = Music.KEYS[i]
                var dh = abs(h - key.h)
                dh = min(dh, 360.0 - dh) / 180.0
                val dist = wh * dh + 0.8 * abs(s - key.s) + 0.5 * abs(v - key.v)
                if (dist < bd) { bd = dist; best = i }
            }
            out[k] = best
        }
        return out
    }

    fun update(cells: Cells, amp: DoubleArray, now: Double, scriabin: Boolean, keyHold: Double,
               rowOctaves: Boolean): IntArray {
        this.rowOctaves = rowOctaves
        rowOct = if (rowOctaves) rowOctOn else rowOctOff

        if (!scriabin) {
            notes = Music.scaleNotes(root, octaves, scale)
            return IntArray(cells.n) {
                val h = cells.hue[it]
                if (h.isNaN()) -1 else (h / 360.0 * n).toInt().coerceIn(0, n - 1)
            }
        }

        val kidx = classify(cells)
        val counts = IntArray(Music.KEYS.size)
        var any = false
        for (k in 0 until cells.n) if (kidx[k] >= 0 && amp[k] > 0) { counts[kidx[k]]++; any = true }
        if (any) {
            var top = 0
            for (i in counts.indices) if (counts[i] > counts[top]) top = i
            if (!seen) { key = top; seen = true }
            if (top == key) cand = -1
            else if (top != cand) { cand = top; since = now }
            else if (now - since >= keyHold) { key = top; cand = -1 }
        }

        val tonic = Music.KEY_PC[key]
        val base = 12 * (root / 12) + tonic
        notes = IntArray(octaves * m) { base + 12 * (it / m) + steps[it % m] }

        return IntArray(cells.n) { k ->
            if (kidx[k] < 0) -1 else {
                val rel = Math.floorMod(Music.KEY_PC[kidx[k]] - tonic, 12)
                var deg = degree[rel]
                var oct = rowOct[k / gx] + (if (deg >= m) 1 else 0)
                if (deg >= m) deg = 0
                if (oct >= octaves) oct = octaves - 1
                (deg + m * oct).coerceIn(0, n - 1)
            }
        }
    }
}

// =========================================================== change trigger ==

class Trigger(val gy: Int, val gx: Int, val n: Int) {
    private val HOLD = 0.08
    private var ref: DoubleArray? = null
    private var last = DoubleArray(gy * gx) { -1e9 }
    private var L = DoubleArray(n)
    private var R = DoubleArray(n)
    private var hold = DoubleArray(n)
    private var t = Double.NaN

    fun reset() {
        ref = null
        last = DoubleArray(gy * gx) { -1e9 }
        L = DoubleArray(n); R = DoubleArray(n); hold = DoubleArray(n); t = Double.NaN
    }

    fun update(cells: Cells, now: Double, thresh: Double, noteLen: Double, gap: Double,
               exposure: Double, gate: Double, gamma: Double, idx: IntArray, voiceMask: BooleanArray?): LR {
        val dt = if (t.isNaN()) 0.0 else max(0.0, now - t)
        t = now

        val decay = exp(-dt / max(noteLen, 1e-3))
        for (v in 0 until n) if (now >= hold[v]) { L[v] *= decay; R[v] *= decay }

        val rgb = cells.rgb
        val r0 = ref
        if (r0 == null || r0.size != rgb.size) {
            ref = rgb.copyOf()
            return LR(L.copyOf(), R.copyOf())
        }

        val amp = amplitudes(cells.bright, exposure, gate, gamma)
        val fire = BooleanArray(cells.n)
        for (k in 0 until cells.n) {
            val dr = rgb[3 * k] - r0[3 * k]; val dg = rgb[3 * k + 1] - r0[3 * k + 1]; val db = rgb[3 * k + 2] - r0[3 * k + 2]
            val dist = sqrt(dr * dr + dg * dg + db * db) / sqrt(3.0)
            if (dist > thresh && (now - last[k]) >= gap) {
                fire[k] = true
                r0[3 * k] = rgb[3 * k]; r0[3 * k + 1] = rgb[3 * k + 1]; r0[3 * k + 2] = rgb[3 * k + 2]
                last[k] = now
            }
        }

        val count = IntArray(n)
        val sl = DoubleArray(n); val sr = DoubleArray(n)
        var any = false
        for (k in 0 until cells.n) {
            val v = idx[k]
            var play = fire[k] && v >= 0 && amp[k] > 0
            if (play && voiceMask != null && !voiceMask[v.coerceIn(0, n - 1)]) play = false
            if (!play) continue
            any = true
            val p = (cells.pan[k] + 1.0) * 0.25 * PI
            count[v]++
            sl[v] += cos(p) * amp[k]
            sr[v] += sin(p) * amp[k]
        }
        if (any) {
            for (v in 0 until n) if (count[v] > 0) {
                L[v] = max(L[v], sl[v] / count[v])
                R[v] = max(R[v], sr[v] / count[v])
                hold[v] = now + HOLD
            }
        }

        var busy = 0
        for (v in 0 until n) if (L[v] + R[v] > 0.02) busy++
        val quiet = 1.0 / sqrt(max(1, busy).toDouble())
        return LR(DoubleArray(n) { L[it] * quiet }, DoubleArray(n) { R[it] * quiet })
    }
}

// ============================================================ majority pluck ==

class Majority(val n: Int) {
    private val HOLD = 0.08
    private val SMOOTH = 0.18
    private var env = DoubleArray(n) { 1.0 }
    private var ref = DoubleArray(n)
    private var until = DoubleArray(n)
    private var isMaj = BooleanArray(n)
    private var level: DoubleArray? = null
    private var t = Double.NaN

    fun reset() {
        env = DoubleArray(n) { 1.0 }; ref = DoubleArray(n); until = DoubleArray(n)
        isMaj = BooleanArray(n); level = null; t = Double.NaN
    }

    fun update(L: DoubleArray, R: DoubleArray, cells: Cells, idx: IntArray, now: Double,
               exposure: Double, gate: Double, gamma: Double, change: Double, noteLen: Double,
               majority: Double, bed: Double): LR {
        val dt = if (t.isNaN()) 0.0 else max(0.0, now - t)
        t = now

        val amp = amplitudes(cells.bright, exposure, gate, gamma)
        val count = DoubleArray(n)
        var active = 0
        for (k in 0 until cells.n) if (idx[k] >= 0 && amp[k] > 0) { count[idx[k]] += 1.0; active++ }
        active = max(active, 1)
        val maj = BooleanArray(n) {
            if (majority > 1.0) count[it] >= majority
            else count[it] > 0 && count[it] / active >= max(majority, 1e-9)
        }

        val floor = bed.coerceIn(0.0, 0.95)
        val decay = exp(-dt / max(noteLen, 1e-3))
        for (v in 0 until n) if (now >= until[v]) env[v] = floor + (env[v] - floor) * decay

        val cur = DoubleArray(n) { max(L[it], R[it]) }
        var lv = level
        if (lv == null || lv.size != n) { lv = cur.copyOf(); level = lv }
        else { val a = 1.0 - exp(-dt / SMOOTH); for (v in 0 until n) lv[v] += (cur[v] - lv[v]) * a }

        for (v in 0 until n) {
            val step = max(0.03, change * ref[v])
            val fire = maj[v] && ((lv[v] > ref[v] + step) || (!isMaj[v] && lv[v] > 1e-3))
            val quieter = maj[v] && !fire && (lv[v] < ref[v] - 2.0 * step)
            if (quieter) ref[v] = lv[v] + step
            if (fire) { ref[v] = lv[v]; env[v] = 1.0; until[v] = now + HOLD }
        }
        isMaj = maj
        for (v in 0 until n) if (!maj[v]) { env[v] = 1.0; ref[v] = 0.0 }
        return LR(DoubleArray(n) { L[it] * env[it] }, DoubleArray(n) { R[it] * env[it] })
    }
}

// ============================================================ voice bank ====

class Bank(freqs: DoubleArray, private val sr: Int, @Volatile var attack: Double = 0.03,
           @Volatile var release: Double = 0.25, @Volatile var master: Double = 0.5,
           @Volatile var glide: Double = 0.06) {
    private var n = freqs.size
    private var f = freqs.copyOf()
    private var fTarget = freqs.copyOf()
    private var inc = DoubleArray(n) { TWO_PI * f[it] / sr }
    private var phase = DoubleArray(n)
    private var gainL = DoubleArray(n)
    private var gainR = DoubleArray(n)
    private var sumL = DoubleArray(BLOCK)
    private var sumR = DoubleArray(BLOCK)

    /** Retune. Same voice count: glide there. Different count: keep what fits. */
    fun setFreqs(freqs: DoubleArray) {
        if (freqs.size != f.size) {
            val keep = min(n, freqs.size)
            n = freqs.size
            f = freqs.copyOf(); fTarget = freqs.copyOf()
            inc = DoubleArray(n) { TWO_PI * f[it] / sr }
            phase = phase.copyOf(n).also { for (i in keep until n) it[i] = 0.0 }
            gainL = gainL.copyOf(n).also { for (i in keep until n) it[i] = 0.0 }
            gainR = gainR.copyOf(n).also { for (i in keep until n) it[i] = 0.0 }
        } else fTarget = freqs.copyOf()
    }

    /** Writes `count` stereo frames, interleaved, into out. */
    fun render(tL: DoubleArray, tR: DoubleArray, count: Int, out: FloatArray) {
        if (tL.size != n || tR.size != n) { java.util.Arrays.fill(out, 0, count * 2, 0f); return }
        if (sumL.size < count) { sumL = DoubleArray(count); sumR = DoubleArray(count) }

        var differs = false
        for (k in 0 until n) if (f[k] != fTarget[k]) { differs = true; break }
        if (differs) {
            if (glide <= 1e-4) f = fTarget.copyOf()
            else { val a = 1.0 - exp(-count / (glide * sr)); for (k in 0 until n) f[k] += (fTarget[k] - f[k]) * a }
            for (k in 0 until n) inc[k] = TWO_PI * f[k] / sr
        }

        val na = if (attack <= 1e-4) 1.0 else 1.0 - exp(-count / (attack * sr))
        val nr = if (release <= 1e-4) 1.0 else 1.0 - exp(-count / (release * sr))
        java.util.Arrays.fill(sumL, 0, count, 0.0)
        java.util.Arrays.fill(sumR, 0, count, 0.0)

        for (v in 0 until n) {
            val g0L = gainL[v]; val g0R = gainR[v]
            val g1L = g0L + (tL[v] - g0L) * (if (tL[v] > g0L) na else nr)
            val g1R = g0R + (tR[v] - g0R) * (if (tR[v] > g0R) na else nr)
            gainL[v] = g1L; gainR[v] = g1R

            val ph0 = phase[v]; val w = inc[v]
            if (max(max(g0L, g0R), max(g1L, g1R)) > 1e-9) {
                // rotate (sin, cos) one step per sample instead of calling sin() per sample
                val cs = cos(w); val sn = sin(w)
                var s = sin(ph0 + w); var c = cos(ph0 + w)
                val dL = (g1L - g0L) / count; val dR = (g1R - g0R) / count
                var gl = g0L; var gr = g0R
                for (i in 0 until count) {
                    val osc = s + 0.20 * (2.0 * s * c) + 0.08 * (3.0 * s - 4.0 * s * s * s)
                    sumL[i] += gl * osc; sumR[i] += gr * osc
                    gl += dL; gr += dR
                    val ns = s * cs + c * sn; c = c * cs - s * sn; s = ns
                }
            }
            phase[v] = (ph0 + w * count) % TWO_PI
        }

        val m = master
        for (i in 0 until count) {
            out[2 * i] = (tanh(sumL[i] * 1.2) * m).toFloat()
            out[2 * i + 1] = (tanh(sumR[i] * 1.2) * m).toFloat()
        }
    }
}

// ========================================================== mode + pipeline ==

class Targets(
    val notes: IntArray, val L: DoubleArray, val R: DoubleArray,
    val idx: IntArray, val gy: Int, val gx: Int, val keyArgb: Int, val keyName: String,
)

/** frame (tile colours) -> what every voice should be doing. One instance per camera thread. */
class Pipeline(private val p: Params) {
    private var tuner: Tuner? = null
    private var trigger: Trigger? = null
    private var majority: Majority? = null
    private var lastMode = -1

    fun process(small: DoubleArray, gy: Int, gx: Int, now: Double): Targets {
        val exposure = p.exposure
        val cells = analyse(small, gy, gx, p.brightnessLuma)
        val amp = amplitudes(cells.bright, exposure, p.gate, p.gamma)

        val tu = tuner ?: Tuner(gy, gx, p.root, p.octaves, p.scale).also { tuner = it }
        tu.configure(gy, gx, p.root, p.octaves, p.scale, true)
        val idx = tu.update(cells, amp, now, p.keyFollowsColour, p.keyHold, true)
        val shift = 12 * p.octaveShift
        val notes = IntArray(tu.notes.size) { tu.notes[it] + shift }
        val nv = notes.size

        var trg = trigger
        if (trg == null || trg.gy != gy || trg.gx != gx || trg.n != nv) { trg = Trigger(gy, gx, nv); trigger = trg }
        var maj = majority
        if (maj == null || maj.n != nv) { maj = Majority(nv); majority = maj }

        val mode = p.mode
        if (lastMode != mode) {            // re-learn the scene after a mode switch
            if (mode == Music.TRIGGER || mode == Music.HYBRID) trg.reset()
            else if (mode == Music.MAJORITY) maj.reset()
            lastMode = mode
        }

        val out: LR = when (mode) {
            Music.HYBRID -> {
                val ceiling = p.droneMaxNote + shift
                val droneMask = BooleanArray(nv) { notes[it] <= ceiling }
                val trigMask = BooleanArray(nv) { !droneMask[it] }
                val droneIdx = IntArray(idx.size) { if (idx[it] >= 0 && droneMask[idx[it]]) idx[it] else -1 }
                val d = cellsToTargets(cells, nv, exposure, p.gate, p.gamma, droneIdx)
                val t = trg.update(cells, now, p.change, p.noteLen, p.retrigger, exposure, p.gate, p.gamma, idx, trigMask)
                LR(DoubleArray(nv) { d.L[it] + t.L[it] }, DoubleArray(nv) { d.R[it] + t.R[it] })
            }
            Music.TRIGGER -> trg.update(cells, now, p.change, p.noteLen, p.retrigger, exposure, p.gate, p.gamma, idx, null)
            Music.MAJORITY -> {
                val h = cellsToTargets(cells, nv, exposure, p.gate, p.gamma, idx)
                maj.update(h.L, h.R, cells, idx, now, exposure, p.gate, p.gamma, p.change, p.noteLen, p.majority, p.bed)
            }
            else -> cellsToTargets(cells, nv, exposure, p.gate, p.gamma, idx)
        }
        val keyArgb = if (p.keyFollowsColour) Music.KEY_ARGB[tu.key] else 0
        val keyName = if (p.keyFollowsColour) "Key " + Music.KEYS[tu.key].name else ""
        return Targets(notes, out.L, out.R, idx, gy, gx, keyArgb, keyName)
    }
}
