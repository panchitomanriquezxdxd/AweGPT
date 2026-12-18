#!/usr/bin/env python3
"""
awegpt_tokens.py - vocabulario y (de)codificador de eventos para el modelo de lenguaje de AweGPT.

Sustituye al esqueleto de MidiTok (ml/legacy_miditok): es autocontenido, solo depende de `mido`, y lo
que el modelo ve es exactamente lo que el generador sabe escribir (7 instrumentos, rejilla 1/32, 4/4).

Una canción es una secuencia de COMPASES. Cada compás empieza con una cabecera de condicionamiento
(que el planificador de forma pone y el modelo NO predice) y sigue con los eventos que el modelo genera:

    BAR SEC_r INT_i KEY_k BPM_b MOOD_m CHORD_c      <- cabecera (7 tokens)
    POS_p  NOTE_(inst,rel) DV_(dur,vel)  NOTE DV ...  POS_p' ...   <- eventos, POS estrictamente creciente

  * POS: posición en el compás, 0..31 (rejilla de 1/32 = 12 ticks a PPQ 96).
  * NOTE: instrumento + pitch RELATIVO a la raíz del acorde del compás (batería: pitch GM absoluto).
          Relativo => la armonía se aprende una vez y sirve para cualquier tonalidad.
  * DV: duración (en 1/32, cubos 1..48) y velocidad (8 niveles) fundidas en un solo token.
  * Dentro de una misma POS las notas van en orden creciente de token (forma canónica, sin duplicados).

Los pitch-bends no se tokenizan: las notas largas de las voces se "renderizan" con scoop al decodificar
(`tokens_to_lanes`), igual que hace el generador por reglas.
"""
from __future__ import annotations

import math
import os
from collections import defaultdict

import mido

from awegpt_pc import BAR, INSTRUMENTS, PPQ, Section, chord, make_lanes, scoop

GRID = PPQ // 8                       # 12 ticks = 1/32
POS_N = BAR // GRID                   # 32 posiciones por compás
INST_NAMES = [n for n, _, _ in INSTRUMENTS]
NI = len(INST_NAMES)
DRUMS = 0                             # índice de la batería en INSTRUMENTS

ROLES = ["intro", "build", "main", "break", "climax", "outro", "other"]
MOODS = ["epic", "pibby", "rock", "other"]
NINT = 10
NBPM, BPM_LO, BPM_STEP = 14, 60, 12
DURS = [1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48]          # en unidades de 1/32
NVEL = 8
NREL, REL_OFF = 128, 40               # token de nota = inst*128 + (pitch - ref + 40)
SCOOP_MIN_DUR = 16 * GRID             # una nota de voz más larga que esto recibe scoop al decodificar

# ───────────────────────── mapa del vocabulario ─────────────────────────
PAD, BOS, EOS, BAR_T = 0, 1, 2, 3
_cur = 4


def _blk(n):
    global _cur
    s = _cur
    _cur += n
    return s


SEC0 = _blk(len(ROLES))
INT0 = _blk(NINT)
KEY0 = _blk(12)
BPM0 = _blk(NBPM)
MOOD0 = _blk(len(MOODS))
CHORD0 = _blk(24)
POS0 = _blk(POS_N)
NOTE0 = _blk(NI * NREL)
DV0 = _blk(len(DURS) * NVEL)
VOCAB = _cur
HEADER_LEN = 7                        # BAR + 6 de condicionamiento
MAX_BAR_TOKENS = 480                  # compases más densos se descartan al tokenizar MIDIs ajenos


def role_of(name: str) -> int:
    n = name.lower()
    for key, role in (("intro", "intro"), ("build", "build"), ("break", "break"), ("collapse", "break"),
                      ("climax", "climax"), ("finale", "climax"), ("outro", "outro")):
        if key in n:
            return ROLES.index(role)
    return ROLES.index("main")


def mood_of(name: str) -> int:
    return MOODS.index(name) if name in MOODS else MOODS.index("other")


