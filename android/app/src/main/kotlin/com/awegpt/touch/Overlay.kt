package com.awegpt.touch

import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.PointF
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlin.coroutines.resume

/**
 * Ventanas TYPE_ACCESSIBILITY_OVERLAY (no requieren SYSTEM_ALERT_WINDOW):
 *  - barra flotante arrastrable: ■ detener todo · ⏸ pausa · 📍 marcar paso de macro · ✔ fin
 *  - capturador de puntos sobre una captura de pantalla CONGELADA (calibración y grabación de macros)
 */
class Overlay(private val svc: AweTouchService) {

    private val wm = svc.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private var controls: View? = null
    private var markBtn: Button? = null
    private var doneBtn: Button? = null
    private var statusTv: TextView? = null
    var onMark: (() -> Unit)? = null
    var onDone: (() -> Unit)? = null

    private fun lp(w: Int, h: Int, flags: Int) = WindowManager.LayoutParams(
        w, h, WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY, flags, PixelFormat.TRANSLUCENT
    )

    fun showControls() = svc.runOnMain {
        if (controls != null) return@runOnMain
        val params = lp(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                    WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                    WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS
        ).apply { gravity = Gravity.TOP or Gravity.START; x = 24; y = 24 }

        fun btn(t: String, onClick: () -> Unit) = Button(svc).apply {
            text = t; textSize = 13f; minWidth = 0; minimumWidth = 0
            setPadding(18, 6, 18, 6); setOnClickListener { onClick() }
        }

        val handle = TextView(svc).apply {
            text = "⠿"; textSize = 20f; setTextColor(Color.WHITE); setPadding(14, 0, 14, 0)
        }
        statusTv = TextView(svc).apply { textSize = 11f; setTextColor(Color.WHITE); setPadding(10, 0, 10, 0) }
        markBtn = btn("📍") { onMark?.invoke() }.apply { visibility = View.GONE }
        doneBtn = btn("✔") { onDone?.invoke() }.apply { visibility = View.GONE }
        val pauseBtn = btn("⏸") { }
        pauseBtn.setOnClickListener {
            if (svc.isPaused()) svc.resume() else svc.pause()
            pauseBtn.text = if (svc.isPaused()) "▶" else "⏸"
        }
        val stopBtn = btn("■") { svc.cancelAll(); setStatus("detenido") }

        val row = LinearLayout(svc).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(0xCC202020.toInt())
            gravity = Gravity.CENTER_VERTICAL
            addView(handle); addView(stopBtn); addView(pauseBtn); addView(markBtn); addView(doneBtn); addView(statusTv)
        }
        handle.setOnTouchListener(object : View.OnTouchListener {
            var sx = 0f; var sy = 0f; var ox = 0; var oy = 0
            override fun onTouch(v: View, e: MotionEvent): Boolean {
                when (e.action) {
                    MotionEvent.ACTION_DOWN -> { sx = e.rawX; sy = e.rawY; ox = params.x; oy = params.y }
                    MotionEvent.ACTION_MOVE -> {
                        params.x = ox + (e.rawX - sx).toInt(); params.y = oy + (e.rawY - sy).toInt()
                        wm.updateViewLayout(row, params)
                    }
                }
                return true
            }
        })
        wm.addView(row, params)
        controls = row
    }

    fun setStatus(t: String) = svc.runOnMain { statusTv?.text = t }

    fun setRecording(on: Boolean) = svc.runOnMain {
        markBtn?.visibility = if (on) View.VISIBLE else View.GONE
        doneBtn?.visibility = if (on) View.VISIBLE else View.GONE
    }

    private fun hideControls(hide: Boolean) = svc.runOnMain {
        controls?.visibility = if (hide) View.INVISIBLE else View.VISIBLE
    }

    fun hideAll() = svc.runOnMain { controls?.let { runCatching { wm.removeView(it) } }; controls = null }

    /**
     * Congela la pantalla (captura) y pide un toque por cada prompt. Devuelve las coordenadas en
     * píxeles de pantalla, o null si se cancela / no hay captura (Android 9–10: hay que permitirla antes en la app).
     */
    suspend fun capturePoints(prompts: List<String>): List<PointF>? {
        hideControls(true)
        delay(250)
        val shot = svc.screenshot()
        hideControls(false)
        if (shot == null) {
            ScreenCapture.missingHint()?.let { setStatus(it) }
            return null
        }

        return withContext(Dispatchers.Main) {
            suspendCancellableCoroutine<List<PointF>?> { cont ->
                val root = FrameLayout(svc)
                val img = ImageView(svc).apply { setImageBitmap(shot); scaleType = ImageView.ScaleType.FIT_XY }
                val hint = TextView(svc).apply {
                    text = prompts[0]; textSize = 16f; setTextColor(Color.WHITE)
                    setBackgroundColor(0xCC000000.toInt()); setPadding(24, 14, 24, 14)
                }
                val cancel = Button(svc).apply { text = "Cancelar" }
                root.addView(img, FrameLayout.LayoutParams(-1, -1))
                root.addView(hint, FrameLayout.LayoutParams(-2, -2, Gravity.TOP or Gravity.CENTER_HORIZONTAL))
                root.addView(cancel, FrameLayout.LayoutParams(-2, -2, Gravity.TOP or Gravity.END))

                val pts = ArrayList<PointF>()
                var finished = false
                fun finish(res: List<PointF>?) {
                    if (finished) return
                    finished = true
                    runCatching { wm.removeView(root) }
                    if (cont.isActive) cont.resume(res)
                }
                cancel.setOnClickListener { finish(null) }
                img.setOnTouchListener { _, e ->
                    if (e.action == MotionEvent.ACTION_UP) {
                        pts += PointF(e.rawX, e.rawY)
                        val m = View(svc).apply { setBackgroundColor(Color.RED) }
                        root.addView(m, FrameLayout.LayoutParams(26, 26).apply {
                            leftMargin = (e.rawX - 13).toInt(); topMargin = (e.rawY - 13).toInt()
                        })
                        if (pts.size >= prompts.size) finish(pts) else hint.text = prompts[pts.size]
                    }
                    true
                }
                cont.invokeOnCancellation { runCatching { wm.removeView(root) } }
                wm.addView(root, lp(-1, -1,
                    WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS))
            }
        }
    }
}
