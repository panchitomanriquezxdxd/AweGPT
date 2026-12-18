# Modelo de música de AweGPT (`ml/`)

Un GPT pequeño (≈1 M de parámetros, PyTorch) que escribe las **notas** de cada compás de una canción de FNF.
Todo este pipeline está **ejecutado de punta a punta** (corpus → entrenamiento → checkpoint → generación → MIDI).

```
planificador de forma (reglas)           modelo de lenguaje (este directorio)
 secciones, BPM, tonalidad, acordes ───► cabecera por compás ─► GPT ─► eventos (POS · NOTE · DV)
                                                                          │ decodificación con restricciones
                                              pc/awegpt_tokens.py ◄───────┘ (escala, registro, gramática)
                                                    │
                                          Lanes ► .mid / stems  (+ scoops de voz)
```

| Archivo | Qué hace |
|---|---|
| `../pc/awegpt_tokens.py` | Vocabulario (1091 tokens) y codificador/decodificador. También tokeniza **MIDIs ajenos** (infiere tónica, acordes y secciones) |
| `../pc/awegpt_lm.py` | El modelo (caché KV), máscaras de tonalidad/registro y la generación compás a compás |
| `awe_corpus.py` | Corpus: canciones sintéticas del generador por reglas (estructura/tonalidad/progresión/tempo aleatorios) + tus MIDIs |
| `train_awe.py` | Entrenamiento y ajuste de estilo (`--init` + `--midi`) |
| `evaluate.py` | Los criterios de evaluación de abajo, medidos |
| `legacy_miditok/` | Esqueleto anterior basado en MidiTok (nunca se ejecutó). Se conserva solo como referencia |

## Uso

```bash
pip install -r pc/requirements.txt -r pc/requirements-ai.txt

# 1) modelo base (ya hay uno en ml/checkpoints/awe_base.pt; esto lo recrea, ~40 min en 2 CPU)
python ml/train_awe.py --synthetic 120 --steps 900 --batch 6 --out ml/checkpoints/awe_base.pt

# 2) PERSONALIDAD: continúa desde el base con tus MIDIs de estilo Awe (cada carpeta con .mid/.midi)
python ml/train_awe.py --init ml/checkpoints/awe_base.pt --midi data/awe_style --synthetic 30 \
       --steps 800 --lr 3e-4 --out ml/checkpoints/awe.pt

# 3) evaluar y generar
python ml/evaluate.py --model ml/checkpoints/awe.pt --ref-midi data/awe_style
python pc/awegpt_pc.py --engine neural --model ml/checkpoints/awe.pt --preset epic --seed 7 --stems --out salida/epic.mid
```

## Qué es y qué NO es el checkpoint incluido

`awe_base.pt` se entrenó **solo con canciones sintéticas del generador por reglas**. Aprendió la gramática de eventos,
la armonía (progresiones i–VI–III–VII, i–♭II–VI–V…), los patrones por instrumento y cómo cambian con la intensidad,
el tempo y la sección. Es una IA real (generaliza a estructuras y tonalidades que no vio y muestrea con creatividad
ajustable), pero **su estilo es el de las reglas**, no el de un compositor concreto.
**La "personalidad de Awe" la aportan los MIDIs que le des en el paso 2.** Este repo no incluye ni debe incluir
obras con copyright: usa transcripciones propias o material que tengas derecho a usar.

## Decisiones de diseño

- **Arquitectura híbrida.** Las reglas deciden la forma (secciones, BPM, tonalidad, acorde de cada compás); el modelo
  escribe las notas condicionado por esa cabecera (`SEC`, `INT`, `KEY`, `BPM`, `MOOD`, `CHORD`) y por los compases anteriores.
- **Pitch relativo a la raíz del acorde** (batería en GM absoluto): la armonía se aprende una vez para cualquier tonalidad.
- **Rejilla 1/32** (12 ticks a PPQ 96) y duración+velocidad fundidas en un token: ≈140–180 tokens por compás, ~6 compases de contexto.
- **Decodificación con restricciones** (`awegpt_lm.generate_bar`): gramática (POS creciente, NOTE→DV, notas ascendentes
  dentro de una POS), registro por instrumento visto en el corpus y, en los instrumentos melódicos, escala menor de la
  tónica ∪ acorde del compás. Las voces del duelo quedan exentas (cromatismo). `--free` quita la máscara de escala.
- **Pitch-bends:** no se tokenizan; las notas largas de voz reciben su *scoop* al decodificar, como en el generador.
- **Solo 4/4.** Los MIDIs en otro compás se descartan al tokenizar.

## Evaluación (`evaluate.py`)

1. Validez del MIDI (sin notas colgadas ni solapes del mismo pitch).
2. % de notas melódicas en escala/acorde, con y sin restricciones.
3. KL de clases de altura (relativas a la tónica) y de posiciones rítmicas por instrumento frente al corpus.
4. **Plagio:** % de compases idénticos a uno del corpus de referencia. Con tu corpus real, objetivo < 5 %.
   Frente al corpus sintético es alto a propósito (las reglas repiten patrones).
5. Escucha ciega de muestras contra material humano: **esto no se puede automatizar**; hazlo tú antes de dar por bueno un checkpoint.

## Limitaciones conocidas

- Con corpus propio pequeño, ajusta pocos pasos y vigila el plagio: un modelo de 1 M de parámetros memoriza rápido.
- La inferencia en el teléfono (ONNX/INT8, fase 5) **no está hecha**: el modelo corre en el PC (`--engine neural`).
- La tonalidad/acordes de MIDIs ajenos se **estiman** (plantillas de tríadas); en música con acordes de 7ª o modal pueden fallar.
