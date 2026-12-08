// JVM-only check: renders the script's built-in demo with the Kotlin engine and writes demo_kt.f32
// (raw little-endian float32, interleaved stereo) so it can be compared with the Python render.
import com.colourtosound.*
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.*

const val FPS = 30

fun hsv(h: Double, s: Double, v: Double): IntArray {          // matches hsv_frames(), incl. uint8 truncation
    val c = (v.coerceIn(0.0, 1.0) * s).coerceIn(0.0, 1.0)
    val hp = (h % 360.0 + 360.0) % 360.0 / 60.0
    val x = c * (1 - abs(hp % 2 - 1)); val m = v.coerceIn(0.0, 1.0) - c
    val (r, g, b) = when {
        hp < 1 -> Triple(c, x, 0.0); hp < 2 -> Triple(x, c, 0.0); hp < 3 -> Triple(0.0, c, x)
        hp < 4 -> Triple(0.0, x, c); hp < 5 -> Triple(x, 0.0, c); else -> Triple(c, 0.0, x)
    }
    return intArrayOf(((r + m).coerceIn(0.0, 1.0) * 255).toInt(), ((g + m).coerceIn(0.0, 1.0) * 255).toInt(), ((b + m).coerceIn(0.0, 1.0) * 255).toInt())
}

fun demoFrame(t: Double): Array<IntArray> {                     // 240x320, one colour per column
    val cols = Array(320) { IntArray(3) }
    if (t < 7.5) { val c = hsv(t / 7.5 * 360, 1.0, 0.55); for (x in 0 until 320) cols[x] = c }
    else if (t < 11) { val k = sin((t - 7.5) / 3.5 * PI).pow(2); val c = hsv(300.0, 1.0, 0.05 + 0.6 * k); for (x in 0 until 320) cols[x] = c }
    else if (t < 15) { val l = hsv(0.0, 1.0, 0.6); val r = hsv(220.0, 1.0, 0.6); for (x in 0 until 320) cols[x] = if (x < 160) l else r }
    else { val k = max(0.0, 1 - (t - 15) / 2); val c = hsv(140.0, 0.6, 0.6 * k); for (x in 0 until 320) cols[x] = c }
    return cols
}

fun blockMean(cols: Array<IntArray>, gy: Int, gx: Int): DoubleArray {
    val out = DoubleArray(gy * gx * 3)
    val xs = IntArray(gx + 1) { (320.0 * it / gx).toInt() }
    for (j in 0 until gy) for (i in 0 until gx) for (ch in 0 until 3) {
        var s = 0.0; var n = 0
        for (x in xs[i] until xs[i + 1]) { s += cols[x][ch] / 255.0; n++ }
        out[(j * gx + i) * 3 + ch] = s / n            // frame is uniform vertically
    }
    return out
}

fun main(args: Array<String>) {
    val mode = args.getOrNull(0)?.toInt() ?: Music.HYBRID
    val p = Params(); p.mode = mode
    val (gy, gx) = 6 to 8
    val pipe = Pipeline(p)
    val spf = SR / FPS
    val bank = Bank(DoubleArray(0).let { _ -> Music.scaleNotes(48, 3, p.scale).map { Music.hz(it) }.toDoubleArray() },
        SR, p.attack, p.release, p.master, p.glide)
    val total = (17 * FPS)
    val audio = FloatArray(total * spf * 2)
    var pos = 0
    var t0: Targets? = null
    var tAcc = 0.0                     // the Python demo accumulates t += 1/30 in floating point
    for (i in 0 until total) {
        val now = i / FPS.toDouble()
        val tg = pipe.process(blockMean(demoFrame(tAcc), gy, gx), gy, gx, now)
        t0 = tg
        tAcc += 1.0 / FPS
        bank.setFreqs(DoubleArray(tg.notes.size) { Music.hz(tg.notes[it]) })
        var written = 0
        val buf = FloatArray(BLOCK * 2)
        while (written < spf) {
            val n = min(BLOCK, spf - written)
            bank.render(tg.L, tg.R, n, buf)
            System.arraycopy(buf, 0, audio, pos, n * 2); pos += n * 2; written += n
        }
    }
    val bb = ByteBuffer.allocate(audio.size * 4).order(ByteOrder.LITTLE_ENDIAN)
    for (f in audio) bb.putFloat(f)
    File("demo_kt_$mode.f32").writeBytes(bb.array())
    var pk = 0f; var ss = 0.0
    for (f in audio) { pk = max(pk, abs(f)); ss += f * f }
    println("mode $mode: peak %.3f rms %.4f samples %d".format(pk, sqrt(ss / audio.size), audio.size / 2))
}
