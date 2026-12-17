package com.awegpt.touch

/** Nota a PPQ=96. channel = canal MIDI de origen (9 = batería GM). */
data class Note(
    val pitch: Int,
    val startTick: Int,
    val durTicks: Int,
    val velocity: Int = 100,
    val channel: Int = 0
)

/** Comandos táctiles. `retryable=false` en todo lo que escribe notas (un reintento a ciegas duplicaría la nota). */
sealed interface Cmd {
    val retryable: Boolean

    data class Tap(
        val x: Float, val y: Float, val holdMs: Long = 45,
        override val retryable: Boolean = false
    ) : Cmd

    /** Dibuja/estira una nota: pre-hold -> arrastre -> post-hold (el punto final se "asienta"). */
    data class Drag(
        val x0: Float, val y0: Float, val x1: Float, val y1: Float, val durationMs: Long,
        val preHoldMs: Long = 70, val postHoldMs: Long = 50,
        override val retryable: Boolean = false
    ) : Cmd

    /** Scroll sin inercia: el tramo final estacionario (settleMs) mata la velocidad de salida (fling). */
    data class Swipe(
        val x0: Float, val y0: Float, val x1: Float, val y1: Float, val durationMs: Long,
        val settleMs: Long = 90, override val retryable: Boolean = true
    ) : Cmd

    /** Dos dedos simétricos respecto al centro; la separación va de s0 a s1 (zoom in si s1 > s0). */
    data class Pinch(
        val cx: Float, val cy: Float, val s0: Float, val s1: Float,
        val durationMs: Long = 450, val horizontal: Boolean = true,
        override val retryable: Boolean = true
    ) : Cmd

    data class Wait(val ms: Long, override val retryable: Boolean = false) : Cmd
}

/** Estado de la vista antes de un paso (para re-sincronizar con visión). */
data class ViewState(val t0: Double, val pTop: Double, val zx: Double)

/**
 * Un paso del plan. Si [viewChanged], el ejecutor debe medir la vista real al terminar
 * (Vision) y corregir el Viewport antes de pedir el siguiente paso al planificador.
 */
data class Step(
    val cmds: List<Cmd>,
    val viewChanged: Boolean,
    val before: ViewState? = null,
    val expectDx: Double = 0.0,      // desplazamiento esperado del contenido en px (horizontal)
    val expectDy: Double = 0.0,      // idem vertical
    val expectZoom: Double = 1.0,    // razón de zoom esperada
    val anchorX: Float = 0f          // x (pantalla) del centro del pinch
)
