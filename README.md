# AweGPT — prototipo 0.1

IA para componer música de *Friday Night Funkin'* (estilo épico/dramático/Pibby) y llevarla a **FL Studio** (PC) y
**FL Studio Mobile** (Android), por importación de MIDI o dibujando con gestos táctiles.

```
AweGPT/
├─ pc/        generador MIDI (mido) + simulador del motor táctil (Python)     ← PROBADO
│  ├─ awegpt_pc.py      3 presets, cambios de BPM, modulación, duelo cromático con pitch-bends, stems
│  ├─ awegpt_tokens.py / awegpt_lm.py   tokenizador y modelo GPT (IA)  ← PROBADO
│  ├─ awegpt_chat.py    chat con personalidad (persona/awe.md)       ← API real sin probar
│  ├─ planner_sim.py    especificación ejecutable del Score-to-Touch Engine
│  └─ ejemplo/          2 canciones de muestra (+ un .mid por instrumento)
├─ android/   app Kotlin: AccessibilityService, planificador, visión, calibración, UI   ← SIN COMPILAR
│  └─ jvm-check/        arnés JVM para probar el planificador sin Android            ← SIN VERIFICAR
├─ ml/        corpus, entrenamiento y evaluación del modelo + checkpoint base     ← PROBADO
├─ tests/     22 tests (generador, tokenizador, modelo, chat)
└─ docs/ARQUITECTURA.md   matemática, concurrencia, plan por fases, resultados del simulador
```

## Qué está verificado y qué no

| Parte | Estado |
|---|---|
| `awegpt_pc.py` | **Ejecutado y con tests.** `--check` ahora también detecta notas del mismo pitch solapadas (bug corregido, ver abajo) |
| Modelo de música (`pc/awegpt_tokens.py`, `pc/awegpt_lm.py`, `ml/`) | **Ejecutado de punta a punta** en CPU: corpus → entrenamiento → checkpoint → generación → MIDI válido. El checkpoint incluido se entrenó solo con datos sintéticos (ver sección 3) |
| Chat con personalidad (`pc/awegpt_chat.py`) | **Probado con un cliente simulado** (flujo de herramientas, persona, seguridad de rutas). **La llamada real a la API de Anthropic no se probó** (no había clave ni acceso) |
| Tests (`tests/`, 22) | Pasan en local. El job de CI que los ejecuta **no se ha corrido en GitHub todavía** |
| `planner_sim.py` | **Ejecutado.** Lazo cerrado 100 % en 2 escenarios; lazo abierto colapsa (3–7 %) |
| Kotlin (`android/`) | **No compilado** (incluidos los arreglos de esta versión): no hay SDK de Android aquí y los repositorios de Gradle estaban bloqueados. Es un port del simulador, pero puede traer errores de compilación |
| Comportamiento real de FL Studio Mobile | **Sin verificar**: qué hace un arrastre con el lápiz, cómo se hace scroll, cómo se cambia el snap. Por eso hay calibración y macros |
| Inyección en FL de escritorio (`--fl`, `--render`) | **Sin probar**: depende de la versión y del atajo de exportación |

## 1 · Generar música (PC) — lo que ya funciona

```bash
pip install -r pc/requirements.txt
python pc/awegpt_pc.py --preset epic  --seed 7  --stems --out salida/epic.mid
python pc/awegpt_pc.py --preset pibby --seed 11 --stems --out salida/pibby.mid
python pc/awegpt_pc.py --check salida/epic.mid          # validar cualquier .mid
python pc/awegpt_pc.py --preset epic --seed 7 --engine neural --stems --out salida/epic_ia.mid   # IA (necesita torch)
```

Presets: `epic` (cinematográfico, modulación +2 en el clímax), `pibby` (corrupto, armonía de tensión, 3 modulaciones),
`rock` (guitarra al frente). `--stems` escribe un `.mid` por instrumento: lo más cómodo para FL Mobile, donde cada
instrumento tiene su propio Piano Roll. No uses `--humanize` si el MIDI alimentará el motor táctil (rompe la rejilla).

`--fl` abre el `.mid` en FL Studio (Windows: requiere `.mid` asociado a FL; macOS: `open -a`), y `--render` exporta WAV.
Ambos dependen de la versión de FL: pruébalos a mano antes de fiarte de ellos.

### Ventana (GUI) y .exe

Doble clic en el `.exe` (o `python pc/awegpt_pc.py --gui`) abre la ventana con tres pestañas: **Componer** (estilo, motor
reglas/IA, semilla, creatividad, stems, carpeta, abrir en FL), **Chat** (pegas tu clave de Anthropic) y **Personalidad**.
Por defecto escribe en `~/AweGPT/salida`. El CI publica tres ejecutables:

