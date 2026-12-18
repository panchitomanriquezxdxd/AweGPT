package com.awegpt.ai

import android.content.Context
import android.util.Log
import java.io.File

/**
 * Registro persistente de diagnóstico. Cada paso importante se escribe a disco ANTES de ejecutarse, así que
 * si el proceso muere (excepción no capturada o caída nativa de ONNX Runtime) el archivo dice cuál fue el último paso.
 */
object Diag {
    private var file: File? = null

    fun init(ctx: Context) {
        val f = File(ctx.filesDir, "awegpt_log.txt")
        if (f.exists() && f.length() > 100_000) f.delete()
        file = f
        val prev = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { t, e ->
            log("CRASH en hilo ${t.name}: ${Log.getStackTraceString(e)}")
            prev?.uncaughtException(t, e)
        }
    }

    @Synchronized
    fun log(msg: String) {
        Log.i("AweGPT", msg)
        runCatching { file?.appendText("${System.currentTimeMillis() % 100_000_000} $msg\n") }
    }

    fun tail(n: Int = 25): String = runCatching {
        file?.takeIf { it.exists() }?.readLines()?.takeLast(n)?.joinToString("\n")
    }.getOrNull() ?: ""

    fun clear() { runCatching { file?.delete() } }

    /** true si la última composición empezó y nunca terminó (la app murió a mitad). */
    fun lastRunDied(): Boolean {
        val lines = tail(400).lines()
        val start = lines.indexOfLast { it.contains("COMPOSE_START") }
        return start >= 0 && lines.drop(start).none { it.contains("COMPOSE_OK") || it.contains("COMPOSE_ERR") }
    }
}
