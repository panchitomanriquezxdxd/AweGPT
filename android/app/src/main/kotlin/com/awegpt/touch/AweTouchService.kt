package com.awegpt.touch

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.accessibilityservice.GestureDescription.StrokeDescription
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Path
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.annotation.RequiresApi
import android.util.DisplayMetrics
import android.view.Display
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlin.coroutines.resume
import kotlin.math.hypot

/**
 * Servicio que ejecuta una COLA SECUENCIAL de gestos. Un único consumidor garantiza un solo
 * dispatchGesture en vuelo (el sistema cancela gestos solapados).
 */
class AweTouchService : AccessibilityService() {

    private class Item(val cmd: Cmd, val result: CompletableDeferred<Boolean>)
    private data class Seg(val path: Path, val durationMs: Long)

    private val main = Handler(Looper.getMainLooper())
    val appScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val queue = Channel<Item>(Channel.UNLIMITED)
    private var worker: Job? = null

    @Volatile private var paused = false
    @Volatile private var generation = 0
    @Volatile var screenW = 1080; private set
    @Volatile var screenH = 1920; private set

    /** Paquete que debe estar en primer plano (verifícalo en tu dispositivo); null = no comprobar. */
    @Volatile var targetPackage: String? = "com.imageline.FLM"
    @Volatile var interGestureGapMs = 35L
    @Volatile var maxRetries = 2

    val overlay: Overlay by lazy { Overlay(this) }

    companion object {
        @Volatile var instance: AweTouchService? = null
            private set
    }