def bpm_bucket(bpm: float) -> int:
    return max(0, min(NBPM - 1, int((bpm - BPM_LO) // BPM_STEP)))


def tonic_abs(pc: int) -> int:
    """Octava canónica de la tónica (43..54); coincide con las tonalidades del generador (45..52)."""
    return 43 + (pc - 43) % 12


def chord_ref(key_pc: int, off: int) -> int:
    """Pitch absoluto de la raíz del acorde = referencia de los pitches relativos del compás."""
    return tonic_abs(key_pc) + off


def header(role: int, inten: int, key_pc: int, bpm: float, mood: int, chord_off: int, major: bool):
    return [BAR_T, SEC0 + role, INT0 + max(0, min(NINT - 1, inten)), KEY0 + key_pc % 12,
            BPM0 + bpm_bucket(bpm), MOOD0 + mood, CHORD0 + chord_off % 12 + 12 * int(major)]


def parse_header(h):
    """Inverso de `header` (solo para tests/depuración)."""
    return dict(role=h[1] - SEC0, inten=h[2] - INT0, key_pc=h[3] - KEY0, bpm_bucket=h[4] - BPM0,
                mood=h[5] - MOOD0, chord_off=(h[6] - CHORD0) % 12, major=(h[6] - CHORD0) >= 12)


def note_token(inst: int, pitch: int, ref: int):
    rel = pitch - (0 if inst == DRUMS else ref) + REL_OFF
    return NOTE0 + inst * NREL + rel if 0 <= rel < NREL else None


def dv_token(dur_ticks: int, vel: int) -> int:
    units = dur_ticks / GRID
    di = min(range(len(DURS)), key=lambda i: abs(DURS[i] - units))
    return DV0 + di * NVEL + max(0, min(NVEL - 1, vel * NVEL // 128))


def decode_note(tok: int, ref: int):
    i = tok - NOTE0
    inst, rel = i // NREL, i % NREL
    return inst, rel - REL_OFF + (0 if inst == DRUMS else ref)


def decode_dv(tok: int):
    i = tok - DV0
    return DURS[i // NVEL] * GRID, (i % NVEL) * (128 // NVEL) + 128 // NVEL // 2


def is_pos(t): return POS0 <= t < POS0 + POS_N
def is_note(t): return NOTE0 <= t < DV0
def is_dv(t): return t >= DV0


# ───────────────────────── notas -> tokens de un compás ─────────────────────────
def bar_body(notes_by_inst, bar_start: int, ref: int):
    """notes_by_inst: {inst_idx: [[tick, dur, pitch, vel], ...]} con las notas que EMPIEZAN en este compás."""
    ev = []
    for inst, notes in notes_by_inst.items():
        for t, d, p, v in notes:
            nt = note_token(inst, p, ref)
            if nt is None:
                continue
            pos = max(0, min(POS_N - 1, round((t - bar_start) / GRID)))
            ev.append((pos, nt, dv_token(d, v)))
    ev.sort()
    out, last = [], None
    for pos, nt, dv in ev:
        if pos != last:
            out.append(POS0 + pos)
            last = pos
        out += [nt, dv]
    return out


def _bucket_by_bar(lanes):
    buckets = defaultdict(lambda: defaultdict(list))
    for inst, name in enumerate(INST_NAMES):
        lane = lanes[name]
        lane.normalize()
        for n in lane.notes:
            buckets[n[0] // BAR][inst].append(n)
    return buckets


def encode_song(lanes, sections, mood: str):
    """Lanes + secciones (del generador por reglas) -> lista de tokens. Cada compás lleva su acorde real."""
    buckets = _bucket_by_bar(lanes)
    toks, t0 = [BOS], 0
    for sec in sections:
        role, inten = role_of(sec.name), int(round(sec.inten * (NINT - 1)))
        for b in range(sec.bars):
            root, _ = chord(sec, b)
            off, major = (root - sec.key) % 12, sec.prog[b % len(sec.prog)][1] == "M"
            ref = chord_ref(sec.key % 12, off)
            bar_idx = (t0 + b * BAR) // BAR
            toks += header(role, inten, sec.key % 12, sec.bpm, mood_of(mood), off, major)
            toks += bar_body(buckets.get(bar_idx, {}), t0 + b * BAR, ref)
        t0 += sec.bars * BAR
    toks.append(EOS)
    return toks


# ───────────────────────── tokens -> lanes ─────────────────────────
def bar_events(tokens, ref: int):
    """Tokens de eventos de UN compás -> [(inst, pos, pitch, dur_ticks, vel)]. Ignora tokens fuera de gramática."""
    out, pos, pend = [], None, None
    for tk in tokens:
        if is_pos(tk):
            pos, pend = tk - POS0, None
        elif is_note(tk):
            pend = tk
        elif is_dv(tk) and pend is not None and pos is not None:
            inst, pitch = decode_note(pend, ref)
            dur, vel = decode_dv(tk)
            out.append((inst, pos, pitch, dur, vel))
            pend = None
    return out


def tokens_to_lanes(bars, sections=None):
    """bars: [(bar_index, ref, [eventos de bar_events])] -> dict de Lane. Las voces largas reciben scoop."""
    lanes = make_lanes()
    for bar_idx, ref, events in bars:
        for inst, pos, pitch, dur, vel in events:
            lanes[INST_NAMES[inst]].note(bar_idx * BAR + pos * GRID, dur, pitch, vel)
    for name in ("Vocal Opp", "Vocal Ply"):
        lane = lanes[name]
        lane.normalize()
        long_ = defaultdict(list)
        for n in lane.notes:
            if n[1] >= SCOOP_MIN_DUR:
                long_[n[0]].append(n)
        for t, group in long_.items():
            group.sort(key=lambda n: -n[2])
            lead, rest = group[0], group[1:]
            # la nota se reescribe dentro de scoop(): se quita de la lista y se vuelve a añadir con su curva
            for n in group:
                lane.notes.remove(n)
            scoop(lane, t, lead[1], lead[2], lead[3], harmony=[(r[2], r[3]) for r in rest])
    return lanes


# ───────────────────────── MIDIs ajenos -> tokens (para entrenar con tu corpus) ─────────────────────────
def _inst_for(channel: int, program, vocal_slot: dict, key) -> int:
    if channel == 9:
        return DRUMS
    if program is None:
        return INST_NAMES.index("Piano")
    if 32 <= program <= 39:
        return INST_NAMES.index("Bass")
    if 24 <= program <= 31:
        return INST_NAMES.index("Guitar")
    if 40 <= program <= 55 and program not in (52, 53, 54):
        return INST_NAMES.index("Strings")
    if program < 24:
        return INST_NAMES.index("Piano")
    slot = vocal_slot.setdefault(key, len(vocal_slot) % 2)       # leads/voces/metales/pads: alterna Opp/Ply
    return INST_NAMES.index("Vocal Opp" if slot == 0 else "Vocal Ply")


def load_midi(path):
    """Devuelve (notas_por_inst, tempos) a PPQ 96, o lanza ValueError si no es 4/4."""
    mid = mido.MidiFile(path)
    k = PPQ / mid.ticks_per_beat
    tempos, notes = [(0, 500000)], defaultdict(list)
    vocal_slot = {}
    for ti, tr in enumerate(mid.tracks):
        t, prog, open_ = 0, {}, defaultdict(list)
        for m in tr:
            t += m.time
            if m.type == "set_tempo":
                tempos.append((t * k, m.tempo))
            elif m.type == "time_signature" and (m.numerator, m.denominator) != (4, 4):
                raise ValueError(f"compás {m.numerator}/{m.denominator}: solo se admite 4/4")
            elif m.type == "program_change":
                prog.setdefault(m.channel, m.program)
            elif m.type == "note_on" and m.velocity > 0:
                open_[(m.channel, m.note)].append((t, m.velocity))
            elif m.type in ("note_off", "note_on"):
                lst = open_.get((m.channel, m.note))
                if lst:
                    st, vel = lst.pop(0)
                    inst = _inst_for(m.channel, prog.get(m.channel), vocal_slot, (ti, m.channel))
                    notes[inst].append([round(st * k), max(1, round((t - st) * k)), m.note, vel])
    return notes, sorted(tempos)


def _tempo_at(tempos, tick):
    cur = tempos[0][1]
    for tk, us in tempos:
        if tk > tick:
            break
        cur = us
    return 60_000_000 / cur


_TRIADS = [(r, q, tuple((r + i) % 12 for i in iv)) for r in range(12)
           for q, iv in (("m", (0, 3, 7)), ("M", (0, 4, 7)))]


def estimate_chord(bar_notes, prev=None):
    """Triada (raíz_pc, 'm'|'M') que mejor explica el histograma de clases de altura del compás (bajo pesa doble)."""
    hist = [0.0] * 12
    for inst, notes in bar_notes.items():
        if inst == DRUMS:
            continue
        w = 2.0 if INST_NAMES[inst] == "Bass" else 1.0
        for _, d, p, _ in notes:
            hist[p % 12] += w * min(d, BAR)
    if not any(hist):
        return prev or (0, "m")
    tot = sum(hist)
    best = max(_TRIADS, key=lambda c: sum(hist[i] for i in c[2]) - 0.5 * (tot - sum(hist[i] for i in c[2])))
    return best[0], best[1]


def midi_to_tokens(path):
    """MIDI ajeno -> tokens. Sin etiquetas de sección/acorde en el archivo, se infieren (densidad y plantillas
    de tríadas). Devuelve None si el archivo no se puede usar."""
    try:
        notes, tempos = load_midi(path)
    except Exception:
        return None
    ends = [n[0] + n[1] for lst in notes.values() for n in lst]
    if not ends:
        return None
    nbars = math.ceil(max(ends) / BAR)
    if nbars < 4:
        return None
    buckets = defaultdict(lambda: defaultdict(list))
    for inst, lst in notes.items():
        for n in lst:
            buckets[n[0] // BAR][inst].append(n)
    # tónica: clase de altura más larga en el bajo (si no hay bajo, en todo lo que no sea batería)
    pool = notes.get(INST_NAMES.index("Bass")) or [n for i, l in notes.items() if i != DRUMS for n in l]
    hist = [0.0] * 12
    for _, d, p, _ in pool:
        hist[p % 12] += d
    key_pc = max(range(12), key=lambda i: hist[i])
    dens = [sum(len(v) for v in buckets.get(b, {}).values()) for b in range(nbars)]
    smooth = [sum(dens[max(0, i - 2):i + 3]) / len(dens[max(0, i - 2):i + 3]) for i in range(nbars)]
    order = sorted(range(nbars), key=lambda i: smooth[i])
    rank = {b: r / max(1, nbars - 1) for r, b in enumerate(order)}
    toks, prev = [BOS], None
    for b in range(nbars):
        q = rank[b]
        role = ("intro" if b < max(1, round(.08 * nbars)) else "outro" if b >= nbars - max(1, round(.05 * nbars))
                else "climax" if q >= .85 else "break" if q <= .2 else "main")
        root_pc, qual = estimate_chord(buckets.get(b, {}), prev)
        prev = (root_pc, qual)
        off = (root_pc - key_pc) % 12
        ref = chord_ref(key_pc, off)
        body = bar_body(buckets.get(b, {}), b * BAR, ref)
        if len(body) + HEADER_LEN > MAX_BAR_TOKENS:
            continue
        toks += header(ROLES.index(role), int(round(q * (NINT - 1))), key_pc, _tempo_at(tempos, b * BAR),
                       mood_of("other"), off, qual == "M")
        toks += body
    toks.append(EOS)
    return toks if len(toks) > 40 else None


def find_midis(*dirs):
    out = []
    for d in dirs:
        for root, _, files in os.walk(d):
            out += [os.path.join(root, f) for f in files if f.lower().endswith((".mid", ".midi"))]
    return sorted(out)
