# AweGPT — Arquitectura

```
                 ┌────────────────────────────────────────────┐
  Modelo (ONNX)  │  planificador de forma + LM + restricciones │   Fases 3–5 (ml/)
                 └──────────────┬─────────────────────────────┘
                                │  Note(pitch, start_tick, dur_ticks, velocity) @ PPQ 96
              ┌─────────────────┴─────────────────┐
              ▼                                   ▼
   .mid + stems (pc/awegpt_pc.py)        Score-to-Touch Engine (android/)
   ├─ importar en FL Mobile (ruta rápida)   ├─ Planner  → Step(cmds, viewChanged)
   └─ importar en FL Desktop (pyautogui)    ├─ AweTouchService (cola + dispatchGesture)
                                            └─ Vision (perfiles 1-D) → re-sincroniza Viewport
```

**Ruta A (rápida, exacta):** generar `.mid` (mejor un archivo por instrumento = *stems*) e importarlo en FL.
**Ruta B (respaldo):** dibujar con gestos lo que el MIDI no cubre o cuando se quiera "operar como un humano".

## 1. Modelo del viewport

| Símbolo | Significado |
|---|---|
| `PPQ` | ticks por negra (96) |
| `(L,T,R,B)` | rectángulo de la rejilla en px |
| `t0` | tick en el borde izquierdo |
| `pTop` | pitch en el borde superior (fraccionario) |
| `zx` | px por tick · `rowH` px por semitono |

```
X(t) = L + (t − t0)·zx                 Y(p) = T + (pTop − p + ½)·rowH
ticks visibles  Tv = (R−L)/zx          filas visibles  Rf = (B−T)/rowH
```

### Zoom necesario
Rejilla `1/D` → `g = 4·PPQ/D` ticks (1/16 → 24, 1/32 → 12). FL cuantiza al punto más cercano; con jitter táctil σ≈2 px
hace falta `g·zx/2 ≥ 3σ`; se usa celda mínima `c_min = 24 px`:

```
zx* = c_min / g
```

Con 1900 px de rejilla: 1/16 → zx=1,0 → 4,95 compases visibles; 1/32 → zx=2,0 → 2,47 compases.

### Pinch
Razón `ρ = zx*/zx`. Se parte en pinches de razón ≤ 2 (cada uno se mide por visión). Separación de dedos
`d1 = d0·ρ^(1/κ)`, con `κ` calibrado (`κ = ln ρ_real / ln(d1/d0)`). El tick bajo el centro del pinch se mantiene fijo:

```
tc = t0 + (cx−L)/zx_viejo      →      t0' = tc − (cx−L)/zx_nuevo
```

### Scroll (el contenido sigue al dedo; `η` = eficiencia calibrada)
```
dedo_dx = −Δt·zx/η            dedo_dy = +Δp·rowH/η
```
Cada swipe termina con un tramo estacionario (~90 ms) para anular la inercia (fling).

### Notas
```
Tap   (nota de 1 celda):  (X(start) + cell/2 , Y(pitch)),  hold 45 ms
Drag  (nota > 1 celda):   (X(start) + cell/2 , Y) → (X(end) , Y),  pre-hold 70 + L/0,6 px/ms + post-hold 50
Extender nota cortada:    agarre en X(end_parte) − 6 px → X(end_real)
```
El `+cell/2` pone el toque en el centro de la celda: un error de ±1 px en el borde cambiaría la nota de celda.

### Paginación
1. Página: `t0 = start_primera − m·Tv` (m = 8 %: evita el auto-scroll del borde).
2. Entran las notas con `end ≤ t0 + Tv(1−m)`; las que cruzan se recortan a la rejilla y dejan una *extensión*.
3. Dentro de la página, bandas verticales de `Rf−3` filas; sentido alternado entre páginas (serpiente).
4. **Lazo cerrado:** tras cada paso que mueve la vista se mide la vista real y las coordenadas de las notas se calculan
   *después*, ya re-sincronizadas (el planificador es una secuencia perezosa).

### Visión sin OpenCV
Perfil de luminancia por columnas (y por filas) de la rejilla, filtrado paso-alto. El desplazamiento real es el máximo de la
correlación cruzada normalizada alrededor del valor esperado (refinamiento parabólico sub-píxel); el zoom real, el máximo
sobre una rejilla de razones ±12 % alrededor del esperado. Calibración inicial: 8 toques sobre una captura congelada
(`Calibration.PROMPTS`). Captura con `AccessibilityService.takeScreenshot` (API 30+), sin diálogo de MediaProjection.
En Android 9–10 (API 26–29) ese método no existe: `AweTouchService.screenshot()` recurre a MediaProjection
(`ScreenCapture`/`CaptureService`), autorizada una vez por el usuario. Se mantiene un VirtualDisplay del tamaño exacto de la
pantalla (las coordenadas de la captura coinciden con las de los gestos) y se conserva el último fotograma, porque un
VirtualDisplay solo emite cuando la imagen cambia.

