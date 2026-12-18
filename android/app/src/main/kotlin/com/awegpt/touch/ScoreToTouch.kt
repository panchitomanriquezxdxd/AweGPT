package com.awegpt.touch

import kotlin.math.*

/**
 * Score-to-Touch Engine. Port 1:1 de pc/planner_sim.py (validado en simulación).
 *
 *   X(t) = left + (t - t0) * zx            Y(p) = top + (pTop - p + 1/2) * rowH
 *
 * El planificador es una SECUENCIA PEREZOSA de pasos. Tras cada paso con viewChanged=true el
 * ejecutor mide la vista real (Vision) y corrige [Viewport] ANTES de pedir el siguiente paso:
 * las coordenadas de las notas se calculan siempre con la vista ya re-sincronizada.
 */
class Viewport(
    var left: Float, var top: Float, var right: Float, var bottom: Float,
    var t0: Double,          // tick en el borde izquierdo de la rejilla
    var pTop: Double,        // coordenada de pitch en el borde superior (puede ser fraccionaria)
    var zx: Double,          // px por tick
    var rowH: Float          // px por semitono
) {
    val width get() = right - left
    val tv get() = width / zx                     // ticks visibles
    val rowsF get() = (bottom - top) / rowH       // filas visibles (fraccionario)
    fun x(t: Double): Float = (left + (t - t0) * zx).toFloat()
    fun y(p: Int): Float = (top + (pTop - p + 0.5) * rowH).toFloat()
    fun snapshot() = ViewState(t0, pTop, zx)
}

data class Cfg(
    val ppq: Int = 96,
    val minCellPx: Float = 24f,        // c_min: celda mínima de rejilla en px
    val margin: Double = 0.08,         // margen lateral (evita el auto-scroll del borde)
    val eta: Double = 1.0,             // eficiencia scroll horizontal (calibrada)
    val etaV: Double = 1.0,            // eficiencia scroll vertical
    val kappa: Double = 1.0,           // ganancia del pinch
    val dragPxPerMs: Float = 0.6f,
    val scrollPxPerMs: Float = 0.9f,
    val maxSwipeFrac: Float = 0.8f,
    val hScrollY: Float,               // y donde se arrastra para scroll horizontal (p. ej. la regla)
    val vScrollX: Float,               // x donde se arrastra para scroll vertical (p. ej. las teclas)
    val grabPx: Float = 6f,            // agarre del borde derecho dentro de la nota
    val tolHFrac: Double = 0.03,
    val tolRows: Double = 0.35,
    val tolZoom: Double = 0.03
)

private data class Work(val pitch: Int, val start: Int, val dur: Int, val extend: Boolean = false)

/** Mayor rejilla (ticks) que divide todos los inicios y duraciones. */
fun inferGrid(notes: List<Note>): Int {
    for (g in intArrayOf(48, 24, 12, 6)) if (notes.all { it.startTick % g == 0 && it.durTicks % g == 0 }) return g
    return 6
}

/** Cuantiza a la rejilla g y elimina solapes del mismo pitch. Devuelve (notas, nº modificadas). */
fun quantize(notes: List<Note>, g: Int): Pair<List<Note>, Int> {
    val out = ArrayList<Note>(notes.size)
    val lastEnd = HashMap<Int, Int>()
    var changed = 0
    for (n in notes.sortedWith(compareBy({ it.startTick }, { it.pitch }))) {
        var s = (n.startTick.toDouble() / g).roundToInt() * g
        val d = max(g, (n.durTicks.toDouble() / g).roundToInt() * g)
        if (s != n.startTick || d != n.durTicks) changed++
        s = max(s, lastEnd[n.pitch] ?: 0)
        out += n.copy(startTick = s, durTicks = d)
        lastEnd[n.pitch] = s + d
    }
    return out to changed
}

class Planner(private val vp: Viewport, private val c: Cfg) {

    // ───────── zoom: un pinch por paso (razón <= 2x), ancla el tick del centro ─────────
    private fun ensureZoom(target: Double): Sequence<Step> = sequence {
        for (iter in 0 until 6) {
            val rho = target / vp.zx
            if (abs(rho - 1) < c.tolZoom) return@sequence
            val n = max(1, ceil(abs(ln(rho)) / ln(2.0)).toInt())
            val per = rho.pow(1.0 / n)
            val zoomIn = per > 1
            var r = per.pow(1.0 / c.kappa)
            if (!zoomIn) r = 1 / r
            val d0 = 140f
            val cx = (vp.left + vp.right) / 2
            val cy = (vp.top + vp.bottom) / 2
            val s0 = if (zoomIn) d0 else d0 * r.toFloat()
            val s1 = if (zoomIn) d0 * r.toFloat() else d0
            repeat(n) {
                val before = vp.snapshot()
                val tc = vp.t0 + (cx - vp.left) / vp.zx
                vp.zx *= per
                vp.t0 = tc - (cx - vp.left) / vp.zx          // supuesto (lazo abierto)
                yield(Step(listOf(Cmd.Pinch(cx, cy, s0, s1)), true, before, expectZoom = per, anchorX = cx))
            }
        }
    }

