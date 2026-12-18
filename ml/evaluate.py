#!/usr/bin/env python3
"""
evaluate.py - criterios de ml/README.md ANTES de dar por bueno un checkpoint, medidos de verdad.

    python ml/evaluate.py --model ml/checkpoints/awe_base.pt
    python ml/evaluate.py --model ml/checkpoints/awe.pt --ref-midi data/awe_style --songs 6

Mide, sobre canciones generadas por el modelo (presets epic/pibby/rock, semillas distintas):
  1. validez del MIDI (sin notas colgadas ni solapes del mismo pitch);
  2. % de notas melódicas dentro de la escala/acorde, con restricciones y SIN ellas (--free): dice cuánto
     necesita el modelo la máscara;
  3. KL de la distribución de clases de altura (relativa a la tónica) y de posiciones rítmicas por instrumento
     frente al corpus de referencia;
  4. plagio: % de compases cuyos eventos son idénticos a un compás del corpus de referencia. Con --ref-midi
     (tu corpus real) el objetivo es < 5 %. Frente al corpus sintético ES alto y esperado: las reglas repiten
     patrones a propósito (batería, guitarra), no es plagio de nadie.
"""
import argparse
import contextlib
import io
import math
import os
import sys
import tempfile
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "pc"))
import awe_corpus as C          # noqa: E402
import awegpt_lm as L           # noqa: E402
import awegpt_pc as pc          # noqa: E402
import awegpt_tokens as T       # noqa: E402


def split_bars(toks):
    bars, cur = [], None
    for t in toks:
        if t == T.BAR_T:
            cur = []
            bars.append(cur)
        elif cur is not None and (T.is_pos(t) or T.is_note(t) or T.is_dv(t)):
            cur.append(t)
    return bars


def stats(songs):
    """(hist clases de altura rel. tónica, hist posiciones por instrumento, nº notas melódicas, nº en escala)"""
    pcs, pos, mel, inscale = Counter(), Counter(), 0, 0
    for toks in songs:
        key_pc, ref, major, cur_pos, pend = 0, None, False, 0, None
        for t in toks:
            if T.KEY0 <= t < T.KEY0 + 12:
                key_pc = t - T.KEY0
            elif T.CHORD0 <= t < T.CHORD0 + 24:
                ref, major = T.chord_ref(key_pc, (t - T.CHORD0) % 12), t - T.CHORD0 >= 12
            elif T.is_pos(t):
                cur_pos = t - T.POS0
            elif T.is_note(t) and ref is not None:
                inst, pitch = T.decode_note(t, ref)
                pos[(inst, cur_pos)] += 1
                if inst != T.DRUMS:
                    pcs[(pitch - key_pc) % 12] += 1
                    if inst not in L.CHROMATIC_INSTS:
                        mel += 1
                        chord = {(ref + i) % 12 for i in ((0, 4, 7) if major else (0, 3, 7))}
                        inscale += pitch % 12 in chord or (pitch - key_pc) % 12 in L.MINOR
    return pcs, pos, mel, inscale


def kl(p: Counter, q: Counter, keys):
    sp, sq = sum(p.values()) + len(keys), sum(q.values()) + len(keys)
    return sum(((p[k] + 1) / sp) * math.log(((p[k] + 1) / sp) / ((q[k] + 1) / sq)) for k in keys)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--ref-midi", action="append", default=[], help="corpus real de referencia (para plagio y KL)")
    ap.add_argument("--synthetic", type=int, default=40, help="canciones sintéticas de referencia si no hay --ref-midi")
    ap.add_argument("--songs", type=int, default=3, help="canciones a generar por preset")
    ap.add_argument("--temperature", type=float, default=0.9)
    a = ap.parse_args()

    model, meta = L.load_model(a.model)
    print(f"modelo {a.model}: {model.n_params() / 1e6:.2f} M params · val_loss {meta.get('val_loss')} · "
          f"{meta.get('trained_on')}")
    ref = C.build_corpus(a.synthetic if not a.ref_midi else 0, a.ref_midi, seed=999, log=lambda *_: None)
    ref_toks = [t for _, t in ref]
    if not ref_toks:
        sys.exit("sin corpus de referencia (¿--ref-midi sin MIDIs utilizables?)")
    ref_bars = {tuple(b) for toks in ref_toks for b in split_bars(toks)}
    ref_pcs, ref_pos, _, _ = stats(ref_toks)

    for strict in (True, False):
        gen_toks, valid, total = [], 0, 0
        for preset in pc.PRESETS:
            for seed in range(a.songs):
                secs = pc.PRESETS[preset]
                lanes, tempos, _ = L.compose(model, meta, secs, preset, seed=seed, temperature=a.temperature,
                                             strict=strict)
                with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
                    ok = pc.check(pc.write_midi(lanes, tempos, os.path.join(d, "g.mid")))
                valid += ok
                total += 1
                gen_toks.append(T.encode_song(lanes, secs, preset))
        pcs, pos, mel, ins = stats(gen_toks)
        bars = [tuple(b) for toks in gen_toks for b in split_bars(toks)]
        dup = sum(b in ref_bars for b in bars) / max(1, len(bars))
        print(f"\n── {'CON restricciones' if strict else 'SIN restricciones (--free)'} · {total} canciones ──")
        print(f"  MIDI válidos:               {valid}/{total}")
        print(f"  notas en escala/acorde:     {100 * ins / max(1, mel):.1f} %")
        print(f"  KL clases de altura:        {kl(pcs, ref_pcs, range(12)):.4f}")
        print(f"  KL posiciones (por inst.):  {kl(pos, ref_pos, [(i, p) for i in range(T.NI) for p in range(T.POS_N)]):.4f}")
        print(f"  compases idénticos al ref.: {100 * dup:.1f} %"
              f"{'   (objetivo < 5 % con tu corpus real)' if a.ref_midi else '   (corpus sintético: alto es esperable)'}")


if __name__ == "__main__":
    main()
