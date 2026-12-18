package com.awegpt.touch

/** Lector mínimo de Standard MIDI File (formatos 0/1). Reescala los ticks a [targetPpq]. */
object MidiParser {

    data class Track(val name: String, val channel: Int, val notes: List<Note>)
    data class Result(val ppq: Int, val tracks: List<Track>, val tempos: List<Pair<Int, Double>>)

    private class Rd(val b: ByteArray, var p: Int = 0) {
        fun u8() = b[p++].toInt() and 0xFF
        fun u16() = (u8() shl 8) or u8()
        fun u32() = (u8() shl 24) or (u8() shl 16) or (u8() shl 8) or u8()
        fun str(n: Int): String { val s = String(b, p, n, Charsets.ISO_8859_1); p += n; return s }
        fun vlq(): Int {
            var v = 0
            while (true) {
                val c = u8()
                v = (v shl 7) or (c and 0x7F)
                if (c and 0x80 == 0) return v
            }
        }
    }

    fun parse(bytes: ByteArray, targetPpq: Int = 96): Result {
        val r = Rd(bytes)
        require(r.str(4) == "MThd") { "No es un archivo MIDI" }
        r.u32()
        r.u16()                                   // formato (0/1/2): se tratan igual
        val ntrks = r.u16()
        val div = r.u16()
        require(div and 0x8000 == 0) { "Temporización SMPTE no soportada" }
        val scale = targetPpq.toDouble() / div

        val tracks = ArrayList<Track>()
        val tempos = ArrayList<Pair<Int, Double>>()

        for (ti in 0 until ntrks) {
            if (r.p + 8 > bytes.size) break
            val id = r.str(4)
            val len = r.u32()
            if (id != "MTrk") { r.p += len; continue }
            val end = r.p + len
            var tick = 0L
            var status = 0
            var name = ""
            // ch*128+pitch -> cola FIFO de [inicio, velocity]. Antes era un solo valor por clave: si llegaba un
            // note_on del mismo pitch con el anterior aún abierto, el primero se perdía y el segundo quedaba cortado.
            val open = HashMap<Int, ArrayDeque<LongArray>>()
            val byCh = HashMap<Int, MutableList<Note>>()
            fun close(key: Int, at: Long) {
                val st = open[key]?.removeFirstOrNull() ?: return
                val s0 = (st[0] * scale).toInt()
                val e0 = (at * scale).toInt()
                byCh.getOrPut(key / 128) { ArrayList() } += Note(key % 128, s0, maxOf(1, e0 - s0), st[1].toInt(), key / 128)
            }

            while (r.p < end) {
                tick += r.vlq()
                var s = r.u8()
                if (s < 0x80) { r.p--; s = status } else if (s < 0xF0) status = s
                when {
                    s == 0xFF -> {
                        val type = r.u8()
                        val l = r.vlq()
                        when (type) {
                            0x03 -> name = String(bytes, r.p, l, Charsets.ISO_8859_1)
                            0x51 -> if (l == 3) {
                                val us = ((bytes[r.p].toInt() and 0xFF) shl 16) or
                                        ((bytes[r.p + 1].toInt() and 0xFF) shl 8) or
                                        (bytes[r.p + 2].toInt() and 0xFF)
                                if (us > 0) tempos += ((tick * scale).toInt() to 60_000_000.0 / us)
                            }
                        }
                        r.p += l
                        if (type == 0x2F) break
                    }
                    s == 0xF0 || s == 0xF7 -> { val l = r.vlq(); r.p += l }
                    else -> {
                        val hi = s and 0xF0
                        val ch = s and 0x0F
                        if (hi == 0xC0 || hi == 0xD0) { r.p += 1 }
                        else {
                            val d1 = r.u8()
                            val d2 = r.u8()
                            if (hi == 0x90 && d2 > 0) {
                                open.getOrPut(ch * 128 + d1) { ArrayDeque() }.addLast(longArrayOf(tick, d2.toLong()))
                            } else if (hi == 0x80 || (hi == 0x90 && d2 == 0)) {
                                close(ch * 128 + d1, tick)
                            }
                        }
                    }
                }
            }
            r.p = end
            // notas sin note_off al final de la pista: se cierran en el último tick en vez de perderse
            for (key in open.keys.toList()) while (open[key]?.isNotEmpty() == true) close(key, tick)

            for ((ch, list) in byCh.toSortedMap()) {
                val label = when {
                    name.isNotBlank() && byCh.size == 1 -> name
                    name.isNotBlank() -> "$name ch${ch + 1}"
                    else -> "Pista ${ti} ch${ch + 1}"
                }
                tracks += Track(label, ch, list.sortedWith(compareBy({ it.startTick }, { it.pitch })))
            }
        }
        return Result(targetPpq, tracks, tempos.sortedBy { it.first })
    }
}
