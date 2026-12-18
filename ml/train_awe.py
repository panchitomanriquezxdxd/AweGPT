#!/usr/bin/env python3
"""
train_awe.py - entrena (o ajusta) el modelo de lenguaje de AweGPT. Probado de punta a punta en CPU.

  # 1) modelo base: gramática + armonía + patrones del generador por reglas (sintético, ~15-25 min en CPU)
  python ml/train_awe.py --synthetic 150 --steps 1500 --out ml/checkpoints/awe_base.pt

  # 2) personalidad: continúa desde el base con TUS MIDIs de estilo Awe (LR menor)
  python ml/train_awe.py --init ml/checkpoints/awe_base.pt --midi data/awe_style --synthetic 30 \
         --steps 800 --lr 3e-4 --out ml/checkpoints/awe.pt

Las ventanas de entrenamiento empiezan en el inicio de la canción (con BOS) o en un BAR, exactamente como
las ventanas de contexto que construye `awegpt_lm.compose` al generar. La pérdida se calcula solo sobre los
eventos (las cabeceras de condicionamiento las pone el planificador, no se predicen).
"""
import argparse
import math
import os
import random
import sys
import time

import torch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "pc"))
import awe_corpus as C          # noqa: E402
import awegpt_lm as L           # noqa: E402
import awegpt_tokens as T       # noqa: E402


def make_batch(songs, weights, ctx, batch, rng):
    xs, ys = [], []
    for _ in range(batch):
        toks = rng.choices(songs, weights)[0]
        bars = [i for i, t in enumerate(toks) if t == T.BAR_T]
        start = 0 if (rng.random() < .25 or not bars) else rng.choice(bars)
        w = toks[start:start + ctx + 1]
        x, y = w[:-1], w[1:]
        y = [-100 if T.SEC0 <= t < T.POS0 else t for t in y]       # cabeceras: no se predicen
        xs.append(x + [T.PAD] * (ctx - len(x)))
        ys.append(y + [-100] * (ctx - len(y)))
    return torch.tensor(xs), torch.tensor(ys)


@torch.no_grad()
def evaluate(model, songs, weights, ctx, n=24, seed=123):
    model.eval()
    rng, tot = random.Random(seed), 0.0
    for _ in range(n // 8):
        x, y = make_batch(songs, weights, ctx, 8, rng)
        tot += model(x, y)[1].item()
    model.train()
    return tot / (n // 8)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--synthetic", type=int, default=150, help="canciones del generador por reglas")
    ap.add_argument("--midi", action="append", default=[], help="carpeta con MIDIs de estilo (repetible)")
    ap.add_argument("--init", default=None, help="checkpoint desde el que continuar (ajuste de estilo)")
    ap.add_argument("--out", default=os.path.join(HERE, "checkpoints", "awe_base.pt"))
    ap.add_argument("--steps", type=int, default=1500)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--ctx", type=int, default=1024)
    ap.add_argument("--d", type=int, default=128)
    ap.add_argument("--layers", type=int, default=4)
    ap.add_argument("--heads", type=int, default=4)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--midi-weight", type=float, default=4.0, help="cuánto pesa un MIDI tuyo frente a uno sintético")
    a = ap.parse_args()

    torch.manual_seed(a.seed)
    rng = random.Random(a.seed)
    torch.set_num_threads(os.cpu_count() or 1)

    data = C.build_corpus(a.synthetic, a.midi, seed=a.seed)
    if not data:
        sys.exit("corpus vacío")
    rng.shuffle(data)
    n_val = max(1, len(data) // 20)
    val, train = data[:n_val], data[n_val:]
    tr_songs, tr_w = [t for _, t in train], [(a.midi_weight if s == "midi" else 1.0) * len(t) for s, t in train]
    va_songs, va_w = [t for _, t in val], [float(len(t)) for _, t in val]
    stats = C.corpus_stats([t for _, t in data])

    if a.init:
        model, old_meta = L.load_model(a.init)
        model.train()
        for k in ("ranges", "drum_pitches"):                     # unir el registro visto antes con el nuevo
            if k == "ranges":
                stats[k] = {i: (min(stats[k].get(i, (127, 0))[0], old_meta.get(k, {}).get(i, (127, 0))[0]),
                                max(stats[k].get(i, (0, 0))[1], old_meta.get(k, {}).get(i, (0, 0))[1]))
                            for i in set(stats[k]) | set(old_meta.get(k, {}))}
            else:
                stats[k] = sorted(set(stats[k]) | set(old_meta.get(k, [])))
    else:
        model = L.AweLM(L.LMConfig(d=a.d, layers=a.layers, heads=a.heads, ctx=a.ctx))
    ctx = model.c.ctx
    print(f"modelo: {model.n_params() / 1e6:.2f} M parámetros · ctx {ctx} · train {len(train)} / val {len(val)} canciones")

    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, betas=(0.9, 0.95), weight_decay=0.05)
    warm = max(1, a.steps // 30)
    lr_at = lambda s: a.lr * (s + 1) / warm if s < warm else a.lr * (0.1 + 0.9 * 0.5 * (1 + math.cos(
        math.pi * (s - warm) / max(1, a.steps - warm))))

    t0, ema, best = time.time(), None, float("inf")
    def save(v, done):
        meta = dict(stats, val_loss=float(v), steps=done, params=model.n_params(),
                    n_songs=len(data), n_midi=sum(1 for s, _ in data if s == "midi"),
                    n_synthetic=sum(1 for s, _ in data if s == "synthetic"), vocab=T.VOCAB,
                    minutes=round((time.time() - t0) / 60, 1),
                    trained_on=("sintético (generador por reglas)" if not a.midi else "sintético + MIDIs del usuario")
                    + (" + continuación de " + os.path.basename(a.init) if a.init else ""))
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        L.save_model(model, a.out, meta)

    model.train()
    for step in range(a.steps):
        for g in opt.param_groups:
            g["lr"] = lr_at(step)
        x, y = make_batch(tr_songs, tr_w, ctx, a.batch, rng)
        loss = model(x, y)[1]
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        ema = loss.item() if ema is None else .95 * ema + .05 * loss.item()
        if (step + 1) % 25 == 0:
            print(f"paso {step + 1:5d}/{a.steps}  loss {ema:.4f}  lr {lr_at(step):.2e}  "
                  f"{(time.time() - t0) / (step + 1):.2f} s/paso", flush=True)
        if (step + 1) % 250 == 0 or step + 1 == a.steps:
            v = evaluate(model, va_songs, va_w, ctx)
            print(f"   validación: loss {v:.4f}", flush=True)
            best = min(best, v)
            save(v, step + 1)                      # checkpoint parcial: sobrevive a que el proceso muera

    print("guardado:", a.out, f"({os.path.getsize(a.out) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