| Archivo | Contenido |
|---|---|
| `AweGPT-Windows-x64.exe` | Ventana + reglas + chat. Ligero. **No** lleva la IA neuronal (la pestaña lo avisa) |
| `AweGPT-IA-Windows-x64.exe` | Lo mismo + PyTorch + el modelo: es el que usa la IA neuronal. Pesado y arranca lento |
| `AweGPT-CLI-Windows-x64.exe` | Línea de comandos (`--check`, `--stems`…) |

La ventana se probó aquí en un escritorio virtual (Linux, motor de reglas). **Los .exe no se han construido ni abierto en
Windows**; revisa el primer build de CI.

## 2 · FL Studio Mobile (Android)

### Ruta A — importar el MIDI (recomendada)
1. Copia los stems al teléfono (o usa el botón *3 · Guardar MIDI en Descargas/AweGPT* de la app).
2. En FL Mobile importa cada `.mid` por su menú de archivos y asigna el instrumento a cada carril
   (batería → Drum Sequencer/DirectWave; guitarra, bajo, cuerdas, piano; voces → tus soundfonts cromáticos).
3. La app puede automatizar la navegación: *6 · Grabar macro 'import'* y *8 · Abrir FL + reproducir macro*.

### Ruta B — dibujar con gestos
1. Compila e instala el APK (abajo) y activa el servicio en *Ajustes → Accesibilidad*.
   En Android 13+ primero: *Info de la app → ⋮ → Permitir ajustes restringidos*.
   **En Android 9–10** pulsa además *1b · Permitir captura de pantalla* y acepta el diálogo del sistema (ver abajo).
2. En FL abre el Piano Roll del instrumento, desplázalo al inicio (compás 1) y pulsa *5 · Calibrar*:
   8 toques sobre una captura congelada (rejilla, dos teclas DO, dos líneas de compás, regla y teclas).
   El pitch del DO marcado se introduce en la app (en FL, C5 = 60).
3. Graba una macro de snap por cada rejilla que vayas a usar (*7*: 24 = 1/16, 12 = 1/32). El planificador asume que el
   snap de FL coincide con la rejilla de la sección y que un toque crea una nota de esa longitud: **verifícalo**.
4. *2 · Elegir MIDI*, *4 · Elegir carril* y *9 · DIBUJAR*. Dispones de 5 s para ir a FL. La barra flotante
   (■ detener · ⏸ pausa) siempre está encima.

Si en tu build el scroll no se hace arrastrando la regla/teclas (p. ej. se usa pan de dos dedos), ajusta `hScrollY` /
`vScrollX` en `Calibration.build` y/o `Planner.scrollH/scrollV`.

### Compilar el APK
Abre la carpeta `android/` en Android Studio (genera el wrapper de Gradle). `minSdk 26` (Android 8+), con soporte explícito
de **Android 9**. El APK es de instalación manual (Google Play no admite este uso del `AccessibilityService`). Las
versiones de AGP/Kotlin son de referencia: súbelas si Android Studio lo sugiere.

### Android 9 y 10: qué cambia
Dos cosas que en Android 11+ vienen de serie no existen antes, y la app tiene un respaldo para cada una:

| Función | Android 11+ | Android 9–10 |
|---|---|---|
| Captura de pantalla (calibrar, grabar macros, lazo cerrado) | `AccessibilityService.takeScreenshot` | MediaProjection (`ScreenCapture.kt`): botón **1b** y diálogo del sistema; queda una notificación mientras esté activa |
| Guardar el `.mid` en `Descargas/AweGPT` | MediaStore, sin permisos | Archivo real + permiso de almacenamiento (se pide al guardar) + FileProvider para abrirlo en FL |

Notas: el permiso de captura es de un solo uso por proyección; si el sistema cierra la app o el servicio, vuelve a pulsar
*1b*. Sin captura, calibrar y grabar macros no funcionan y el dibujado pasa a lazo abierto (poco fiable, ver
`docs/ARQUITECTURA.md`). **Esta compatibilidad no se ha compilado ni probado en un teléfono con Android 9**: revisa el
primer build de CI y prueba *1b → 5 · Calibrar* y *3 · Guardar MIDI*.

Para probar solo la lógica pura en el PC (necesita acceso a Maven Central/Gradle Plugin Portal):
`cd android/jvm-check && gradle run --args="../../pc/ejemplo/awegpt_epic_stems/awegpt_epic_Piano.mid"`.

### Componer con IA en el móvil

