# AweGPT — prototipo 0.1

IA para componer música de *Friday Night Funkin'* (estilo épico/dramático/Pibby) y llevarla a **FL Studio** (PC) y
**FL Studio Mobile** (Android), por importación de MIDI o dibujando con gestos táctiles.

```
AweGPT/
├─ pc/        generador MIDI (mido) + simulador del motor táctil (Python)     ← PROBADO
│  ├─ awegpt_pc.py      3 presets, cambios de BPM, modulación, duelo cromático con pitch-bends, stems
│  ├─ planner_sim.py    especificación ejecutable del Score-to-Touch Engine
│  └─ ejemplo/          2 canciones de muestra (+ un .mid por instrumento)
├─ android/   app Kotlin: AccessibilityService, planificador, visión, calibración, UI   ← SIN COMPILAR
│  └─ jvm-check/        arnés JVM para probar el planificador sin Android            ← SIN VERIFICAR
├─ ml/        tokenizador, entrenamiento y exportación ONNX (esqueleto)              ← SIN PROBAR
└─ docs/ARQUITECTURA.md   matemática, concurrencia, plan por fases, resultados del simulador
```

## Qué está verificado y qué no

| Parte | Estado |
|---|---|
| `awegpt_pc.py` | **Ejecutado.** Valida con `--check`: 6 cambios de BPM, ~3500 notas, sin notas colgadas, pitch-bends presentes |
| `planner_sim.py` | **Ejecutado.** Lazo cerrado 100 % en 2 escenarios; lazo abierto colapsa (3–7 %) |
| Kotlin (`android/`) | **No compilado**: no hay SDK de Android aquí y los repositorios de Gradle estaban bloqueados. Es un port del simulador, pero puede traer errores de compilación |
| Comportamiento real de FL Studio Mobile | **Sin verificar**: qué hace un arrastre con el lápiz, cómo se hace scroll, cómo se cambia el snap. Por eso hay calibración y macros |
| Inyección en FL de escritorio (`--fl`, `--render`) | **Sin probar**: depende de la versión y del atajo de exportación |
| `ml/` | **Sin probar** (la API de MidiTok cambia entre versiones) |

## 1 · Generar música (PC) — lo que ya funciona

```bash
pip install -r pc/requirements.txt
python pc/awegpt_pc.py --preset epic  --seed 7  --stems --out salida/epic.mid
python pc/awegpt_pc.py --preset pibby --seed 11 --stems --out salida/pibby.mid
python pc/awegpt_pc.py --check salida/epic.mid          # validar cualquier .mid
```

Presets: `epic` (cinematográfico, modulación +2 en el clímax), `pibby` (corrupto, armonía de tensión, 3 modulaciones),
`rock` (guitarra al frente). `--stems` escribe un `.mid` por instrumento: lo más cómodo para FL Mobile, donde cada
instrumento tiene su propio Piano Roll. No uses `--humanize` si el MIDI alimentará el motor táctil (rompe la rejilla).

`--fl` abre el `.mid` en FL Studio (Windows: requiere `.mid` asociado a FL; macOS: `open -a`), y `--render` exporta WAV.
Ambos dependen de la versión de FL: pruébalos a mano antes de fiarte de ellos.

## 2 · FL Studio Mobile (Android)

### Ruta A — importar el MIDI (recomendada)
1. Copia los stems al teléfono (o usa el botón *3 · Guardar MIDI en Descargas/AweGPT* de la app).
2. En FL Mobile importa cada `.mid` por su menú de archivos y asigna el instrumento a cada carril
   (batería → Drum Sequencer/DirectWave; guitarra, bajo, cuerdas, piano; voces → tus soundfonts cromáticos).
3. La app puede automatizar la navegación: *6 · Grabar macro 'import'* y *8 · Abrir FL + reproducir macro*.

### Ruta B — dibujar con gestos
1. Compila e instala el APK (abajo) y activa el servicio en *Ajustes → Accesibilidad*.
   En Android 13+ primero: *Info de la app → ⋮ → Permitir ajustes restringidos*.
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
Abre la carpeta `android/` en Android Studio (genera el wrapper de Gradle). `minSdk 26`; la captura de pantalla para el lazo
cerrado exige Android 11+ (API 30). El APK es de instalación manual (Google Play no admite este uso del
`AccessibilityService`). Las versiones de AGP/Kotlin son de referencia: súbelas si Android Studio lo sugiere.

Para probar solo la lógica pura en el PC (necesita acceso a Maven Central/Gradle Plugin Portal):
`cd android/jvm-check && gradle run --args="../../pc/ejemplo/awegpt_epic_stems/awegpt_epic_Piano.mid"`.

## 3 · Lo que falta para que "AweGPT" componga por sí sola

El generador actual es **por reglas** (forma, armonía y patrones definidos en Python). El modelo de IA está en `ml/`
(Fases 3–5 de `docs/ARQUITECTURA.md`): corpus, tokenizador, entrenamiento, ONNX INT8 y su integración en la app.
Hasta entonces la app Android importa/dibuja el MIDI que le des (p. ej. el generado en el PC).

## 4 · Siguiente paso recomendado

Fase 1 sobre **un solo compás**: instala el APK, calibra, y mide si un toque crea nota de la longitud del snap, qué hace un
arrastre con el lápiz y cómo se hace scroll. Con esos tres datos se ajusta el resto.
