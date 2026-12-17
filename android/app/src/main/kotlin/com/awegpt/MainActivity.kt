package com.awegpt

import android.app.AlertDialog
import android.content.ContentValues
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.provider.Settings
import android.text.InputType
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import com.awegpt.touch.AweTouchService
import com.awegpt.touch.Controller
import com.awegpt.touch.MidiParser
import com.awegpt.touch.Session
import com.awegpt.touch.Store
import kotlinx.coroutines.launch

/** UI mínima y programática (sin layouts XML). */
class MainActivity : ComponentActivity() {

    private lateinit var info: TextView
    private var laneIdx = 0

    private val pickMidi = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) loadMidi(uri)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Store.loadCalib(this)?.let { Session.calib = it }

        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(32, 32, 32, 32) }
        info = TextView(this).apply { textSize = 14f; text = "AweGPT 0.1 — prototipo" }
        col.addView(info)

        fun btn(t: String, f: () -> Unit) = Button(this).apply { text = t; setOnClickListener { f() } }.also { col.addView(it) }

        btn("1 · Activar servicio de accesibilidad") { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
        btn("2 · Elegir MIDI (.mid)") { pickMidi.launch(arrayOf("audio/midi", "audio/mid", "application/octet-stream", "*/*")) }
        btn("3 · Guardar MIDI en Descargas/AweGPT (para importar en FL)") { saveToDownloads() }
        btn("4 · Elegir carril a dibujar") { chooseLane() }

        val cEdit = EditText(this).apply {
            hint = "Pitch MIDI de la tecla DO que marcarás (FL: C5 = 60)"; inputType = InputType.TYPE_CLASS_NUMBER
            setText(Session.cPitch.toString())
        }
        col.addView(cEdit)
        btn("5 · Calibrar piano roll (8 toques sobre captura)") {
            Session.cPitch = cEdit.text.toString().toIntOrNull() ?: 60
            withService { Controller.calibrate(it) }
        }
        btn("6 · Grabar macro 'import' (menú de FL hasta el archivo)") { withService { Controller.recordMacro(it, "import") } }
        btn("7 · Grabar macro de snap (24 = 1/16, 12 = 1/32)") { askSnap() }
        btn("8 · Abrir FL + reproducir macro 'import'") { openFlAndImport() }
        btn("9 · DIBUJAR carril elegido con gestos (5 s para ir a FL)") { drawLane() }

        setContentView(ScrollView(this).apply { addView(col) })
        refresh()
    }

    private fun withService(f: (AweTouchService) -> Unit) {
        val s = AweTouchService.instance
        if (s == null) Toast.makeText(this, "Activa primero el servicio de accesibilidad", Toast.LENGTH_LONG).show() else f(s)
    }

    private fun refresh() {
        val p = Session.parsed
        val lane = p?.tracks?.getOrNull(laneIdx)
        info.text = buildString {
            append("AweGPT 0.1 — prototipo\n")
            append("Servicio: ${if (AweTouchService.instance != null) "activo ✓" else "inactivo"}\n")
            append("Calibración: ${if (Session.calib != null) "guardada ✓" else "pendiente"}\n")
            append("MIDI: ${if (p != null) "${Session.midiName} — ${p.tracks.size} carriles, ${p.tempos.size} cambios de tempo" else "ninguno"}\n")
            if (lane != null) append("Carril: ${lane.name} (${lane.notes.size} notas)")
        }
    }

    private fun loadMidi(uri: Uri) = runCatching {
        val bytes = contentResolver.openInputStream(uri)!!.use { it.readBytes() }
        Session.midiBytes = bytes
        Session.midiName = uri.lastPathSegment?.substringAfterLast('/')?.ifBlank { null } ?: "awegpt.mid"
        Session.parsed = MidiParser.parse(bytes)
        laneIdx = 0
        refresh()
    }.onFailure { Toast.makeText(this, "MIDI inválido: ${it.message}", Toast.LENGTH_LONG).show() }

    private fun chooseLane() {
        val p = Session.parsed ?: return Toast.makeText(this, "Elige un MIDI primero", Toast.LENGTH_SHORT).show()
        AlertDialog.Builder(this).setTitle("Carril")
            .setItems(p.tracks.map { "${it.name} (${it.notes.size})" }.toTypedArray()) { _, i -> laneIdx = i; refresh() }
            .show()
    }

    private fun askSnap() {
        AlertDialog.Builder(this).setTitle("Snap a grabar")
            .setItems(arrayOf("48 (1/8)", "24 (1/16)", "12 (1/32)", "6 (1/64)")) { _, i ->
                val g = intArrayOf(48, 24, 12, 6)[i]
                withService { Controller.recordMacro(it, "snap$g") }
            }.show()
    }

    private fun saveToDownloads() {
        val bytes = Session.midiBytes ?: return Toast.makeText(this, "Elige un MIDI primero", Toast.LENGTH_SHORT).show()
        if (Build.VERSION.SDK_INT < 29) return Toast.makeText(this, "Android 10+ requerido: copia el .mid a mano", Toast.LENGTH_LONG).show()
        val cv = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, Session.midiName.let { if (it.endsWith(".mid", true)) it else "$it.mid" })
            put(MediaStore.Downloads.MIME_TYPE, "audio/midi")
            put(MediaStore.Downloads.RELATIVE_PATH, "Download/AweGPT")
        }
        val out = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv)
        if (out == null) return Toast.makeText(this, "No se pudo crear el archivo", Toast.LENGTH_LONG).show()
        contentResolver.openOutputStream(out)!!.use { it.write(bytes) }
        Toast.makeText(this, "Guardado en Descargas/AweGPT", Toast.LENGTH_LONG).show()
    }

    private fun openFlAndImport() {
        val i = packageManager.getLaunchIntentForPackage("com.imageline.FLM")
            ?: return Toast.makeText(this, "FL Studio Mobile no encontrado (¿paquete distinto?)", Toast.LENGTH_LONG).show()
        withService { svc ->
            startActivity(i)                      // se lanza desde la actividad en primer plano
            Handler(Looper.getMainLooper()).postDelayed({
                svc.appScope.launch {
                    val ok = Controller.playMacro(svc, "import")
                    svc.overlay.setStatus(if (ok) "macro import ✓" else "no hay macro 'import'")
                }
            }, 3000)
        }
    }

    private fun drawLane() {
        val lane = Session.parsed?.tracks?.getOrNull(laneIdx)
            ?: return Toast.makeText(this, "Elige MIDI y carril", Toast.LENGTH_SHORT).show()
        withService { Controller.draw(it, lane.notes) }
        Toast.makeText(this, "Abre el Piano Roll del instrumento en FL (5 s)", Toast.LENGTH_LONG).show()
    }

    override fun onResume() { super.onResume(); if (::info.isInitialized) refresh() }
}