    // ───────── scroll horizontal: dedo_dx = -dt * zx / eta ─────────
    private fun scrollH(targetT0: Double): Sequence<Step> = sequence {
        for (iter in 0 until 8) {
            val dt = targetT0 - vp.t0
            if (abs(dt) * vp.zx <= c.tolHFrac * vp.width) return@sequence
            val mx = (vp.width * c.maxSwipeFrac).toDouble()
            val dx = (-dt * vp.zx / c.eta).coerceIn(-mx, mx).toFloat()
            val mid = (vp.left + vp.right) / 2
            val cmd = Cmd.Swipe(mid - dx / 2, c.hScrollY, mid + dx / 2, c.hScrollY,
                max(250L, (abs(dx) / c.scrollPxPerMs).toLong()))
            val before = vp.snapshot()
            vp.t0 += -dx * c.eta / vp.zx
            yield(Step(listOf(cmd), true, before, expectDx = dx * c.eta))
        }
    }

    // ───────── scroll vertical: dedo_dy = +dp * rowH / eta ─────────
    private fun scrollV(target: Double): Sequence<Step> = sequence {
        for (iter in 0 until 8) {
            val d = target - vp.pTop
            if (abs(d) <= c.tolRows) return@sequence
            val mr = (vp.bottom - vp.top) * c.maxSwipeFrac / vp.rowH
            val dy = (d.coerceIn(-mr.toDouble(), mr.toDouble()) * vp.rowH / c.etaV).toFloat()
            val mid = (vp.top + vp.bottom) / 2
            val cmd = Cmd.Swipe(c.vScrollX, mid - dy / 2, c.vScrollX, mid + dy / 2,
                max(250L, (abs(dy) / c.scrollPxPerMs).toLong()))
            val before = vp.snapshot()
            vp.pTop += dy * c.etaV / vp.rowH
            yield(Step(listOf(cmd), true, before, expectDy = dy * c.etaV))
        }
    }

    // ───────── una nota ─────────
    private fun emit(w: Work, g: Int): Cmd {
        val cell = (g * vp.zx).toFloat()
        val y = vp.y(w.pitch)
        fun ms(px: Float) = (px / c.dragPxPerMs).toLong().coerceIn(120L, 2500L)
        if (w.extend) {
            val x0 = vp.x(w.start.toDouble()) - c.grabPx
            val x1 = vp.x((w.start + w.dur).toDouble())
            return Cmd.Drag(x0, y, x1, y, ms(abs(x1 - x0)))
        }
        if (w.dur <= g) return Cmd.Tap(vp.x(w.start.toDouble()) + cell / 2, y)
        val x0 = vp.x(w.start.toDouble()) + cell / 2
        val x1 = vp.x((w.start + w.dur).toDouble())
        return Cmd.Drag(x0, y, x1, y, ms(abs(x1 - x0)))
    }

    /** Sección completa con rejilla fija [g] (las notas ya cuantizadas con [quantize]). */
    fun section(notes: List<Note>, g: Int): Sequence<Step> = sequence {
        yieldAll(ensureZoom(c.minCellPx.toDouble() / g))
        val pending = ArrayDeque(
            notes.sortedWith(compareBy({ it.startTick }, { it.pitch })).map { Work(it.pitch, it.startTick, it.durTicks) }
        )
        var flip = false
        var guard = 0
        while (pending.isNotEmpty()) {
            if (++guard > 10_000) error("planificador sin progreso")
            yieldAll(scrollH(pending.first().start - c.margin * vp.tv))
            val pageEnd = vp.t0 + vp.tv * (1 - c.margin)

            // 1) notas de esta página; las que la cruzan se recortan y dejan una extensión
            val page = ArrayList<Work>()
            val carry = ArrayList<Work>()
            while (pending.isNotEmpty() && pending.first().start < pageEnd) {
                val w = pending.removeFirst()
                if (w.start + w.dur <= pageEnd) { page += w; continue }
                val clipped = floor((pageEnd - w.start) / g).toInt() * g
                if (clipped < g) { carry += w; continue }          // no cabe ni una celda: a la siguiente
                page += w.copy(dur = clipped)
                carry += Work(w.pitch, w.start + clipped, w.dur - clipped, true)
            }
            carry.sortedByDescending { it.start }.forEach { pending.addFirst(it) }

            // 2) bandas verticales (serpiente entre páginas)
            var rem: List<Work> = page
            var stall = 0
            while (rem.isNotEmpty()) {
                val hr = vp.rowsF.toDouble()
                var target = if (flip) rem.minOf { it.pitch } + hr - 2.5 else rem.maxOf { it.pitch } + 1.5
                target = target.coerceIn(hr - 1, 128.0)
                yieldAll(scrollV(target))
                val lo = ceil(vp.pTop - hr + 2).toInt()
                val hi = floor(vp.pTop - 1).toInt()
                val band = rem.filter { it.pitch in lo..hi }.sortedBy { it.start }
                if (band.isEmpty()) {
                    if (++stall > 3) error("banda vacía repetida: la vista no converge (¿calibración?)")
                    continue
                }
                val ids = java.util.Collections.newSetFromMap(java.util.IdentityHashMap<Work, Boolean>())
                band.forEach { ids += it }
                rem = rem.filter { it !in ids }
                // las coordenadas se calculan AQUÍ, con la vista ya re-sincronizada
                yield(Step(band.map { emit(it, g) }, false))
            }
            flip = !flip
        }
    }
}
