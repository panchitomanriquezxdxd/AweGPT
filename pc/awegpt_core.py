"""awegpt_core.py - lógica compartida por la interfaz gráfica (awegpt_gui.py) y el chat (awegpt_chat.py)."""
import contextlib
import io
import os
import random
import sys

import awegpt_pc as pc


def resource(*parts):
    """Ruta a un recurso empaquetado: dentro del .exe (PyInstaller) o en el repo."""
    base = getattr(sys, "_MEIPASS", None)
    return os.path.join(base, *parts) if base else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", *parts)


def neural_available(ckpt):
    """(ok, motivo). El .exe ligero no lleva PyTorch; el repo necesita `pip install torch`."""
    try:
        import torch  # noqa: F401
    except ImportError:
        return False, "esta versión no incluye PyTorch (usa AweGPT-IA o `pip install torch`)"
    if not os.path.exists(ckpt):
        return False, f"no hay checkpoint en {ckpt}"
    return True, ""


def quiet_check(path):
    with contextlib.redirect_stdout(io.StringIO()):
        return pc.check(path)


def compose_files(preset, out_dir, engine="rules", seed=None, temperature=0.9, strict=True, stems=True,
                  ckpt=None, progress=None):
    """Genera la canción y escribe .mid (+ stems). Devuelve un dict con lo que pasó de verdad."""
    ckpt = ckpt or pc.DEFAULT_MODEL
    seed = int(seed) if seed not in (None, "") else random.randrange(1, 10_000)
    note = None
    if engine == "neural":
        ok, why = neural_available(ckpt)
        if not ok:
            engine, note = "rules", f"se usó el generador por reglas: {why}"
    if engine == "neural":
        lanes, tempos, total = pc.neural_build(preset, ckpt, seed, float(temperature), 40, strict, progress=progress)
    else:
        lanes, tempos, total = pc.build(pc.PRESETS[preset], seed)
    name = f"{preset}_{engine}_{seed}"
    os.makedirs(out_dir, exist_ok=True)
    path = pc.write_midi(lanes, tempos, os.path.join(out_dir, name + ".mid"))
    files = [path]
    if stems:
        files += pc.write_stems(lanes, tempos, os.path.join(out_dir, name + "_stems"), name)
    res = dict(engine=engine, preset=preset, seed=seed, bars=round(total / pc.BAR),
               notes=sum(l.nnotes for l in lanes.values()), bpm_changes=[b for _, b in tempos],
               valid=quiet_check(path), files=files, folder=os.path.abspath(out_dir), path=path)
    if note:
        res["aviso"] = note
    return res
