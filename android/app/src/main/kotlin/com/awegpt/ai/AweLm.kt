package com.awegpt.ai

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import org.json.JSONObject
import java.nio.LongBuffer
import java.util.Random
import kotlin.math.exp

/** Registro y pitches de batería vistos en el entrenamiento (awe_meta.json, lo escribe ml/export_onnx.py). */
class Meta(json: String) {
    val layers: Int; val heads: Int; val headDim: Int; val ctx: Int
    val ranges = HashMap<Int, IntArray>()
    val drumPitches: Set<Int>?

    init {
        val o = JSONObject(json)
        layers = o.getInt("layers"); heads = o.getInt("heads"); headDim = o.getInt("head_dim"); ctx = o.getInt("ctx")
        o.optJSONObject("ranges")?.let { r ->
            for (k in r.keys()) r.getJSONArray(k).let { ranges[k.toInt()] = intArrayOf(it.getInt(0), it.getInt(1)) }
        }
        drumPitches = o.optJSONArray("drum_pitches")?.let { a -> (0 until a.length()).map { a.getInt(it) }.toSet() }
    }
}

/** El modelo en el teléfono: dos grafos ONNX (prefill y paso con caché KV) + decodificación con restricciones. */
class AweLm(ctx: Context) : AutoCloseable {
    private val env = OrtEnvironment.getEnvironment()
    private val prefill: OrtSession
    private val step: OrtSession
    val meta: Meta

    init {
        fun asset(n: String) = ctx.assets.open(n).use { it.readBytes() }.also { Diag.log("asset $n: ${it.size} bytes") }
        meta = Meta(String(asset("awe_meta.json"), Charsets.UTF_8))
        // opciones conservadoras: sin optimizaciones agresivas (constant folding/fusiones) y pocos hilos
        fun opts() = OrtSession.SessionOptions().apply {
            setOptimizationLevel(OrtSession.SessionOptions.OptLevel.NO_OPT)
            setIntraOpNumThreads(2)
            setInterOpNumThreads(1)
        }
        Diag.log("creando sesión ONNX (prefill)")
        prefill = env.createSession(asset("awe_prefill.onnx"), opts())
        Diag.log("sesión prefill creada")
        Diag.log("creando sesión ONNX (step)")
        step = env.createSession(asset("awe_step.onnx"), opts())
        Diag.log("modelo cargado")
    }

    override fun close() { prefill.close(); step.close() }

    /** Resultado de una pasada: logits copiados (4 KB) y la caché KV se queda DENTRO de ONNX Runtime
     *  (se reutiliza como entrada del paso siguiente sin pasar por la memoria de Java). */
    private class Out(val res: OrtSession.Result, val logits: FloatArray, val present: OnnxTensor, val len: Int) {
        fun close() = res.close()
    }

    private fun readOut(res: OrtSession.Result, len: Int): Out {
        val lg = (res[0] as OnnxTensor).floatBuffer
        val logits = FloatArray(lg.remaining()).also { lg.get(it) }
        return Out(res, logits, res[1] as OnnxTensor, len)
    }

    private fun runPrefill(ids: IntArray): Out {
        val t = OnnxTensor.createTensor(env, LongBuffer.wrap(LongArray(ids.size) { ids[it].toLong() }), longArrayOf(1, ids.size.toLong()))
        return t.use { readOut(prefill.run(mapOf("ids" to it)), ids.size) }
    }

    private fun runStep(id: Int, prev: Out): Out {
        val ids = OnnxTensor.createTensor(env, LongBuffer.wrap(longArrayOf(id.toLong())), longArrayOf(1, 1))
        return ids.use { readOut(step.run(mapOf("ids" to it, "past" to prev.present)), prev.len + 1) }
    }

    // ───────── restricciones (port de awegpt_lm.note_mask) ─────────
    private val minor = setOf(0, 2, 3, 5, 7, 8, 10)
    private val chromatic = setOf(5, 6)                 // Vocal Opp / Vocal Ply

    private fun noteMask(ref: Int, keyPc: Int, major: Boolean, strict: Boolean): BooleanArray {
        val chordPcs = (if (major) listOf(0, 4, 7) else listOf(0, 3, 7)).map { (ref + it) % 12 }.toSet()
        val scale = minor.map { (keyPc + it) % 12 }.toSet()
        val m = BooleanArray(T.VOCAB)
        for (inst in 0 until T.NI) {
            val r = meta.ranges[inst] ?: intArrayOf(0, 127)
            for (rel in 0 until T.NREL) {
                val pitch = rel - T.REL_OFF + (if (inst == T.DRUMS) 0 else ref)
                if (pitch !in 0..127) continue
                val ok = if (inst == T.DRUMS) {
                    meta.drumPitches == null || pitch in meta.drumPitches
                } else {
                    pitch >= r[0] && pitch <= r[1] &&
                        (!strict || inst in chromatic || pitch % 12 in chordPcs || pitch % 12 in scale)
                }
                if (ok) m[T.NOTE0 + inst * T.NREL + rel] = true
            }
        }
        return m
    }

