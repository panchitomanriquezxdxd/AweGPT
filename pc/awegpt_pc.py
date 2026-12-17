#!/usr/bin/env python3
"""
AweGPT - generador MIDI estilo FNF épico/dramático (PC).

Genera un .mid multipista (type 1) con cambios de BPM, modulación, duelo de voces
cromáticas con pitch-bends, y opcionalmente un .mid por instrumento (stems), que es
lo más cómodo para importar en FL Studio Mobile (un MIDI por canal/instrumento).

Uso:
    python awegpt_pc.py --preset epic --seed 7 --stems
    python awegpt_pc.py --preset pibby --out pibby.mid --fl       # importa en FL (PC)
    python awegpt_pc.py --check salida.mid                        # valida un .mid

Todas las notas salen cuantizadas a rejilla de 1/32 (6 ticks a PPQ=96) o mayor,
salvo con --humanize (no usar si el MIDI alimentará el motor táctil de Android).
"""
import argparse, json, math, os, platform, random, subprocess, sys, time
from dataclasses import dataclass
from mido import Message, MetaMessage, MidiFile, MidiTrack, bpm2tempo, tempo2bpm

PPQ = 96
BAR = PPQ * 4
S16 = PPQ // 4            # 24 ticks
S32 = PPQ // 8            # 12 ticks

# ───────────────────────── forma de la canción ─────────────────────────
PROG_MINOR = [(0, "m"), (8, "M"), (3, "M"), (10, "M")]        # i - VI - III - VII
PROG_DARK = [(0, "m"), (1, "M"), (8, "M"), (7, "M")]          # i - bII - VI - V
PROG_ROCK = [(0, "m"), (10, "M"), (8, "M"), (10, "M")]        # i - VII - VI - VII


@dataclass
class Section:
    name: str
    bars: int
    bpm: int
    key: int       # tónica MIDI (50 = D3)
    prog: list
    inten: float   # 0..1


PRESETS = {
    "epic": [
        Section("intro", 8, 78, 50, PROG_DARK, 0.15),
        Section("build", 8, 110, 50, PROG_MINOR, 0.45),
        Section("duelo", 16, 150, 50, PROG_MINOR, 0.75),
        Section("break", 8, 90, 50, PROG_DARK, 0.25),
        Section("climax", 16, 172, 52, PROG_MINOR, 1.00),   # +2 semitonos
        Section("outro", 4, 70, 52, PROG_DARK, 0.10),
    ],
    "pibby": [
        Section("glitch-intro", 8, 70, 47, PROG_DARK, 0.20),
        Section("corrupt-a", 12, 128, 47, PROG_DARK, 0.65),
        Section("corrupt-b", 12, 144, 49, PROG_DARK, 0.85),   # +2
        Section("collapse", 8, 84, 49, PROG_DARK, 0.30),
        Section("finale", 16, 168, 52, PROG_MINOR, 1.00),     # +3
    ],
    "rock": [
        Section("intro", 4, 120, 45, PROG_ROCK, 0.30),
        Section("verse", 16, 140, 45, PROG_ROCK, 0.70),
        Section("chorus", 16, 140, 45, PROG_MINOR, 0.90),
        Section("verse2", 16, 140, 47, PROG_ROCK, 0.75),      # +2
        Section("chorus2", 16, 152, 47, PROG_MINOR, 1.00),
    ],
}

# ───────────────────────── infraestructura MIDI ─────────────────────────
ORDER = {"note_off": 0, "pitchwheel": 1, "note_on": 2}


