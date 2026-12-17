package com.awegpt.touch

import java.io.File
import java.util.Random
import kotlin.math.*

/** Arnés JVM: simula una pantalla de piano roll y comprueba el Planner de Kotlin (mismo modelo que planner_sim.py). */
class SimScreen(val v: Viewport, val g: Int, val eta: Double, val etaV: Double, val kappa: Double,
                val sigma: Double, val rnd: Random) {
    val notes = HashMap<Pair<Int, Int>, Int>()
    private fun j() = rnd.nextGaussian() * sigma
    private fun tickAt(x: Float) = v.t0 + (x - v.left) / v.zx
    private fun pitchAt(y: Float) = (v.pTop + 0.5 - (y - v.top) / v.rowH).roundToInt()
    private fun hit(p: Int, t: Double): Pair<Int, Int>? =
        notes.entries.firstOrNull { (k, d) -> k.first == p && k.second <= t && t < k.second + d }?.key

    fun apply(c: Cmd) {
        when (c) {
            is Cmd.Tap -> {
                val p = pitchAt((c.y + j()).toFloat()); val s = floor(tickAt((c.x + j()).toFloat()) / g).toInt() * g
                notes.putIfAbsent(p to s, g)
            }
            is Cmd.Drag -> {
                val p = pitchAt((c.y0 + j()).toFloat()); val t = tickAt((c.x0 + j()).toFloat())
                val end = (tickAt((c.x1 + j()).toFloat()) / g).roundToInt() * g
                val h = hit(p, t)
                if (h != null) notes[h] = max(g, end - h.second)
                else { val s = floor(t / g).toInt() * g; notes.putIfAbsent(p to s, max(g, end - s)) }
            }
            is Cmd.Swipe -> {
                val dx = c.x1 - c.x0; val dy = c.y1 - c.y0
                if (abs(dx) >= abs(dy)) v.t0 -= dx * eta / v.zx else v.pTop += dy * etaV / v.rowH
                v.pTop = min(v.pTop, 128.0)
            }
            is Cmd.Pinch -> {
                val ratio = (c.s1 / c.s0).toDouble().pow(kappa)
                val zx = (v.zx * ratio).coerceIn(0.2, 16.0)
                val tc = tickAt(c.cx)
                v.t0 = tc - (c.cx - v.left) / zx; v.zx = zx
            }
            is Cmd.Wait -> {}
        }
    }
}

fun runCase(label: String, all: List<Note>, closedLoop: Boolean, real: Boolean, minCell: Float = 24f): Triple<Int, Int, Int> {
    var ok = 0; var n = 0; var extra = 0
    val chunkTicks = 8 * 384
    for ((_, chunk) in all.groupBy { it.startTick / chunkTicks }.toSortedMap()) {
        val g = inferGrid(chunk)
        val (q, _) = quantize(chunk, g)
        val expected = q.associate { (it.pitch to it.startTick) to it.durTicks }
        val start = { Viewport(180f, 120f, 2080f, 920f, 0.0, 84.0, 0.8, 40f) }
        val truth = start(); val belief = start()
        val rnd = Random(5)
        val scr = SimScreen(truth, g, if (real) 0.97 else 1.0, if (real) 0.96 else 1.0, if (real) 0.92 else 1.0,
            if (real) 2.0 else 0.0, rnd)
        val cfg = Cfg(minCellPx = minCell, hScrollY = 60f, vScrollX = 90f)
        for (step in Planner(belief, cfg).section(q, g)) {
            step.cmds.forEach { scr.apply(it) }
            if (step.viewChanged && closedLoop) {
                belief.t0 = truth.t0 + rnd.nextGaussian() * 0.5 / truth.zx
                belief.pTop = truth.pTop + rnd.nextGaussian() * 0.03
                belief.zx = truth.zx * (1 + rnd.nextGaussian() * 0.002)
            }
        }
        n += expected.size
        ok += expected.count { (k, d) -> scr.notes[k] == d }
        extra += scr.notes.keys.count { it !in expected }
    }
    println("  %-52s %6.2f%%  (%d/%d, extra %d)".format(label, 100.0 * ok / max(1, n), ok, n, extra))
    return Triple(ok, n, extra)
}

fun main(args: Array<String>) {
    for (path in args) {
        val res = MidiParser.parse(File(path).readBytes())
        println("\n${File(path).name}: ppq=${res.ppq} carriles=${res.tracks.size} tempos=${res.tempos.map { it.first to it.second.roundToInt() }}")
        for (t in res.tracks) {
            println(" carril '${t.name}' ch${t.channel + 1}: ${t.notes.size} notas")
            if (t.notes.size < 20 || t.channel == 9) continue           // batería va por Drum Sequencer
            runCase("ideal", t.notes, closedLoop = true, real = false)
            val a = runCase("real + lazo cerrado", t.notes, closedLoop = true, real = true)
            runCase("real + lazo abierto", t.notes, closedLoop = false, real = true)
            check(a.first == a.second && a.third == 0) { "lazo cerrado no es 100% en ${t.name}" }
        }
    }
    println("\nOK: el planificador Kotlin cumple en lazo cerrado")
}