El botón **«0 · COMPONER con IA en el móvil»** de la app elige un estilo, ejecuta el modelo en el teléfono
(ONNX Runtime; `assets/awe_prefill.onnx` + `awe_step.onnx`, 9,7 MB) y genera el `.mid` completo. Lo carga en la app
(puedes dibujar un carril con gestos, paso 9), lo guarda en `Descargas/AweGPT` y lo abre en FL Studio Mobile con un
`ACTION_VIEW` (si FL no lo acepta, sale el selector de Android; si tampoco, impórtalo a mano desde esa carpeta).
Port Kotlin de `awegpt_tokens.py`/`awegpt_lm.py` en `android/.../ai/`. Tras reentrenar:
`python ml/export_onnx.py --model ml/checkpoints/awe.pt --out android/app/src/main/assets`.
**Sin compilar ni probar en un teléfono.** Lo que sí está verificado: el ONNX coincide con PyTorch (|Δlogit| ≈ 5e-6),
y `tests/test_android_port.py` falla si las constantes/presets del Kotlin se desincronizan del Python o si los
`.onnx` quedan desactualizados. No sé cuánto tarda una canción en tu móvil ni si FL Mobile acepta el `ACTION_VIEW`.

## 3 · La IA de AweGPT

**Música (`--engine neural`).** Un GPT de 1,06 M de parámetros escribe las notas de cada compás; las reglas solo
fijan la forma (secciones, BPM, tonalidad, acordes). Se decodifica con restricciones de gramática, registro y escala.
Detalle, entrenamiento y evaluación en [`ml/README.md`](ml/README.md).

- Checkpoint incluido (`ml/checkpoints/awe_base.pt`, 4,3 MB): 500 pasos en CPU, pérdida de validación 0,52. Genera
  canciones válidas (6/6 sin notas colgadas ni solapes; 100 % de notas en escala con restricciones, 98,8 % sin ellas).
- **Honestidad:** se entrenó solo con canciones del generador por reglas, así que su estilo es el de las reglas y es
  más ralo (≈1700 notas en `epic` frente a ≈3500). Su distribución rítmica aún se aleja de la de referencia
  (KL de posiciones 1,86): le falta entrenamiento. **La personalidad de Awe sale de tus MIDIs:**
  `python ml/train_awe.py --init ml/checkpoints/awe_base.pt --midi TU_CARPETA --steps 800 --lr 3e-4`.
  No incluyo obras con copyright; usa material que tengas derecho a usar.

**Chat con personalidad (`pc/awegpt_chat.py`).** Un LLM con el carácter definido en `pc/persona/awe.md` (editable) que,
al pedirle una canción, llama al generador y te devuelve archivos reales. Es un asistente de IA inspirado en el estilo
musical del proyecto; **no se hace pasar por Awe** ni inventa su biografía. Esa persona la redacté solo con lo que el
repo documenta del estilo: añade tú los rasgos reales que quieras.

```bash
pip install -r pc/requirements-ai.txt && export ANTHROPIC_API_KEY=...
python pc/awegpt_chat.py
```

Pendiente: inferencia en el teléfono (ONNX/INT8, fase 5); hoy el modelo corre en el PC.

## Bugs corregidos en esta versión

- **Notas del mismo pitch solapadas** (28 en `epic`): el note_off de la primera cortaba la segunda; el parser de Android
  perdía una nota y dejaba otra de 6 ticks. `Lane.normalize()` lo impide y `--check` lo detecta.
- **Scoops de voz que se pisaban** en el clímax (el pitch-bend es por canal): ahora la armonía comparte una sola curva.
- **`--humanize`** movía los note_on pero no los note_off (y tenía código muerto): ahora conserva la duración.
- **`--render` sin `--fl`** pulsaba Ctrl+R/Enter en la ventana activa: ahora se rechaza. `pyautogui` ausente da un error claro.
- **Parser MIDI de Android** (`MidiParser.kt`): cola FIFO por pitch y cierre de notas sin note_off. Además: el bitmap de
  hardware de las capturas no se liberaba, y la cola esperaba a FL en silencio (ahora avisa). *Sin compilar.*
- **CI:** los tests Python corren antes de construir APK y EXE. El esqueleto de MidiTok (nunca ejecutado) pasó a `ml/legacy_miditok/`.
- Ejemplos de `pc/ejemplo/` regenerados con el generador corregido.

## 4 · Siguiente paso recomendado

Fase 1 sobre **un solo compás**: instala el APK, calibra, y mide si un toque crea nota de la longitud del snap, qué hace un
arrastre con el lápiz y cómo se hace scroll. Con esos tres datos se ajusta el resto.
