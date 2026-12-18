#!/usr/bin/env python3
"""
awe_corpus.py - construye el corpus de entrenamiento como listas de tokens (ver pc/awegpt_tokens.py).

Dos fuentes:
  * SINTÉTICA: canciones del generador por reglas (pc/awegpt_pc.py) con estructura, tonalidad, progresión,
    intensidad y tempo aleatorios. Sirve para arrancar un modelo que ya domina la gramática, la armonía y
    los patrones de FNF épico/Pibby/rock del repo. Un modelo entrenado SOLO con esto imita las reglas.
  * TUS MIDIs (--midi DIR): lo que de verdad aporta "personalidad". Pon aquí transcripciones/MIDIs de
    estilo Awe que tengas derecho a usar; el modelo aprende estilo (armonía, ritmo, forma), no obras:
    evalúa con ml/evaluate.py --ref-midi para vigilar el plagio.
"""
import hashlib
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pc"))
import awegpt_pc as pc          # noqa: E402
import awegpt_tokens as T       # noqa: E402

EXTRA_PROGS = [
    [(0, "m"), (5, "m"), (10, "M"), (3, "M")],      # i - iv - VII - III
    [(0, "m"), (3, "M"), (10, "M"), (5, "m")],      # i - III - VII - iv
    [(0, "m"), (8, "M"), (10, "M"), (7, "M")],      # i - VI - VII - V
]
PROGS = [pc.PROG_MINOR, pc.PROG_DARK, pc.PROG_ROCK] + EXTRA_PROGS
MID_NAMES = ["build", "duelo", "verse", "chorus", "corrupt-a", "corrupt-b", "break", "collapse"]
INTEN = {"intro": (.10, .30), "build": (.35, .55), "main": (.60, .85), "break": (.20, .35),
         "climax": (.90, 1.0), "outro": (.05, .20)}


def random_sections(rng: random.Random):
    mood = rng.choice(["epic", "pibby", "rock"])
    names = ["intro"] + [rng.choice(MID_NAMES) for _ in range(rng.randint(2, 4))] + \
            [rng.choice(["climax", "finale", "chorus2"]), "outro"]
    base_key, prog = rng.randint(43, 51), rng.choice(PROGS)
    secs, shift = [], 0
    for n in names:
        role = T.ROLES[T.role_of(n)]
        lo, hi = INTEN.get(role, INTEN["main"])
        inten = round(rng.uniform(lo, hi), 2)
        if role in ("climax",) and rng.random() < .6:
            shift = rng.choice((2, 3))                           # modulación en el clímax
        if rng.random() < .3:
            prog = rng.choice(PROGS)
        bpm = int(max(66, min(185, 66 + inten * 105 + rng.uniform(-10, 10))))
        secs.append(pc.Section(n, rng.choice((4, 8, 8, 12, 16)), bpm, base_key + shift, prog, inten))
    return secs, mood


def synthetic_song(rng: random.Random):
    secs, mood = random_sections(rng)
    lanes, _, _ = pc.build(secs, seed=rng.randrange(2 ** 31))
    return T.encode_song(lanes, secs, mood)


def corpus_stats(songs):
    """Registro absoluto por instrumento y pitches de batería vistos (para las restricciones al generar)."""
    lo, hi, drums = {}, {}, set()
    for toks in songs:
        ref, key_pc = None, 0
        for tk in toks:
            if T.KEY0 <= tk < T.KEY0 + 12:
                key_pc = tk - T.KEY0
            elif T.CHORD0 <= tk < T.CHORD0 + 24:
                ref = T.chord_ref(key_pc, (tk - T.CHORD0) % 12)
            elif T.is_note(tk) and ref is not None:
                inst, pitch = T.decode_note(tk, ref)
                if inst == T.DRUMS:
                    drums.add(pitch)
                else:
                    lo[inst] = min(lo.get(inst, 127), pitch)
                    hi[inst] = max(hi.get(inst, 0), pitch)
    return {"ranges": {i: (lo[i], hi[i]) for i in lo}, "drum_pitches": sorted(drums)}


def build_corpus(n_synth: int, midi_dirs=(), seed=0, log=print):
    rng = random.Random(seed)
    songs, seen = [], set()

    def add(toks, src):
        h = hashlib.md5(bytes(t % 256 for t in toks)).hexdigest() + str(len(toks))
        if toks and h not in seen:
            seen.add(h)
            songs.append((src, toks))

    for _ in range(n_synth):
        add(synthetic_song(rng), "synthetic")
    files = T.find_midis(*midi_dirs) if midi_dirs else []
    used = 0
    for f in files:
        toks = T.midi_to_tokens(f)
        if toks:
            add(toks, "midi")
            used += 1
    log(f"corpus: {n_synth} sintéticas + {used}/{len(files)} MIDIs utilizables "
        f"-> {len(songs)} canciones, {sum(len(t) for _, t in songs):,} tokens")
    return songs
