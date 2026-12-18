package com.awegpt

import android.Manifest
import android.app.AlertDialog
import android.content.ContentValues
import android.content.Intent
import android.content.pm.PackageManager
import android.media.MediaScannerConnection
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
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
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import com.awegpt.ai.AweLm
import com.awegpt.ai.Diag
import com.awegpt.ai.Presets
import com.awegpt.ai.Song
import com.awegpt.touch.AweTouchService
import com.awegpt.touch.CaptureService
import com.awegpt.touch.Controller
import com.awegpt.touch.MidiParser
import com.awegpt.touch.ScreenCapture
import com.awegpt.touch.Session
import com.awegpt.touch.Store
import kotlinx.coroutines.launch
import java.io.File

/** UI mínima y programática (sin layouts XML). */
class MainActivity : ComponentActivity() {

    private lateinit var info: TextView
    private var laneIdx = 0
    private var lm: AweLm? = null
    private var composing = false

    private val pickMidi = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) loadMidi(uri)
    }

    /** Acción en espera del permiso de almacenamiento (solo Android 9, ver [withStorage]). */
    private var pendingStorage: (() -> Unit)? = null
    private val askStorage = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        val action = pendingStorage
        pendingStorage = null
        if (granted) action?.invoke()
        else Toast.makeText(this, "Sin permiso de almacenamiento: copia el .mid a mano", Toast.LENGTH_LONG).show()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Diag.init(applicationContext)
        val died = Diag.lastRunDied()
        Store.loadCalib(this)?.let { Session.calib = it }

        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(32, 32, 32, 32) }
        info = TextView(this).apply { textSize = 14f; text = "AweGPT 0.1 — prototipo" }
        col.addView(info)

        fun btn(t: String, f: () -> Unit) = Button(this).apply { text = t; setOnClickListener { f() } }.also { col.addView(it) }

        btn("0 · COMPONER con IA en el móvil (y abrir en FL Studio Mobile)") { composeDialog() }
        btn("1 · Activar servicio de accesibilidad") { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
        if (ScreenCapture.needed)       // Android 9–10: sin esto no hay captura (calibración, macros, lazo cerrado)
            btn("1b · Permitir captura de pantalla (Android 9–10)") { askCapture() }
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

        btn("Ver / copiar registro de diagnóstico") { showLog() }
        setContentView(ScrollView(this).apply { addView(col) })
        refresh()
        if (died) showLog("La composición anterior se cortó (la app se cerró). Último registro:")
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
            if (ScreenCapture.needed) append("Captura de pantalla: ${if (ScreenCapture.isReady) "permitida ✓" else "pendiente (botón 1b)"}\n")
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

    /**
     * Ejecuta [action] cuando se puede escribir en Descargas. Android 10+ no pide nada (MediaStore);
     * Android 9 necesita el permiso WRITE_EXTERNAL_STORAGE en tiempo de ejecución: se pide y, si se concede, se ejecuta.
     */
    private fun withStorage(action: () -> Unit) {
        if (Build.VERSION.SDK_INT >= 29 ||
            ContextCompat.checkSelfPermission(this, Manifest.permission.WRITE_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED
        ) return action()
        pendingStorage = action
        askStorage.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE)
    }

    /** Escribe [bytes] en Descargas/AweGPT y devuelve su Uri, o null si no se pudo. Llamar siempre dentro de [withStorage]. */
    private fun saveBytes(bytes: ByteArray, name: String): Uri? {
        val fileName = File(if (name.endsWith(".mid", true)) name else "$name.mid").name   // .name: sin rutas ni ".."
        return try {
            if (Build.VERSION.SDK_INT >= 29) saveViaMediaStore(bytes, fileName) else saveViaFile(bytes, fileName)
        } catch (e: Exception) {
            Diag.log("SAVE_ERR ${android.util.Log.getStackTraceString(e)}")
            Toast.makeText(this, "No se pudo guardar: ${e.message}", Toast.LENGTH_LONG).show()
            null
        }
    }

    /** Android 10+: MediaStore.Downloads, sin permisos. */
    private fun saveViaMediaStore(bytes: ByteArray, fileName: String): Uri? {
        val cv = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, fileName)
            put(MediaStore.Downloads.MIME_TYPE, "audio/midi")
            put(MediaStore.Downloads.RELATIVE_PATH, "Download/AweGPT")
        }
        val out = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv)
        if (out == null) {
            Toast.makeText(this, "No se pudo crear el archivo", Toast.LENGTH_LONG).show()
            return null
        }
        contentResolver.openOutputStream(out)!!.use { it.write(bytes) }
        return out
    }

    /**
     * Android 9: archivo real en Download/AweGPT (MediaStore.Downloads no existe antes de la API 29).
     * El Uri sale de un FileProvider: un file:// provoca FileUriExposedException al abrirlo con otra app.
     */
    private fun saveViaFile(bytes: ByteArray, fileName: String): Uri? {
        val dir = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "AweGPT")
        if (!dir.isDirectory && !dir.mkdirs()) {
            Toast.makeText(this, "No se pudo crear Descargas/AweGPT", Toast.LENGTH_LONG).show()
            return null
        }
        val f = File(dir, fileName)
        f.writeBytes(bytes)
        MediaScannerConnection.scanFile(this, arrayOf(f.absolutePath), arrayOf("audio/midi"), null)   // que aparezca en el explorador
        return FileProvider.getUriForFile(this, "$packageName.fileprovider", f)
    }

    private fun saveToDownloads() = withStorage {
        val bytes = Session.midiBytes ?: return@withStorage Toast.makeText(this, "Elige un MIDI primero", Toast.LENGTH_SHORT).show()
        if (saveBytes(bytes, Session.midiName) != null) Toast.makeText(this, "Guardado en Descargas/AweGPT", Toast.LENGTH_LONG).show()
    }

    // ───────── captura de pantalla en Android 9–10 (en 11+ el servicio captura solo) ─────────
    private val captureLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
        val data = r.data
        if (r.resultCode == RESULT_OK && data != null) {
            ContextCompat.startForegroundService(
                this, Intent(this, CaptureService::class.java)
                    .putExtra(CaptureService.EXTRA_CODE, r.resultCode).putExtra(CaptureService.EXTRA_DATA, data)
            )
            Toast.makeText(this, "Captura de pantalla permitida", Toast.LENGTH_SHORT).show()
            Handler(Looper.getMainLooper()).postDelayed({ if (::info.isInitialized) refresh() }, 800)
        } else {
            Toast.makeText(this, "Sin captura no hay calibración ni lazo cerrado", Toast.LENGTH_LONG).show()
        }
    }

    private fun askCapture() {
        val mgr = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        captureLauncher.launch(mgr.createScreenCaptureIntent())
    }

    // ───────── IA en el dispositivo (ONNX Runtime) ─────────
    private fun showLog(title: String = "Registro de diagnóstico") {
        val text = Diag.tail().ifBlank { "(vacío)" }
        AlertDialog.Builder(this).setTitle(title).setMessage(text)
            .setPositiveButton("Copiar") { _, _ ->
                val cm = getSystemService(android.content.Context.CLIPBOARD_SERVICE) as android.content.ClipboardManager
                cm.setPrimaryClip(android.content.ClipData.newPlainText("AweGPT", text))
                Toast.makeText(this, "Copiado: pégalo en el chat", Toast.LENGTH_SHORT).show()
            }
            .setNegativeButton("Cerrar", null).show()
    }

    private fun composeDialog() {
        if (composing) return Toast.makeText(this, "Ya hay una composición en curso", Toast.LENGTH_SHORT).show()
        val names = Presets.all.keys.toList()
        AlertDialog.Builder(this).setTitle("Estilo a componer")
            .setItems(names.toTypedArray()) { _, i -> composeAi(names[i]) }.show()
    }

    private fun composeAi(preset: String) {
        composing = true
        info.text = "Cargando el modelo…"
        Diag.log("COMPOSE_START $preset")
        Thread {
            try {
                val model = lm ?: AweLm(applicationContext).also { lm = it }
                val seed = System.nanoTime() and 0xFFFF
                val song = model.compose(Presets.all.getValue(preset), preset, seed) { i, n ->
                    runOnUiThread { info.text = "Componiendo con IA ($preset)… compás $i/$n" }
                }
                val bytes = song.toMidi()
                Diag.log("COMPOSE_OK ${song.noteCount} notas, ${bytes.size} bytes")
                runOnUiThread { onComposed(bytes, "awegpt_ia_${preset}_$seed.mid", song) }
            } catch (t: Throwable) {                       // OOM, ONNX Runtime no cargado, asset ausente…
                Diag.log("COMPOSE_ERR ${android.util.Log.getStackTraceString(t)}")
                runOnUiThread {
                    composing = false
                    info.text = "Error al componer: ${t.javaClass.simpleName}: ${t.message}"
                }
            }
        }.start()
    }

    private fun onComposed(bytes: ByteArray, name: String, song: Song) {
        composing = false
        Session.midiBytes = bytes
        Session.midiName = name
        Session.parsed = runCatching { MidiParser.parse(bytes) }
            .onFailure { Diag.log("parse del MIDI generado falló: $it") }.getOrNull()
        laneIdx = 0
        refresh()
        AlertDialog.Builder(this).setTitle("Canción lista")
            .setMessage("${song.noteCount} notas, ${song.totalTicks / 384} compases.\nSe cargó en la app: puedes dibujar un carril (paso 9).")
            .setPositiveButton("Abrir en FL Studio Mobile") { _, _ -> openInFl(bytes, name) }
            .setNeutralButton("Guardar en Descargas") { _, _ -> saveToDownloads() }
            .setNegativeButton("Cerrar", null).show()
    }

    /** Guarda el .mid y lo abre con FL Studio Mobile (o con el selector si no está instalado). */
    private fun openInFl(bytes: ByteArray, name: String) = withStorage {
        val uri = saveBytes(bytes, name) ?: return@withStorage
        val view = Intent(Intent.ACTION_VIEW).setDataAndType(uri, "audio/midi")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        try {
            startActivity(Intent(view).setPackage("com.imageline.FLM"))
        } catch (e: Exception) {
            runCatching { startActivity(Intent.createChooser(view, "Abrir MIDI con…")) }
                .onFailure { Toast.makeText(this, "Ninguna app abre MIDI: importa el archivo desde FL (Descargas/AweGPT)", Toast.LENGTH_LONG).show() }
        }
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
        Toast.makeText(
            this,
            ScreenCapture.missingHint()?.let { "Sin captura se dibuja a ciegas (poco fiable): $it" }
                ?: "Abre el Piano Roll del instrumento en FL (5 s)",
            Toast.LENGTH_LONG
        ).show()
    }

    override fun onDestroy() { super.onDestroy(); lm?.close() }

    override fun onResume() { super.onResume(); if (::info.isInitialized) refresh() }
}
