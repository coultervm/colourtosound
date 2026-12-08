package com.colourtosound

import java.nio.ByteBuffer

/**
 * Average colour of each tile of the *upright* picture, read straight out of a camera frame.
 *
 * The camera delivers the frame in sensor orientation; `rotation` is how far it must be turned
 * clockwise to be upright. We map every upright sample point back to the sensor frame instead of
 * rotating a copy, so the grid, the panning and the "higher in the picture = higher octave" rule
 * follow what the person actually sees. `mirror` is for the front camera, whose preview is shown flipped.
 *
 * Each tile is averaged from an S x S lattice of sample points: ~100x cheaper than touching every pixel.
 * `buf` holds RGBA bytes (CameraX OUTPUT_IMAGE_FORMAT_RGBA_8888). out gets 3 values (0..1 sRGB) per tile.
 */
object TileSampler {
    private const val S = 6

    fun sample(buf: ByteBuffer, w: Int, h: Int, rowStride: Int, pixelStride: Int,
               rotation: Int, mirror: Boolean, gy: Int, gx: Int, out: DoubleArray) {
        val sideways = rotation % 180 != 0
        val uw = if (sideways) h else w
        val uh = if (sideways) w else h
        val norm = 1.0 / (255.0 * S * S)
        for (j in 0 until gy) {
            for (i in 0 until gx) {
                var r = 0; var g = 0; var b = 0
                for (sy in 0 until S) {
                    val v = (((j + (sy + 0.5) / S) * uh) / gy).toInt().coerceIn(0, uh - 1)
                    for (sx in 0 until S) {
                        var u = (((i + (sx + 0.5) / S) * uw) / gx).toInt().coerceIn(0, uw - 1)
                        if (mirror) u = uw - 1 - u
                        val x: Int; val y: Int
                        when (rotation) {
                            0 -> { x = u; y = v }
                            90 -> { x = v; y = h - 1 - u }
                            180 -> { x = w - 1 - u; y = h - 1 - v }
                            else -> { x = w - 1 - v; y = u }
                        }
                        val pos = y * rowStride + x * pixelStride
                        r += buf.get(pos).toInt() and 0xFF
                        g += buf.get(pos + 1).toInt() and 0xFF
                        b += buf.get(pos + 2).toInt() and 0xFF
                    }
                }
                val k = (j * gx + i) * 3
                out[k] = r * norm; out[k + 1] = g * norm; out[k + 2] = b * norm
            }
        }
    }
}
