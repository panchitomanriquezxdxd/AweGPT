package com.awegpt.touch

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.Image
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.SystemClock
import kotlinx.coroutines.delay

/**
 * Captura de pantalla para Android 9–10 (API 26–29), donde `AccessibilityService.takeScreenshot` (API 30+) no existe.
 * Usa MediaProjection: el usuario la autoriza una vez desde la app (botón «1b») y [CaptureService] mantiene
 * la proyección viva en primer plano. En Android 11+ no se usa nada de esto.
 *
 * Mantiene un VirtualDisplay + ImageReader y guarda SIEMPRE el último fotograma: un VirtualDisplay solo emite
 * fotogramas cuando la imagen cambia, así que en una pantalla estática no habría "siguiente" que esperar.
 */
object ScreenCapture {

    private val lock = Any()
    private var projection: MediaProjection? = null
    private var thread: HandlerThread? = null
    private var handler: Handler? = null
    private var reader: ImageReader? = null
    private var display: VirtualDisplay? = null
    private var latest: Image? = null
    private var width = 0
    private var height = 0
    private var generation = 0

    /** true si el usuario ya autorizó la captura y la proyección sigue viva. */
    val isReady: Boolean get() = synchronized(lock) { projection != null }

    /** Este respaldo solo hace falta (y solo existe) por debajo de Android 11. */
    val needed: Boolean get() = Build.VERSION.SDK_INT < Build.VERSION_CODES.R

    /** Mensaje para el usuario cuando falta el permiso de captura; null si no hace falta o ya está. */
    fun missingHint(): String? =
        if (needed && !isReady) "falta permitir la captura de pantalla (botón 1b de la app)" else null

    fun start(p: MediaProjection) = synchronized(lock) {
        stopLocked()
        val t = HandlerThread("awegpt-capture").also { it.start() }
        val h = Handler(t.looper)
        thread = t; handler = h; projection = p
        // el usuario puede revocarla desde la barra de estado: limpiar todo
        p.registerCallback(object : MediaProjection.Callback() { override fun onStop() { stop() } }, h)
    }

    fun stop() = synchronized(lock) { stopLocked() }

    private fun stopLocked() {
        val p = projection
        projection = null
        generation++
        display?.release(); display = null
        latest?.close(); latest = null
        reader?.close(); reader = null
        width = 0; height = 0
        thread?.quitSafely(); thread = null; handler = null
        runCatching { p?.stop() }
    }

    /** Crea (o recrea tras una rotación) el VirtualDisplay del tamaño pedido. */
    private fun ensureLocked(w: Int, h: Int, dpi: Int): Boolean {
        val p = projection ?: return false
        if (reader != null && w == width && h == height) return true
        display?.release(); display = null
        latest?.close(); latest = null
        reader?.close(); reader = null
        generation++
        val gen = generation
        val r = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 3)
        r.setOnImageAvailableListener({ rd ->
            val img = runCatching { rd.acquireLatestImage() }.getOrNull() ?: return@setOnImageAvailableListener
            synchronized(lock) {
                if (gen == generation) { latest?.close(); latest = img } else img.close()
            }
        }, handler)
        display = runCatching {
            p.createVirtualDisplay("awegpt", w, h, dpi, DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, r.surface, null, handler)
        }.getOrNull()
        if (display == null) { r.close(); return false }
        reader = r; width = w; height = h
        return true
    }

    /** Último fotograma como Bitmap ARGB_8888 de w×h (píxeles de pantalla), o null si no hay permiso / se agota el tiempo. */
    suspend fun grab(w: Int, h: Int, dpi: Int, timeoutMs: Long = 1500): Bitmap? {
        if (!synchronized(lock) { ensureLocked(w, h, dpi) }) return null
        val end = SystemClock.uptimeMillis() + timeoutMs
        while (true) {
            val bmp = synchronized(lock) { latest?.let { toBitmap(it) } }
            if (bmp != null) return bmp
            if (SystemClock.uptimeMillis() >= end) return null
            delay(40)
        }
    }

    private fun toBitmap(img: Image): Bitmap? = runCatching {
        val plane = img.planes[0]
        val rowPixels = plane.rowStride / plane.pixelStride      // el buffer puede traer relleno al final de cada fila
        val raw = Bitmap.createBitmap(rowPixels, img.height, Bitmap.Config.ARGB_8888)
        plane.buffer.rewind()
        raw.copyPixelsFromBuffer(plane.buffer)
        if (rowPixels == img.width) raw
        else Bitmap.createBitmap(raw, 0, 0, img.width, img.height).also { raw.recycle() }
    }.getOrNull()
}

/**
 * Servicio en primer plano que sostiene la MediaProjection (Android 10 lo exige; en Android 9 es inocuo).
 * La actividad lo arranca con el resultado del diálogo de permiso (`EXTRA_CODE` + `EXTRA_DATA`).
 */
class CaptureService : Service() {

    companion object {
        const val EXTRA_CODE = "code"
        const val EXTRA_DATA = "data"
        private const val CHANNEL = "awegpt_capture"
        private const val NOTIF_ID = 17
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // startForeground ANTES de pedir la proyección (Android 10+ lo exige) y antes de que pasen 5 s
        goForeground()
        val code = intent?.getIntExtra(EXTRA_CODE, Activity.RESULT_CANCELED) ?: Activity.RESULT_CANCELED
        @Suppress("DEPRECATION") val data = intent?.getParcelableExtra<Intent>(EXTRA_DATA)
        if (code != Activity.RESULT_OK || data == null) { stopSelf(); return START_NOT_STICKY }

        val mgr = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val p = runCatching { mgr.getMediaProjection(code, data) }.getOrNull()
        if (p == null) { stopSelf(); return START_NOT_STICKY }
        ScreenCapture.start(p)
        return START_NOT_STICKY            // el permiso es de un solo uso: si el sistema mata el servicio, hay que volver a pedirlo
    }

    private fun goForeground() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Captura de pantalla", NotificationManager.IMPORTANCE_LOW))
        val n = Notification.Builder(this, CHANNEL)
            .setContentTitle("AweGPT")
            .setContentText("Captura de pantalla activa (calibración y lazo cerrado)")
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q)
            startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
        else
            startForeground(NOTIF_ID, n)
    }

    override fun onDestroy() {
        ScreenCapture.stop()
        super.onDestroy()
    }
}