    private fun sample(logits: FloatArray, allowed: BooleanArray, temperature: Float, topK: Int, rng: Random): Int {
        var best = -1
        var count = 0
        for (i in allowed.indices) if (allowed[i]) { count++; if (best < 0 || logits[i] > logits[best]) best = i }
        if (best < 0) return -1
        if (temperature <= 1e-6f) return best
        var thr = Float.NEGATIVE_INFINITY
        if (topK in 1 until count) {
            val vals = ArrayList<Float>(count)
            for (i in allowed.indices) if (allowed[i]) vals += logits[i]
            vals.sortDescending()
            thr = vals[topK - 1]
        }
        val w = DoubleArray(allowed.size)
        var sum = 0.0
        for (i in allowed.indices) if (allowed[i] && logits[i] >= thr) {
            w[i] = exp(((logits[i] - logits[best]) / temperature).toDouble()); sum += w[i]
        }
        var x = rng.nextDouble() * sum
        for (i in w.indices) { if (w[i] > 0.0) { x -= w[i]; if (x <= 0.0) return i } }
        return best
    }

    /** Un compás: prefill de (ventana + cabecera) y decodificación incremental con la gramática de eventos. */
    private fun generateBar(window: IntArray, hdr: IntArray, ref: Int, keyPc: Int, major: Boolean,
                            rng: Random, temperature: Float, topK: Int, strict: Boolean): List<Int> {
        val notesOk = noteMask(ref, keyPc, major, strict)
        var cur = runPrefill(window + hdr)
        Diag.log("prefill ok (${window.size + hdr.size} tokens)")
        val out = ArrayList<Int>()
        var curPos = -1
        var lastNote = -1
        var state = 0                                        // 0 inicio · 1 tras POS · 2 tras NOTE · 3 tras DV
        val allowed = BooleanArray(T.VOCAB)
        try {
        repeat(420) {
            java.util.Arrays.fill(allowed, false)
            when (state) {
                0 -> { for (p in T.POS0 until T.POS0 + T.POS_N) allowed[p] = true; allowed[T.BAR_T] = true }
                1 -> System.arraycopy(notesOk, 0, allowed, 0, T.VOCAB)
                2 -> for (d in T.DV0 until T.VOCAB) allowed[d] = true
                else -> {
                    allowed[T.BAR_T] = true
                    for (n in T.NOTE0 + lastNote + 1 until T.DV0) if (notesOk[n]) allowed[n] = true
                    for (p in T.POS0 + curPos + 1 until T.POS0 + T.POS_N) allowed[p] = true
                }
            }
            val tk = sample(cur.logits, allowed, temperature, topK, rng)
            if (tk < 0 || tk == T.BAR_T) return out
            out += tk
            when {
                T.isPos(tk) -> { curPos = tk - T.POS0; lastNote = -1; state = 1 }
                T.isNote(tk) -> { lastNote = tk - T.NOTE0; state = 2 }
                else -> state = 3
            }
            if (window.size + hdr.size + out.size >= meta.ctx - 1) return out
            val next = runStep(tk, cur)
            cur.close()
            cur = next
        }
        } finally {
            cur.close()
        }
        return out
    }

    /** Compone la canción compás a compás (port de awegpt_lm.compose). */
    fun compose(sections: List<Sec>, mood: String, seed: Long, temperature: Float = 0.9f, topK: Int = 40,
                strict: Boolean = true, progress: (Int, Int) -> Unit = { _, _ -> }): Song {
        val rng = Random(seed)
        val budget = meta.ctx - 440
        val done = ArrayList<IntArray>()
        val bars = ArrayList<Triple<Int, Int, List<T.Ev>>>()
        val tempos = ArrayList<Pair<Int, Int>>()
        val total = sections.sumOf { it.bars }
        var t0 = 0
        for (sec in sections) {
            tempos += t0 to sec.bpm
            val keyPc = sec.key % 12
            for (b in 0 until sec.bars) {
                val off = sec.chordOff(b) % 12
                val major = sec.major(b)
                val ref = T.chordRef(keyPc, off)
                val hdr = T.header(T.roleOf(sec.name), sec.intenBucket(), keyPc, sec.bpm, T.moodOf(mood), off, major)
                var used = 0
                var nUsed = 0
                for (i in done.indices.reversed()) {
                    if (used + done[i].size > budget) break
                    used += done[i].size; nUsed++
                }
                val win = ArrayList<Int>()
                if (nUsed == done.size) win += T.BOS
                for (i in done.size - nUsed until done.size) done[i].forEach { win += it }
                val ev = generateBar(win.toIntArray(), hdr, ref, keyPc, major, rng, temperature, topK, strict)
                done += hdr + ev.toIntArray()
                bars += Triple(done.size - 1, ref, T.barEvents(ev, ref))
                Diag.log("compás ${done.size}/$total (${ev.size} tokens)")
                progress(done.size, total)
            }
            t0 += sec.bars * T.BAR
        }
        return Song.fromBars(bars, tempos, t0)
    }
}