class Lane:
    def __init__(self, name, ch, program):
        self.name, self.ch, self.program = name, ch, program
        self.ev = []           # (tick, Message)
        self.nnotes = 0

    def note(self, t, d, p, v):
        p = max(0, min(127, int(p)))
        v = max(1, min(127, int(v)))
        t = max(0, int(t))
        d = max(1, int(d))
        self.ev.append((t, Message("note_on", channel=self.ch, note=p, velocity=v)))
        self.ev.append((t + d, Message("note_off", channel=self.ch, note=p, velocity=0)))
        self.nnotes += 1

    def bend(self, t, val):
        self.ev.append((max(0, int(t)), Message("pitchwheel", channel=self.ch,
                                                pitch=max(-8192, min(8191, int(val))))))

    def track(self, tempo_events=None, ts=True):
        tr = MidiTrack()
        tr.append(MetaMessage("track_name", name=self.name, time=0))
        if ts:
            tr.append(MetaMessage("time_signature", numerator=4, denominator=4, time=0))
        merged = list(self.ev)
        for tk, bpm in (tempo_events or []):
            merged.append((tk, MetaMessage("set_tempo", tempo=bpm2tempo(bpm))))
        if self.ch != 9:
            tr.append(Message("program_change", channel=self.ch, program=self.program, time=0))
        order = lambda m: -1 if m.type == "set_tempo" else ORDER[m.type]
        last = 0
        for t, m in sorted(merged, key=lambda e: (e[0], order(e[1]))):
            tr.append(m.copy(time=t - last))
            last = t
        return tr


TRIAD = {"m": (0, 3, 7), "M": (0, 4, 7)}


def chord(sec, bar):
    off, q = sec.prog[bar % len(sec.prog)]
    root = sec.key + off
    return root, [root + i for i in TRIAD[q]]


