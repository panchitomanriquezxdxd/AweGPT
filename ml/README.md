# Entrenamiento del modelo (Fases 3–5) — esqueleto sin probar

| Paso | Comando |
|---|---|
| Tokenizador | `python tokenize_midi.py --data data/midi --out runs/tok --vocab-size 2000` |
| Preentrenar | `python train_gpt.py --tok runs/tok --data data/pretrain --out runs/base --epochs 5` |
| Ajuste de estilo (LoRA) | `python train_gpt.py --tok runs/tok --data data/awe_style --out runs/awe --init runs/base --lora --epochs 8 --lr 2e-4` |
| Exportar a ONNX con KV-cache | `optimum-cli export onnx --model runs/awe --task text-generation-with-past onnx/` |
| Cuantizar INT8 | ver abajo |

```python
from onnxruntime.quantization import quantize_dynamic, QuantType
quantize_dynamic("onnx/decoder_model_merged.onnx", "onnx/awe_int8.onnx", weight_type=QuantType.QInt8)
```

## Decisiones de diseño

- **Arquitectura híbrida.** El planificador de forma (secciones, BPM, modulaciones; ver `SONG` en `pc/awegpt_pc.py`)
  decide la estructura. El LM rellena cada sección condicionado por tokens `<INTRO> … <CLIMAX>`, `<MOOD:*>`, `<KEY+n>`.
- **Decodificación con restricciones.** Enmascarar tokens de pitch fuera de la escala/acorde activo garantiza tonalidad
  aunque el modelo sea pequeño.
- **Resolución 1/32** en los primeros 4 tiempos de cada compás para representar arpegios rápidos.
- **Tamaño objetivo:** ~30 M parámetros → ~30–50 MB en INT8, apto para ONNX Runtime Mobile.
  Las cifras de velocidad en móvil (decenas de tokens/s en CPU de gama media) son estimaciones: mídelas en tu dispositivo.

## Evaluación (antes de dar por bueno un checkpoint)

1. KL del histograma de clases de altura frente al corpus de estilo.
2. Consistencia de tonalidad por sección.
3. Consistencia rítmica del groove (histograma de posiciones dentro del compás).
4. **Plagio:** fracción de compases idénticos a cualquier obra del corpus < 5 %.
5. Escucha ciega de 20 muestras contra material humano.

## Datos

Usa corpus de licencia clara para preentrenar. Para el ajuste de estilo, transcribe o reúne MIDIs de FNF
respetando sus licencias, y úsalos para captar estilo, no para reproducir obras concretas.
