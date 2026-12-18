package com.awegpt.ai

import java.io.ByteArrayOutputStream

/** Un instrumento = un canal MIDI. Port de la clase Lane de pc/awegpt_pc.py (normalize, scoop, eventos). */
class Lane(val name: String, val ch: Int, val program: Int) {
    var notes: MutableList<IntArray> = ArrayList()      // [tick, dur, pitch, vel]
    val bends = ArrayList<IntArray>()                   // [tick, valor]

    fun note(t: Int, d: Int, p: Int, v: Int) {
        notes += intArrayOf(maxOf(0, t), maxOf(1, d), p.coerceIn(0, 127), v.coerceIn(1, 127))
    }

    fun bend(t: Int, v: Int) { bends += intArrayOf(maxOf(0, t), v.coerceIn(-8192, 8191)) }

    /** Recorta solapes del mismo pitch (el note_off de la 1ª cortaría la 2ª) y descarta duplicados de inicio. */
    fun normalize() {
        val byPitch = HashMap<Int, ArrayList<IntArray>>()
        for (n in notes.sortedWith(compareBy<IntArray>({ it[2] }, { it[0] }, { -it[1] }))) {
            val lst = byPitch.getOrPut(n[2]) { ArrayList() }
            if (lst.isNotEmpty() && lst.last()[0] == n[0]) continue
            if (lst.isNotEmpty() && lst.last()[0] + lst.last()[1] > n[0]) lst.last()[1] = n[0] - lst.last()[0]
            lst += n
        }
        notes = byPitch.values.flatten().sortedWith(compareBy<IntArray>({ it[0] }, { it[2] })).toMutableList()
    }

    /** Nota con scoop; el pitch-bend es por canal, así que la armonía comparte la misma curva. */
    fun scoop(t: Int, dur: Int, p: Int, vel: Int, harmony: List<IntArray>, depth: Int = -4096) {
        bend(t, depth)
        note(t, dur, p, vel)
        for (h in harmony) note(t, dur, h[2], h[3])
        for (i in 1..6) bend(t + (dur * .35 * i / 6).toInt(), (depth * (1.0 - i / 6.0)).toInt())
        bend(t + dur, 0)
    }
}

class Song(val lanes: List<Lane>, val tempos: List<Pair<Int, Int>>, val totalTicks: Int) {

    val noteCount get() = lanes.sumOf { it.notes.size }

    companion object {
        fun fromBars(bars: List<Triple<Int, Int, List<T.Ev>>>, tempos: List<Pair<Int, Int>>, total: Int): Song {
            val lanes = INSTRUMENTS.map { Lane(it.first, it.second, it.third) }
            for ((barIdx, _, events) in bars) for (e in events) {
                lanes[e.inst].note(barIdx * T.BAR + e.pos * T.GRID, e.dur, e.pitch, e.vel)
            }
            for (idx in intArrayOf(5, 6)) {                                  // Vocal Opp / Vocal Ply
                val lane = lanes[idx]
                lane.normalize()
                val long = lane.notes.filter { it[1] >= T.SCOOP_MIN_DUR }.groupBy { it[0] }
                for ((t, group) in long) {
                    val g = group.sortedByDescending { it[2] }
                    lane.notes.removeAll(g.toSet())
                    lane.scoop(t, g[0][1], g[0][2], g[0][3], g.drop(1))
                }
            }
            lanes.forEach { it.normalize() }
            return Song(lanes, tempos, total)
        }
    }

    // ───────── escritor SMF tipo 1 (PPQ 96), mismo orden de eventos que mido en el PC ─────────
    private class Ev(val tick: Int, val order: Int, val bytes: ByteArray)

    private fun vlq(out: ByteArrayOutputStream, v: Int) {
        var x = v
        val b = ArrayList<Int>()
        b += x and 0x7F
        while (true) { x = x shr 7; if (x == 0) break; b += (x and 0x7F) or 0x80 }
        for (i in b.indices.reversed()) out.write(b[i])
    }

    private fun meta(type: Int, data: ByteArray) = byteArrayOf(0xFF.toByte(), type.toByte(), data.size.toByte()) + data

    private fun track(evs: List<Ev>, head: List<ByteArray>): ByteArray {
        val body = ByteArrayOutputStream()
        for (h in head) { body.write(0); body.write(h) }
        var last = 0
        for (e in evs.sortedWith(compareBy<Ev>({ it.tick }, { it.order }))) {
            vlq(body, e.tick - last); last = e.tick
            body.write(e.bytes)
        }
        body.write(0); body.write(byteArrayOf(0xFF.toByte(), 0x2F, 0))
        val out = ByteArrayOutputStream()
        out.write("MTrk".toByteArray(Charsets.US_ASCII))
        val n = body.size()
        out.write(byteArrayOf((n ushr 24).toByte(), (n ushr 16).toByte(), (n ushr 8).toByte(), n.toByte()))
        out.write(body.toByteArray())
        return out.toByteArray()
    }

    fun toMidi(): ByteArray {
        val tracks = ArrayList<ByteArray>()
        val tempoEv = tempos.map { (tk, bpm) ->
            val us = (60_000_000.0 / bpm).toInt()
            Ev(tk, 0, meta(0x51, byteArrayOf((us ushr 16).toByte(), (us ushr 8).toByte(), us.toByte())))
        }
        tracks += track(tempoEv, listOf(meta(0x03, "Tempo".toByteArray()), meta(0x58, byteArrayOf(4, 2, 24, 8))))
        for (lane in lanes) {
            lane.normalize()
            if (lane.notes.isEmpty()) continue
            val evs = ArrayList<Ev>()
            for (n in lane.notes) {
                evs += Ev(n[0], 2, byteArrayOf((0x90 or lane.ch).toByte(), n[2].toByte(), n[3].toByte()))
                evs += Ev(n[0] + n[1], 0, byteArrayOf((0x80 or lane.ch).toByte(), n[2].toByte(), 0))
            }
            for (b in lane.bends) {
                val v = b[1] + 8192
                evs += Ev(b[0], 1, byteArrayOf((0xE0 or lane.ch).toByte(), (v and 0x7F).toByte(), ((v shr 7) and 0x7F).toByte()))
            }
            val head = ArrayList<ByteArray>()
            head += meta(0x03, lane.name.toByteArray())
            if (lane.ch != 9) head += byteArrayOf((0xC0 or lane.ch).toByte(), lane.program.toByte())
            tracks += track(evs, head)
        }
        val out = ByteArrayOutputStream()
        out.write("MThd".toByteArray(Charsets.US_ASCII))
        out.write(byteArrayOf(0, 0, 0, 6, 0, 1, (tracks.size shr 8).toByte(), tracks.size.toByte(),
            (T.PPQ shr 8).toByte(), T.PPQ.toByte()))
        tracks.forEach { out.write(it) }
        return out.toByteArray()
    }
}
