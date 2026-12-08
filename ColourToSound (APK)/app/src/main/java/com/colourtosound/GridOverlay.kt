package com.colourtosound

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.view.View
import kotlin.math.min

/** Draws the tile grid, each tile's note, and the current Scriabin key over the camera preview. */
class GridOverlay(context: Context) : View(context) {
    @Volatile private var targets: Targets? = null
    @Volatile private var uw = 3
    @Volatile private var uh = 4
    @Volatile var showGrid = true

    private val d = resources.displayMetrics.density
    private val line = Paint().apply {
        color = 0x99FFFFFF.toInt(); style = Paint.Style.STROKE; strokeWidth = 1f * d
    }
    private val text = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.WHITE; textAlign = Paint.Align.CENTER }
    private val outline = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.BLACK; textAlign = Paint.Align.CENTER; style = Paint.Style.STROKE; strokeWidth = 3f * d
    }
    private val swatch = Paint()
    private val swatchEdge = Paint().apply { color = Color.WHITE; style = Paint.Style.STROKE; strokeWidth = 1.5f * d }

    fun update(t: Targets, uw: Int, uh: Int) {
        targets = t; this.uw = uw; this.uh = uh
        postInvalidateOnAnimation()
    }

    override fun onDraw(canvas: Canvas) {
        val t = targets ?: return
        if (!showGrid) return
        // the preview is letterboxed (FIT_CENTER), so work out exactly where the picture sits
        val scale = min(width.toFloat() / uw, height.toFloat() / uh)
        val rw = uw * scale; val rh = uh * scale
        val left = (width - rw) / 2f; val top = (height - rh) / 2f
        val cw = rw / t.gx; val ch = rh / t.gy

        for (j in 0..t.gy) canvas.drawLine(left, top + j * ch, left + rw, top + j * ch, line)
        for (i in 0..t.gx) canvas.drawLine(left + i * cw, top, left + i * cw, top + rh, line)

        if (cw >= 26 * d && ch >= 18 * d) {
            val size = (min(cw, ch) * 0.30f).coerceIn(10f * d, 18f * d)
            text.textSize = size; outline.textSize = size
            for (j in 0 until t.gy) for (i in 0 until t.gx) {
                val v = t.idx[j * t.gx + i]
                if (v < 0 || v >= t.notes.size) continue
                val label = Music.noteName(t.notes[v])
                val cx = left + (i + 0.5f) * cw
                val cy = top + (j + 0.5f) * ch + size * 0.35f
                canvas.drawText(label, cx, cy, outline)
                canvas.drawText(label, cx, cy, text)
            }
        }

        if (t.keyArgb != 0) {
            val s = 22f * d
            swatch.color = t.keyArgb
            canvas.drawRect(left + 8 * d, top + 8 * d, left + 8 * d + s, top + 8 * d + s, swatch)
            canvas.drawRect(left + 8 * d, top + 8 * d, left + 8 * d + s, top + 8 * d + s, swatchEdge)
            text.textSize = 14f * d; outline.textSize = 14f * d
            text.textAlign = Paint.Align.LEFT; outline.textAlign = Paint.Align.LEFT
            canvas.drawText(t.keyName, left + 8 * d + s + 6 * d, top + 8 * d + s * 0.8f, outline)
            canvas.drawText(t.keyName, left + 8 * d + s + 6 * d, top + 8 * d + s * 0.8f, text)
            text.textAlign = Paint.Align.CENTER; outline.textAlign = Paint.Align.CENTER
        }
    }
}