    // ───────────────────────── ciclo de vida ─────────────────────────
    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        refreshScreen()
        startWorker()
        overlay.showControls()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        refreshScreen()                       // FL Mobile usa landscape: la rotación cambia W/H
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) = Unit
    override fun onInterrupt() { cancelAll() }

    override fun onDestroy() {
        instance = null
        cancelAll()
        overlay.hideAll()
        appScope.cancel()
        super.onDestroy()
    }

    fun runOnMain(block: () -> Unit) { main.post(block) }

    // ───────────────────────── API pública ─────────────────────────
    suspend fun tap(x: Float, y: Float, holdMs: Long = 45): Boolean =
        enqueue(Cmd.Tap(x, y, holdMs, retryable = true)).await()

    suspend fun dragNote(startX: Float, startY: Float, endX: Float, endY: Float, durationMs: Long): Boolean =
        enqueue(Cmd.Drag(startX, startY, endX, endY, durationMs)).await()

    suspend fun pinchZoom(centerX: Float, centerY: Float, zoomIn: Boolean): Boolean {
        val (a, b) = if (zoomIn) 180f to 520f else 520f to 180f
        return enqueue(Cmd.Pinch(centerX, centerY, a, b)).await()
    }

    suspend fun swipe(x0: Float, y0: Float, x1: Float, y1: Float, durationMs: Long): Boolean =
        enqueue(Cmd.Swipe(x0, y0, x1, y1, durationMs)).await()

    fun enqueue(cmd: Cmd): Deferred<Boolean> {
        val item = Item(cmd, CompletableDeferred())
        if (queue.trySend(item).isFailure) item.result.complete(false)
        return item.result
    }

    /** Encola un lote y espera a que termine entero; false si algún gesto falló o se canceló. */
    suspend fun runBatch(cmds: List<Cmd>): Boolean = cmds.map { enqueue(it) }.awaitAll().all { it }

    fun pause() { paused = true }
    fun resume() { paused = false }
    fun isPaused() = paused

    /** Kill-switch: vacía la cola; el gesto en vuelo termina solo. */
    fun cancelAll() {
        generation++
        while (true) {
            val item = queue.tryReceive().getOrNull() ?: break
            item.result.complete(false)
        }
    }

    /**
     * Captura de pantalla. Android 11+: `takeScreenshot` del propio servicio (sin diálogos).
     * Android 9–10: MediaProjection ([ScreenCapture]), que el usuario autoriza una vez desde la app.
     * null si no hay forma de capturar (en Android 9–10: falta ese permiso).
     */
    suspend fun screenshot(): Bitmap? =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) systemScreenshot() else projectionScreenshot()

    private suspend fun projectionScreenshot(): Bitmap? {
        if (!ScreenCapture.isReady) return null
        repeat(3) {
            // el VirtualDisplay se crea del tamaño exacto de la pantalla: así las coordenadas de la captura == las del gesto
            ScreenCapture.grab(screenW, screenH, resources.displayMetrics.densityDpi)?.let { return it }
            delay(300)
        }
        return null
    }

    /** API 30+. Reintenta: el sistema limita la frecuencia. */
    @RequiresApi(Build.VERSION_CODES.R)
    private suspend fun systemScreenshot(): Bitmap? {
        repeat(3) {
            val bmp = suspendCancellableCoroutine<Bitmap?> { cont ->
                takeScreenshot(Display.DEFAULT_DISPLAY, mainExecutor, object : TakeScreenshotCallback {
                    override fun onSuccess(r: ScreenshotResult) {
                        val hb = r.hardwareBuffer
                        val hw = Bitmap.wrapHardwareBuffer(hb, r.colorSpace)
                        val bmp = hw?.copy(Bitmap.Config.ARGB_8888, false)
                        hw?.recycle()                                  // el bitmap de hardware retenía el buffer
                        hb.close()
                        if (cont.isActive) cont.resume(bmp)
                    }
                    override fun onFailure(errorCode: Int) { if (cont.isActive) cont.resume(null) }
                })
            }
            if (bmp != null) return bmp
            delay(450)
        }
        return null
    }

    // ───────────────────────── worker secuencial ─────────────────────────
    private fun startWorker() {
        worker?.cancel()
        worker = appScope.launch {
            for (item in queue) {
                val gen = generation
                var ok = false
                var attempt = 0
                val maxAttempts = if (item.cmd.retryable) maxRetries else 0
                while (isActive && !ok && attempt <= maxAttempts) {
                    awaitReady(gen)
                    if (gen != generation) break
                    ok = try { execute(item.cmd) }
                    catch (e: CancellationException) { throw e }
                    catch (_: Exception) { false }
                    if (!ok) delay(80L * (attempt + 1))
                    attempt++
                }
                item.result.complete(ok)
                delay(interGestureGapMs)
            }
        }
    }

    private suspend fun awaitReady(gen: Int) {
        var waited = 0L
        while ((paused || !targetInForeground()) && gen == generation) {
            delay(150)
            waited += 150
            // sin esto la cola esperaba a FL en silencio y parecía colgada
            if (waited == 3_000L && !paused) overlay.setStatus("esperando a FL Studio Mobile en primer plano…")
        }
    }

    private fun targetInForeground(): Boolean {
        val pkg = targetPackage ?: return true
        return rootInActiveWindow?.packageName?.toString() == pkg
    }

    // ───────────────────────── ejecución ─────────────────────────
    private suspend fun execute(cmd: Cmd): Boolean = when (cmd) {
        is Cmd.Tap -> chain(listOf(Seg(pt(cmd.x, cmd.y), cmd.holdMs)))

        is Cmd.Drag -> chain(listOf(
            Seg(pt(cmd.x0, cmd.y0), cmd.preHoldMs),
            Seg(line(cmd.x0, cmd.y0, cmd.x1, cmd.y1), cmd.durationMs),
            Seg(pt(cmd.x1, cmd.y1), cmd.postHoldMs)
        ))

        is Cmd.Swipe -> chain(listOf(
            Seg(line(cmd.x0, cmd.y0, cmd.x1, cmd.y1), cmd.durationMs),
            Seg(pt(cmd.x1, cmd.y1), cmd.settleMs)
        ))

        is Cmd.Pinch -> pinch(cmd)
        is Cmd.Wait -> { delay(cmd.ms); true }
    }

    /**
     * Un dedo en varios segmentos: los tramos intermedios usan willContinue=true y su
     * continuación se despacha en un dispatchGesture POSTERIOR (lo exige la API); el dedo
     * permanece apoyado entre despachos.
     */
    private suspend fun chain(segs: List<Seg>): Boolean {
        var prev: StrokeDescription? = null
        for ((i, s) in segs.withIndex()) {
            val more = i < segs.lastIndex
            val dur = s.durationMs.coerceIn(1L, GestureDescription.getMaxGestureDuration())
            val stroke = prev?.continueStroke(s.path, 0, dur, more) ?: StrokeDescription(s.path, 0, dur, more)
            val gesture = GestureDescription.Builder().addStroke(stroke).build()
            if (!dispatch(gesture, dur)) return false
            prev = stroke
        }
        return true
    }

    private suspend fun pinch(c: Cmd.Pinch): Boolean {
        fun finger(sign: Float): Path =
            if (c.horizontal) line(c.cx + sign * c.s0 / 2, c.cy, c.cx + sign * c.s1 / 2, c.cy)
            else line(c.cx, c.cy + sign * c.s0 / 2, c.cx, c.cy + sign * c.s1 / 2)

        val g = GestureDescription.Builder()
            .addStroke(StrokeDescription(finger(-1f), 0, c.durationMs))
            .addStroke(StrokeDescription(finger(+1f), 0, c.durationMs))
            .build()
        return dispatch(g, c.durationMs)
    }

    /** Suspende hasta onCompleted/onCancelled. Timeout de seguridad = duración + 3 s. */
    private suspend fun dispatch(g: GestureDescription, expectedMs: Long): Boolean =
        withTimeoutOrNull(expectedMs + 3_000) {
            suspendCancellableCoroutine<Boolean> { cont ->
                val cb = object : GestureResultCallback() {
                    override fun onCompleted(d: GestureDescription?) { if (cont.isActive) cont.resume(true) }
                    override fun onCancelled(d: GestureDescription?) { if (cont.isActive) cont.resume(false) }
                }
                if (!dispatchGesture(g, cb, main) && cont.isActive) cont.resume(false)
            }
        } ?: false

    // ───────────────────────── utilidades ─────────────────────────
    private fun cx(x: Float) = x.coerceIn(1f, screenW - 1f)      // coordenadas negativas => excepción
    private fun cy(y: Float) = y.coerceIn(1f, screenH - 1f)

    private fun pt(x: Float, y: Float) = Path().apply { moveTo(cx(x), cy(y)) }

    private fun line(x0: Float, y0: Float, x1: Float, y1: Float) = Path().apply {
        moveTo(cx(x0), cy(y0))
        if (hypot(x1 - x0, y1 - y0) >= 1f) lineTo(cx(x1), cy(y1))
    }

    private fun refreshScreen() {
        val wm = getSystemService(WINDOW_SERVICE) as WindowManager
        if (Build.VERSION.SDK_INT >= 30) {
            val b = wm.maximumWindowMetrics.bounds
            screenW = b.width(); screenH = b.height()
        } else {
            val m = DisplayMetrics()
            @Suppress("DEPRECATION") wm.defaultDisplay.getRealMetrics(m)
            screenW = m.widthPixels; screenH = m.heightPixels
        }
    }
}
