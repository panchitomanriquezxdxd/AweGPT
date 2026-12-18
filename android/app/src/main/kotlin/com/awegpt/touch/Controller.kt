package com.awegpt.touch

import android.content.Context
import android.graphics.PointF
import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.roundToInt

/** Estado compartido entre la actividad y el servicio. */
object Session {
    @Volatile var parsed: MidiParser.Result? = null
    @Volatile var midiBytes: ByteArray? = null
    @Volatile var midiName: String = "awegpt.mid"
    @Volatile var cPitch: Int = 60            // pitch MIDI de la tecla DO marcada (en FL: C5 = 60)
    @Volatile var barIndex: Int = 1           // nº del compás de la 1ª línea marcada
    @Volatile var calib: Calibration.Result? = null
    @Volatile var busy: Boolean = false
}

/** Persistencia mínima (SharedPreferences + JSON). */
object Store {
    private fun prefs(c: Context) = c.getSharedPreferences("awegpt", Context.MODE_PRIVATE)

    fun saveCalib(c: Context, pts: List<PointF>, cPitch: Int, barIndex: Int) {
        val a = JSONArray(); pts.forEach { a.put(JSONArray().put(it.x.toDouble()).put(it.y.toDouble())) }
        prefs(c).edit().putString("calib", JSONObject().put("pts", a).put("c", cPitch).put("bar", barIndex).toString()).apply()
    }

    fun loadCalib(c: Context): Calibration.Result? = runCatching {
        val o = JSONObject(prefs(c).getString("calib", null) ?: return null)
        val a = o.getJSONArray("pts")
        val pts = (0 until a.length()).map { PointF(a.getJSONArray(it).getDouble(0).toFloat(), a.getJSONArray(it).getDouble(1).toFloat()) }
        Session.cPitch = o.getInt("c"); Session.barIndex = o.getInt("bar")
        Calibration.build(pts, o.getInt("c"), o.getInt("bar"))
    }.getOrNull()

    class MacroStep(val x: Float, val y: Float, val waitMs: Long)

    fun saveMacro(c: Context, name: String, steps: List<MacroStep>) {
        val a = JSONArray()
        steps.forEach { a.put(JSONObject().put("x", it.x.toDouble()).put("y", it.y.toDouble()).put("w", it.waitMs)) }
        prefs(c).edit().putString("macro_$name", a.toString()).apply()
    }

    /** Coordenadas guardadas NORMALIZADAS (0..1) para sobrevivir a rotaciones. */
    fun loadMacro(c: Context, name: String): List<MacroStep>? = runCatching {
        val a = JSONArray(prefs(c).getString("macro_$name", null) ?: return null)
        (0 until a.length()).map { val o = a.getJSONObject(it); MacroStep(o.getDouble("x").toFloat(), o.getDouble("y").toFloat(), o.getLong("w")) }
    }.getOrNull()
}

/** Orquesta calibración, grabación/reproducción de macros y el dibujado de notas con lazo cerrado. */
object Controller {

    // ───────── calibración ─────────
    fun calibrate(svc: AweTouchService) = svc.appScope.launch {
        svc.overlay.setStatus("calibrando…")
        val pts = svc.overlay.capturePoints(Calibration.PROMPTS)
        if (pts == null) { svc.overlay.setStatus(ScreenCapture.missingHint() ?: "calibración cancelada"); return@launch }
        Store.saveCalib(svc, pts, Session.cPitch, Session.barIndex)
        Session.calib = Calibration.build(pts, Session.cPitch, Session.barIndex)
        svc.overlay.setStatus("calibrado ✓")
    }

    // ───────── macros (p. ej. "import", "snap24", "snap12") ─────────
    fun recordMacro(svc: AweTouchService, name: String) {
        val steps = ArrayList<Store.MacroStep>()
        val ov = svc.overlay
        ov.setRecording(true); ov.setStatus("macro '$name': 📍 y toca el botón; luego púlsalo tú")
        ov.onMark = {
            svc.appScope.launch {
                val p = ov.capturePoints(listOf("Toca el botón que la macro debe pulsar"))?.firstOrNull() ?: return@launch
                steps += Store.MacroStep(p.x / svc.screenW, p.y / svc.screenH, 1200)
                ov.setStatus("${steps.size} pasos")
            }
        }
        ov.onDone = {
            Store.saveMacro(svc, name, steps)
            ov.setRecording(false); ov.onMark = null; ov.onDone = null
            ov.setStatus("macro '$name' guardada (${steps.size})")
        }
    }

