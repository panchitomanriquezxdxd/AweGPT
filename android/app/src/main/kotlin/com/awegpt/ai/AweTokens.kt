package com.awegpt.ai

import kotlin.math.round

/**
 * Port 1:1 de pc/awegpt_tokens.py (vocabulario del modelo) y de los presets de pc/awegpt_pc.py.
 * Si cambias algo allí (ROLES, DURS, offsets...) hay que cambiarlo aquí y reexportar el ONNX.
 */
object T {
    const val PPQ = 96
    const val BAR = PPQ * 4
    const val GRID = PPQ / 8                 // 12 ticks = 1/32
    const val POS_N = BAR / GRID             // 32
    const val NI = 7
    const val DRUMS = 0
    const val NREL = 128
    const val REL_OFF = 40
    const val NINT = 10
    const val NBPM = 14
    const val NVEL = 8
    const val SCOOP_MIN_DUR = 16 * GRID

    val DURS = intArrayOf(1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48)
    val ROLES = listOf("intro", "build", "main", "break", "climax", "outro", "other")
    val MOODS = listOf("epic", "pibby", "rock", "other")

    const val PAD = 0
    const val BOS = 1
    const val EOS = 2
    const val BAR_T = 3
    const val SEC0 = 4
    const val INT0 = SEC0 + 7
    const val KEY0 = INT0 + NINT
    const val BPM0 = KEY0 + 12
    const val MOOD0 = BPM0 + NBPM
    const val CHORD0 = MOOD0 + 4
    const val POS0 = CHORD0 + 24
    const val NOTE0 = POS0 + POS_N
    const val DV0 = NOTE0 + NI * NREL
    const val VOCAB = DV0 + 11 * NVEL        // 1091
    const val HEADER_LEN = 7

    fun isPos(t: Int) = t >= POS0 && t < POS0 + POS_N
    fun isNote(t: Int) = t >= NOTE0 && t < DV0
    fun isDv(t: Int) = t >= DV0

    fun roleOf(name: String): Int {
        val n = name.lowercase()
        for ((k, r) in listOf("intro" to "intro", "build" to "build", "break" to "break", "collapse" to "break",
                              "climax" to "climax", "finale" to "climax", "outro" to "outro")) {
            if (n.contains(k)) return ROLES.indexOf(r)
        }
        return ROLES.indexOf("main")
    }

    fun moodOf(name: String) = MOODS.indexOf(name).let { if (it >= 0) it else MOODS.indexOf("other") }

    fun bpmBucket(bpm: Int) = maxOf(0, minOf(NBPM - 1, (bpm - 60) / 12))

    fun tonicAbs(pc: Int) = 43 + Math.floorMod(pc - 43, 12)
    fun chordRef(keyPc: Int, off: Int) = tonicAbs(keyPc) + off

    fun header(role: Int, inten: Int, keyPc: Int, bpm: Int, mood: Int, chordOff: Int, major: Boolean) = intArrayOf(
        BAR_T, SEC0 + role, INT0 + maxOf(0, minOf(NINT - 1, inten)), KEY0 + keyPc % 12,
        BPM0 + bpmBucket(bpm), MOOD0 + mood, CHORD0 + chordOff % 12 + (if (major) 12 else 0),
    )

    /** (instrumento, pitch absoluto) de un token NOTE dado la raíz del acorde del compás. */
    fun decodeNote(tok: Int, ref: Int): Pair<Int, Int> {
        val i = tok - NOTE0
        val inst = i / NREL
        return inst to (i % NREL - REL_OFF + (if (inst == DRUMS) 0 else ref))
    }

    /** (duración en ticks, velocity) de un token DV. */
    fun decodeDv(tok: Int): Pair<Int, Int> {
        val i = tok - DV0
        return DURS[i / NVEL] * GRID to ((i % NVEL) * (128 / NVEL) + 128 / NVEL / 2)
    }

    class Ev(val inst: Int, val pos: Int, val pitch: Int, val dur: Int, val vel: Int)

    /** Tokens de eventos de UN compás -> notas. Ignora lo que no cumpla la gramática. */
    fun barEvents(tokens: List<Int>, ref: Int): List<Ev> {
        val out = ArrayList<Ev>()
        var pos = -1
        var pend = -1
        for (tk in tokens) {
            when {
                isPos(tk) -> { pos = tk - POS0; pend = -1 }
                isNote(tk) -> pend = tk
                isDv(tk) && pend >= 0 && pos >= 0 -> {
                    val (inst, pitch) = decodeNote(pend, ref)
                    val (dur, vel) = decodeDv(tk)
                    out += Ev(inst, pos, pitch, dur, vel)
                    pend = -1
                }
            }
        }
        return out
    }
}

/** Instrumentos en el orden de los tokens: (nombre, canal MIDI, programa GM). */
val INSTRUMENTS = listOf(
    Triple("Drums", 9, 0), Triple("Bass", 1, 34), Triple("Guitar", 2, 30), Triple("Strings", 3, 48),
    Triple("Piano", 4, 0), Triple("Vocal Opp", 5, 80), Triple("Vocal Ply", 6, 80),
)

class Sec(val name: String, val bars: Int, val bpm: Int, val key: Int, val prog: List<Pair<Int, Boolean>>, val inten: Double) {
    /** Raíz del acorde del compás [bar] (equivale a chord(sec, bar) de Python). */
    fun chordOff(bar: Int) = prog[bar % prog.size].first
    fun major(bar: Int) = prog[bar % prog.size].second
    fun intenBucket() = round(inten * (T.NINT - 1)).toInt()    // kotlin.math.round = mitad al par, igual que Python
}

object Presets {
    private val MINOR = listOf(0 to false, 8 to true, 3 to true, 10 to true)     // i - VI - III - VII
    private val DARK = listOf(0 to false, 1 to true, 8 to true, 7 to true)       // i - bII - VI - V
    private val ROCK = listOf(0 to false, 10 to true, 8 to true, 10 to true)     // i - VII - VI - VII

    val all: Map<String, List<Sec>> = linkedMapOf(
        "epic" to listOf(
            Sec("intro", 8, 78, 50, DARK, 0.15), Sec("build", 8, 110, 50, MINOR, 0.45),
            Sec("duelo", 16, 150, 50, MINOR, 0.75), Sec("break", 8, 90, 50, DARK, 0.25),
            Sec("climax", 16, 172, 52, MINOR, 1.00), Sec("outro", 4, 70, 52, DARK, 0.10),
        ),
        "pibby" to listOf(
            Sec("glitch-intro", 8, 70, 47, DARK, 0.20), Sec("corrupt-a", 12, 128, 47, DARK, 0.65),
            Sec("corrupt-b", 12, 144, 49, DARK, 0.85), Sec("collapse", 8, 84, 49, DARK, 0.30),
            Sec("finale", 16, 168, 52, MINOR, 1.00),
        ),
        "rock" to listOf(
            Sec("intro", 4, 120, 45, ROCK, 0.30), Sec("verse", 16, 140, 45, ROCK, 0.70),
            Sec("chorus", 16, 140, 45, MINOR, 0.90), Sec("verse2", 16, 140, 47, ROCK, 0.75),
            Sec("chorus2", 16, 152, 47, MINOR, 1.00),
        ),
    )
}