# ───────────────────────── generadores por instrumento ─────────────────────────
def drums(L, t0, sec, rng):
    for b in range(sec.bars):
        t = t0 + b * BAR
        fill = (b == sec.bars - 1) and sec.inten > 0.4
        if b == 0 and sec.inten > 0.4:
            L.note(t, S16, 49, 115)                                   # crash
        for s in range(16):
            ts = t + s * S16
            if sec.inten < 0.3:
                if s in (0, 8): L.note(ts, S16, 36, 70)
                if s % 4 == 0: L.note(ts, S16, 42, 45)
                continue
            if fill and s >= 12:
                L.note(ts, S16, (50, 47, 45, 43)[s - 12], 112)
                continue
            if s in (0, 10) or (sec.inten > .7 and s in (3, 6, 14) and rng.random() < .55):
                L.note(ts, S16, 36, 112)
            if s in (4, 12):
                L.note(ts, S16, 38, 120)
            if s % 2 == 0 or sec.inten > .85:
                L.note(ts, S16 // 2, 46 if s == 14 else 42, 78 + 10 * (s % 4 == 0))


def bass(L, t0, sec, rng):
    for b in range(sec.bars):
        root, _ = chord(sec, b)
        t = t0 + b * BAR
        if sec.inten < 0.3:
            L.note(t, BAR, root - 24, 80)
            continue
        for s in range(0, 16, 2):
            up = sec.inten > .7 and s in (6, 14) and rng.random() < .6
            L.note(t + s * S16, S16 * 2 - 2, root - 24 + (12 if up else 0), 100 + 12 * (s % 8 == 0))


def guitar(L, t0, sec, rng):
    if sec.inten < 0.4:
        return
    acc = {0, 3, 6, 10, 12, 14}
    for b in range(sec.bars):
        root, _ = chord(sec, b)
        t = t0 + b * BAR
        r = root - 12
        pc = [r, r + 7, r + 12]
        if sec.inten > .6:
            for s in range(16):
                for p in pc:
                    L.note(t + s * S16, S16 - 2, p, 112 if s in acc else 78)
        else:
            for p in pc:
                L.note(t, BAR, p, 96)


def strings(L, t0, sec, rng):
    for b in range(sec.bars):
        _, tri = chord(sec, b)
        t = t0 + b * BAR
        for p in tri:
            L.note(t, BAR - 6, p + 12, 62 + int(45 * sec.inten))
        if sec.inten > .9:
            L.note(t, BAR - 6, tri[0] + 24, 100)


def piano(L, t0, sec, rng):
    if sec.inten > .5:
        return
    for b in range(sec.bars):
        _, tri = chord(sec, b)
        t = t0 + b * BAR
        seq = [tri[0], tri[1], tri[2], tri[0] + 12, tri[1] + 12, tri[2] + 12, tri[0] + 24, tri[2] + 12]
        for i in range(16):
            L.note(t + i * S16, S16 + 6, seq[(i if i < 8 else 15 - i) % 8] + 12, 70 + 25 * (i % 4 == 0))


def chroma_run(L, t, a, b, step, vel):
    d = 1 if b >= a else -1
    for p in range(a, b + d, d):
        L.note(t, step - 1, p, vel)
        t += step
    return t


def scoop(L, t, dur, p, vel, depth=-4096):
    L.bend(t, depth)
    L.note(t, dur, p, vel)
    for i in range(1, 7):
        L.bend(t + int(dur * .35 * i / 6), int(depth * (1 - i / 6)))
    L.bend(t + dur, 0)


def vocal_duel(opp, ply, t0, sec, rng):
    if sec.inten < .5:
        return
    for b in range(0, sec.bars - 1, 2):
        root, _ = chord(sec, b)
        t = t0 + b * BAR
        who, lead = (opp, 0) if (b // 2) % 2 == 0 else (ply, 1)
        base = root + 12 + rng.choice((0, 3, 7))
        step = S32 if sec.inten > .9 else S16
        t1 = chroma_run(who, t, base, base + rng.choice((5, 7, 9)), step, 105)
        top = base + 12 if lead else base + 7
        dur = BAR - (t1 - t) + BAR // 2
        scoop(who, t1, dur, top, 112)
        if sec.inten > .9:
            scoop(who, t1, dur, top + 3, 85, depth=-2048)


# ───────────────────────── humanize (opcional) ─────────────────────────
def humanize(lanes, rng, jitter=2, vel=6):
    for L in lanes.values():
        if L.ch == 9:
            continue
        new, off_shift = [], {}
        for t, m in L.ev:
            if m.type == "note_on":
                dt = rng.randint(-jitter, jitter)
                key = (m.note, t)
                off_shift[key] = dt
                new.append((max(0, t + dt), m.copy(velocity=max(1, min(127, m.velocity + rng.randint(-vel, vel))))))
            elif m.type == "note_off":
                new.append((t, m))
            else:
                new.append((t, m))
        L.ev = new


# ───────────────────────── ensamblado ─────────────────────────
def build(sections, seed=None, do_humanize=False):
    rng = random.Random(seed)
    lanes = {
        "Drums": Lane("Drums", 9, 0),
        "Bass": Lane("Bass", 1, 34),
        "Guitar": Lane("Guitar", 2, 30),
        "Strings": Lane("Strings", 3, 48),
        "Piano": Lane("Piano", 4, 0),
        "Vocal Opp": Lane("Vocal Opp", 5, 80),
        "Vocal Ply": Lane("Vocal Ply", 6, 80),
    }
    tempos, t = [], 0
    for sec in sections:
        tempos.append((t, sec.bpm))
        drums(lanes["Drums"], t, sec, rng)
        bass(lanes["Bass"], t, sec, rng)
        guitar(lanes["Guitar"], t, sec, rng)
        strings(lanes["Strings"], t, sec, rng)
        piano(lanes["Piano"], t, sec, rng)
        vocal_duel(lanes["Vocal Opp"], lanes["Vocal Ply"], t, sec, rng)
        t += sec.bars * BAR
    if do_humanize:
        humanize(lanes, rng)
    return lanes, tempos, t


def write_midi(lanes, tempos, path):
    mid = MidiFile(type=1, ticks_per_beat=PPQ)
    cond = MidiTrack()
    cond.append(MetaMessage("track_name", name="Tempo", time=0))
    cond.append(MetaMessage("time_signature", numerator=4, denominator=4, time=0))
    last = 0
    for tk, bpm in tempos:
        cond.append(MetaMessage("set_tempo", tempo=bpm2tempo(bpm), time=tk - last))
        last = tk
    mid.tracks.append(cond)
    mid.tracks += [l.track(ts=False) for l in lanes.values() if l.nnotes]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)   # la carpeta de salida puede no existir
    mid.save(path)
    return os.path.abspath(path)


def write_stems(lanes, tempos, outdir, stem):
    os.makedirs(outdir, exist_ok=True)
    paths = []
    for name, L in lanes.items():
        if not L.nnotes:
            continue
        mid = MidiFile(type=1, ticks_per_beat=PPQ)
        cond = MidiTrack()
        cond.append(MetaMessage("track_name", name="Tempo", time=0))
        last = 0
        for tk, bpm in tempos:
            cond.append(MetaMessage("set_tempo", tempo=bpm2tempo(bpm), time=tk - last))
            last = tk
        mid.tracks.append(cond)
        mid.tracks.append(L.track(ts=False))
        p = os.path.join(outdir, f"{stem}_{name.replace(' ', '_')}.mid")
        mid.save(p)
        paths.append(p)
    return paths


# ───────────────────────── validación ─────────────────────────
def check(path):
    mid = MidiFile(path)
    print(f"{path}: type={mid.type} ppq={mid.ticks_per_beat} pistas={len(mid.tracks)}")
    ok = True
    for tr in mid.tracks:
        t, open_, n, tempos, bends = 0, {}, 0, [], 0
        for m in tr:
            t += m.time
            if m.type == "set_tempo":
                tempos.append((t, round(tempo2bpm(m.tempo))))
            elif m.type == "note_on" and m.velocity > 0:
                open_[(m.channel, m.note)] = open_.get((m.channel, m.note), 0) + 1
                n += 1
            elif m.type in ("note_off", "note_on"):
                open_[(m.channel, m.note)] = open_.get((m.channel, m.note), 0) - 1
            elif m.type == "pitchwheel":
                bends += 1
        stuck = {k: v for k, v in open_.items() if v != 0}
        if stuck:
            ok = False
        extra = f" tempos={tempos}" if tempos else ""
        print(f"  [{tr.name or '-':10}] notas={n:5} bends={bends:3} fin={t:6} ticks "
              f"{'OK' if not stuck else 'NOTAS COLGADAS ' + str(stuck)}{extra}")
    return ok


# ───────────────────────── inyección en FL Studio (PC) ─────────────────────────
def inject_into_fl(mid_path, fl_app_mac="FL Studio", wait=7, ok_img="assets/fl_import_ok.png"):
    import pyautogui
    pyautogui.FAILSAFE = True            # mouse a la esquina sup. izq. = abortar
    if platform.system() == "Windows":
        os.startfile(mid_path)           # requiere .mid asociado a FL Studio
    elif platform.system() == "Darwin":
        subprocess.run(["open", "-a", fl_app_mac, mid_path], check=True)
    else:
        raise SystemExit("FL Studio nativo: solo Windows/macOS")
    time.sleep(wait)
    try:
        pos = pyautogui.locateCenterOnScreen(ok_img, confidence=0.85)
        pyautogui.click(pos) if pos else pyautogui.press("enter")
    except Exception:
        pyautogui.press("enter")


def render_wav():
    import pyautogui
    mod = "command" if platform.system() == "Darwin" else "ctrl"
    pyautogui.hotkey(mod, "r")           # verificar el atajo de export en tu versión
    time.sleep(1.5)
    pyautogui.press("enter"); time.sleep(1.0); pyautogui.press("enter")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--preset", choices=PRESETS, default="epic")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--out", default="awegpt_out.mid")
    ap.add_argument("--stems", action="store_true", help="un .mid por instrumento (recomendado para FL Mobile)")
    ap.add_argument("--humanize", action="store_true")
    ap.add_argument("--check", metavar="MID", help="valida un .mid y sale")
    ap.add_argument("--fl", action="store_true", help="importar en FL Studio (PC) con pyautogui")
    ap.add_argument("--render", action="store_true", help="exportar WAV tras importar")
    a = ap.parse_args()

    if a.check:
        sys.exit(0 if check(a.check) else 1)

    lanes, tempos, total = build(PRESETS[a.preset], a.seed, a.humanize)
    path = write_midi(lanes, tempos, a.out)
    secs = total / BAR
    print(f"MIDI: {path}  ({secs:.0f} compases, {sum(l.nnotes for l in lanes.values())} notas)")
    if a.stems:
        stem = os.path.splitext(os.path.basename(a.out))[0]
        outdir = os.path.join(os.path.dirname(os.path.abspath(a.out)), stem + "_stems")
        for p in write_stems(lanes, tempos, outdir, stem):
            print("  stem:", p)
    if a.fl:
        inject_into_fl(path)
    if a.render:
        render_wav()


if __name__ == "__main__":
    main()