    suspend fun playMacro(svc: AweTouchService, name: String): Boolean {
        val steps = Store.loadMacro(svc, name) ?: return false
        for (s in steps) {
            if (!svc.tap(s.x * svc.screenW, s.y * svc.screenH)) return false
            delay(s.waitMs)
        }
        return true
    }

    // ───────── dibujado con lazo cerrado ─────────
    fun draw(svc: AweTouchService, notes: List<Note>, startDelayMs: Long = 5000) = svc.appScope.launch {
        val cal = Session.calib ?: Store.loadCalib(svc)?.also { Session.calib = it }
        if (cal == null) { svc.overlay.setStatus("falta calibrar"); return@launch }
        if (Session.busy) return@launch
        Session.busy = true
        try {
            svc.overlay.setStatus("cambia a FL… ${startDelayMs / 1000}s")
            delay(startDelayMs)
            val ok = DrawRunner(svc, cal.vp, cal.cfg).draw(notes) { svc.overlay.setStatus(it) }
            svc.overlay.setStatus(if (ok) "listo ✓" else "detenido")
        } finally { Session.busy = false }
    }
}

class DrawRunner(private val svc: AweTouchService, private val vp: Viewport, private val cfg: Cfg) {

    private var closedLoop = true

    private suspend fun capture(): Profiles? {
        val bmp = svc.screenshot() ?: return null
        return Vision.profiles(bmp, vp.left.toInt(), vp.top.toInt(), vp.right.toInt(), vp.bottom.toInt())
    }

    /** Corrige el viewport con lo medido; si la correlación es débil, se queda con el supuesto. */
    private fun resync(step: Step, before: Profiles?, after: Profiles?) {
        val b = step.before ?: return
        if (before == null || after == null) return
        when {
            step.expectZoom != 1.0 -> {
                val cx = (step.anchorX - vp.left)
                val m = Vision.scale(before.col, after.col, cx, step.expectZoom)
                if (m.score > 0.3) {
                    val tc = b.t0 + cx / b.zx
                    vp.zx = b.zx * m.value
                    vp.t0 = tc - cx / vp.zx
                }
            }
            step.expectDx != 0.0 -> {
                val m = Vision.shift(before.col, after.col, step.expectDx.roundToInt(), (abs(step.expectDx) * 0.35 + 40).toInt())
                if (m.score > 0.3) vp.t0 = b.t0 - m.value / b.zx
            }
            step.expectDy != 0.0 -> {
                val m = Vision.shift(before.row, after.row, step.expectDy.roundToInt(), (abs(step.expectDy) * 0.35 + 40).toInt())
                if (m.score > 0.3) vp.pTop = b.pTop + m.value / vp.rowH
            }
        }
    }

    suspend fun draw(notes: List<Note>, barsPerChunk: Int = 8, status: (String) -> Unit): Boolean {
        val chunkTicks = barsPerChunk * 4 * cfg.ppq
        val chunks = notes.groupBy { it.startTick / chunkTicks }.toSortedMap()
        val planner = Planner(vp, cfg)
        var done = 0
        for ((idx, chunk) in chunks) {
            val g = inferGrid(chunk)
            val (q, _) = quantize(chunk, g)
            if (!Controller.playMacro(svc, "snap$g"))
                status("ajusta el snap de FL a $g ticks (macro 'snap$g' no grabada)")
            for (step in planner.section(q, g)) {
                if (!currentCoroutineContext().isActive) return false
                val before = if (step.viewChanged && closedLoop) capture() else null
                if (step.viewChanged && closedLoop && before == null) { closedLoop = false; status("sin captura: lazo abierto") }
                if (!svc.runBatch(step.cmds)) return false
                if (step.viewChanged && closedLoop) {
                    delay(250)                                    // dejar asentar la animación del scroll
                    resync(step, before, capture())
                }
                done += step.cmds.size
                status("compases ${idx * barsPerChunk + 1}… · $done gestos")
            }
        }
        return true
    }
}