## 2. Concurrencia (AweTouchService)

- Un único consumidor de un `Channel` sin límite ⇒ un solo `dispatchGesture` en vuelo.
- `suspendCancellableCoroutine` convierte el callback en suspensión; `withTimeoutOrNull(dur+3 s)` evita colgar la cola.
- Gestos con apoyo prolongado (`Drag`, `Swipe`): `StrokeDescription(willContinue=true)` + `continueStroke` en despachos
  sucesivos; el dedo permanece apoyado entre ellos.
- `generation` invalida lo encolado al pulsar ■ (`cancelAll`). Pausa y comprobación de que FL está en primer plano.
- Reintentos solo para gestos idempotentes (`Swipe`, `Pinch`); nunca para los que escriben notas.
- Productor con *backpressure*: `runBatch` espera a que termine cada lote antes de pedir el siguiente.

## 3. Presupuesto de tiempo (modelo de costes del simulador)

Tap ≈ 0,12 s · Drag ≈ 0,3–0,5 s · Swipe/Pinch ≈ 0,5–0,9 s. Una canción de 6000–8000 notas por gestos serían decenas
de minutos; la importación de MIDI cuesta segundos. Palancas si se usa la ruta B: bucles repetidos por copiar/pegar,
batería por Drum Sequencer, y MIDI para todo lo demás.

## 4. Resultados del simulador (`pc/planner_sim.py`)

| Escenario | Condiciones | Precisión |
|---|---|---|
| 232 notas, 1/16, notas largas que cruzan páginas | ideal | 100 % |
| ídem | σ=2 px, η=0,97, κ=0,92 **con visión** | 100 % |
| ídem | mismas condiciones **sin visión** | 7 % |
| ídem | celda mínima 8 px (zoom insuficiente) | ≈ 70–85 % |
| 256 notas, arpegios 1/32, 3 octavas | σ=2 px, η=0,97, κ=0,92 con visión | 100 % |
| ídem | sin visión | 3 % |

Conclusiones: (1) el lazo cerrado es imprescindible; (2) `g·zx ≥ 24 px` no es un capricho.
**Límite:** el simulador valida la matemática y la lógica del planificador contra un modelo de pantalla propio.
No valida cómo responde FL Studio Mobile real (snap, scroll, qué hace un arrastre con el lápiz).

## 5. Plan por fases

| Fase | Contenido | Criterio de salida |
|---|---|---|
| 0 | Formato `Note` + metadatos de sección | Interfaz fijada |
| 1 | **Laboratorio en el teléfono:** mecánica de dibujo/scroll/pinch/snap de FL Mobile; calibración; macros de importación y snap | 4 compases a 1/16 y 1/32 con ≥ 99 % de notas correctas (IoU contra lo esperado) |
| 2 | Planificador + visión sobre dispositivo; detección de bucles y copiar/pegar | Sección de 16 compases sin intervención |
| 3 | Corpus + tokenizador REMI (1/32) | Tokenización reversible sin pérdida de rejilla |
| 4 | Preentrenar ~30 M + LoRA de estilo; decodificación con restricciones | Métricas de `ml/README.md` |
| 5 | ONNX INT8 + ONNX Runtime Mobile / DirectML / CoreML | Canción de 3 min generada en el dispositivo |
| 6 | Controlador PC (generación + importación + render) | MIDI→FL→WAV sin intervención |
| 7 | Empaquetado: APK de sideload firmado; PyInstaller/Briefcase + Inno Setup (.exe); `create-dmg` + notarización (.dmg) | Instaladores probados en limpio |
| 8 | Seguridad y QA: kill-switch, tope de gestos por minuto, registro, 20 partituras de regresión | Regresión verde |

## 6. Distribución y permisos

- El uso de `AccessibilityService` para un agente autónomo no encaja en las políticas de Google Play ⇒ APK de instalación manual.
- Android 13+: el usuario debe permitir *ajustes restringidos* antes de activar el servicio.
- Android 9–10: diálogo de MediaProjection (botón 1b) y notificación persistente mientras la captura esté activa; en Android 9
  el `.mid` se guarda como archivo en `Download/AweGPT` (permiso `WRITE_EXTERNAL_STORAGE`, solo hasta API 28) y se comparte con FileProvider.
- macOS: conceder Accesibilidad y Grabación de pantalla a la app para que `pyautogui` funcione.
