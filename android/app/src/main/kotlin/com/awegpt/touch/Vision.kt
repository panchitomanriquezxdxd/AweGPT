package com.awegpt.touch

import android.graphics.Bitmap
import android.graphics.PointF
import kotlin.math.*

/**
 * Visión por perfiles 1-D (sin OpenCV): la rejilla del piano roll se reduce a un perfil de
 * luminancia por columnas y otro por filas; el desplazamiento y el zoom reales se estiman por
 * correlación cruzada normalizada entre la captura de ANTES y la de DESPUÉS de un gesto.
 * Se busca cerca del valor esperado, así que la periodicidad de la rejilla no genera ambigüedad.
 */
class Profiles(val col: FloatArray, val row: FloatArray)
class Match(val value: Double, val score: Double)

object Vision {

    fun profiles(bmp: Bitmap, l: Int, t: Int, r: Int, b: Int): Profiles {
        val L = l.coerceIn(0, bmp.width - 2); val R = r.coerceIn(L + 1, bmp.width)
        val T = t.coerceIn(0, bmp.height - 2); val B = b.coerceIn(T + 1, bmp.height)
        val w = R - L; val h = B - T
        val px = IntArray(w * h)
        bmp.getPixels(px, 0, w, L, T, w, h)
        val col = FloatArray(w); val row = FloatArray(h)
        for (y in 0 until h) {
            var rs = 0f
            val o = y * w
            for (x in 0 until w) {
                val c = px[o + x]
                val lum = (((c shr 16) and 255) * 299 + ((c shr 8) and 255) * 587 + (c and 255) * 114) / 1000f
                col[x] += lum; rs += lum
            }
            row[y] = rs / w
        }
        for (x in 0 until w) col[x] /= h
        return Profiles(highPass(col), highPass(row))
    }

    /** Resta la media móvil: deja solo las líneas de rejilla/bordes de nota. */
    private fun highPass(a: FloatArray, rad: Int = 32): FloatArray {
        val n = a.size
        val ps = DoubleArray(n + 1)
        for (i in 0 until n) ps[i + 1] = ps[i] + a[i]
        return FloatArray(n) { i ->
            val lo = max(0, i - rad); val hi = min(n, i + rad + 1)
            (a[i] - (ps[hi] - ps[lo]) / (hi - lo)).toFloat()
        }
    }

    /** s (px) tal que cur[i+s] ≈ prev[i]  (contenido movido +s). Busca en expected ± search. */
    fun shift(prev: FloatArray, cur: FloatArray, expected: Int, search: Int): Match {
        val scores = DoubleArray(2 * search + 1) { -2.0 }
        var best = -2.0; var bestS = expected
        for (k in -search..search) {
            val s = expected + k
            val i0 = max(0, -s); val i1 = min(prev.size, cur.size - s)
            if (i1 - i0 < prev.size / 4) continue
            var ab = 0.0; var aa = 0.0; var bb = 0.0
            for (i in i0 until i1) {
                val a = prev[i].toDouble(); val c = cur[i + s].toDouble()
                ab += a * c; aa += a * a; bb += c * c
            }
            val ncc = if (aa > 1e-6 && bb > 1e-6) ab / sqrt(aa * bb) else 0.0
            scores[k + search] = ncc
            if (ncc > best) { best = ncc; bestS = s }
        }
        val k = bestS - expected + search
        if (k in 1 until scores.size - 1) {                      // refinamiento parabólico sub-píxel
            val y0 = scores[k - 1]; val y1 = scores[k]; val y2 = scores[k + 1]
            val d = y0 - 2 * y1 + y2
            if (abs(d) > 1e-9) return Match(bestS + 0.5 * (y0 - y2) / d, best)
        }
        return Match(bestS.toDouble(), best)
    }

    /** Razón de zoom r tal que cur[x] ≈ prev[cx + (x-cx)/r], buscada en expected·(1±rel). */
    fun scale(prev: FloatArray, cur: FloatArray, cx: Float, expected: Double, rel: Double = 0.12): Match {
        var best = -2.0; var bestR = expected
        val steps = 60
        for (k in 0..steps) {
            val r = expected * (1 - rel + 2 * rel * k / steps)
            var ab = 0.0; var aa = 0.0; var bb = 0.0; var cnt = 0
            for (x in cur.indices) {
                val u = cx + (x - cx) / r
                if (u < 0 || u > prev.size - 1) continue
                val i = u.toInt(); val f = u - i
                val a = if (i + 1 < prev.size) prev[i] * (1 - f) + prev[i + 1] * f else prev[i].toDouble()
                val c = cur[x].toDouble()
                ab += a * c; aa += a * a; bb += c * c; cnt++
            }
            if (cnt < cur.size / 4) continue
            val ncc = ab / sqrt(aa * bb + 1e-9)
            if (ncc > best) { best = ncc; bestR = r }
        }
        return Match(bestR, best)
    }
}

/**
 * Calibración inicial con 8 toques sobre una captura congelada (ver Overlay.capturePoints):
 *  0 esquina sup-izq de la rejilla      1 esquina inf-der de la rejilla
 *  2 centro de una tecla DO (inferior)  3 centro del DO siguiente (12 semitonos arriba)
 *  4 una línea de compás                5 la línea de compás siguiente (4/4)
 *  6 punto de la REGLA (scroll horizontal)   7 punto de las TECLAS (scroll vertical)
 */
object Calibration {
    val PROMPTS = listOf(
        "1/8  Toca la esquina SUPERIOR-IZQUIERDA de la rejilla de notas",
        "2/8  Toca la esquina INFERIOR-DERECHA de la rejilla",
        "3/8  Toca el CENTRO de una tecla DO (la más baja visible)",
        "4/8  Toca el CENTRO del DO siguiente (una octava arriba)",
        "5/8  Toca una LÍNEA DE COMPÁS (vista scrolleada al inicio: compás 1)",
        "6/8  Toca la línea de compás SIGUIENTE",
        "7/8  Toca un punto de la REGLA (donde arrastras para mover el tiempo)",
        "8/8  Toca un punto de las TECLAS (donde arrastras para mover el teclado)"
    )

    class Result(val vp: Viewport, val cfg: Cfg)

    fun build(p: List<PointF>, cPitch: Int, barIndex: Int, ppq: Int = 96): Result {
        require(p.size >= 8) { "Faltan puntos de calibración" }
        val left = min(p[0].x, p[1].x); val right = max(p[0].x, p[1].x)
        val top = min(p[0].y, p[1].y); val bottom = max(p[0].y, p[1].y)
        val rowH = abs(p[2].y - p[3].y) / 12f
        val pTop = cPitch - 0.5 + (p[2].y - top) / rowH
        val barTicks = 4.0 * ppq
        val zx = abs(p[5].x - p[4].x) / barTicks
        val t0 = (barIndex - 1) * barTicks - (p[4].x - left) / zx
        val vp = Viewport(left, top, right, bottom, t0, pTop, zx, rowH)
        val cfg = Cfg(ppq = ppq, hScrollY = p[6].y, vScrollX = p[7].x)
        return Result(vp, cfg)
    }
}
