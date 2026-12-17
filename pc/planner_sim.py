#!/usr/bin/env python3
"""
planner_sim.py - simulador del Score-to-Touch Engine (especificación ejecutable).

Reproduce en Python la misma lógica que android/.../ScoreToTouch.kt:
  - proyección tick/pitch -> píxeles, paginación, bandas verticales, notas largas,
  - zoom por pinch con ganancia kappa, scroll con eficiencia eta,
  - lazo cerrado: tras cada paso que mueve la vista se "mide" (visión) y se re-sincroniza.
Un "Screen" simula una app piano roll (snap a rejilla, jitter táctil, eta/kappa reales
distintos a los supuestos) para medir la precisión resultante.

    python3 planner_sim.py            # corre todos los escenarios
"""
from __future__ import annotations
import math, random
from collections import Counter, deque
from dataclasses import dataclass, replace

PPQ = 96


# ───────────────────────── comandos ─────────────────────────
@dataclass
class Tap:
    x: float; y: float
@dataclass
class Drag:
    x0: float; y0: float; x1: float; y1: float; ms: int
@dataclass
class Swipe:
    x0: float; y0: float; x1: float; y1: float; ms: int
@dataclass
class Pinch:
    cx: float; cy: float; s0: float; s1: float; ms: int = 450
@dataclass
class Step:
    cmds: list
    view: bool          # True => el consumidor debe re-medir la vista (visión)


@dataclass
class Note:
    pitch: int; start: int; dur: int


@dataclass
class Work:
    pitch: int; start: int; dur: int; extend: bool = False


@dataclass
class View:
    L: float; T: float; R: float; B: float
    t0: float; p_top: float; zx: float; row_h: float

    def x(self, t): return self.L + (t - self.t0) * self.zx
    def y(self, p): return self.T + (self.p_top - p + .5) * self.row_h
    @property
    def width(self): return self.R - self.L
    @property
    def tv(self): return self.width / self.zx
    @property
    def rows_f(self): return (self.B - self.T) / self.row_h


@dataclass
class Cfg:
    min_cell_px: float = 24.0
    margin: float = 0.08
    eta: float = 1.0
    eta_v: float = 1.0
    kappa: float = 1.0
    drag_px_ms: float = 0.6
    scroll_px_ms: float = 0.9
    max_swipe_frac: float = 0.8
    h_scroll_y: float = 60.0
    v_scroll_x: float = 90.0
    grab_px: float = 6.0
    tol_h_frac: float = 0.03
    tol_rows: float = 0.35
    tol_zoom: float = 0.03


def quantize(notes, g):
    """Cuantiza a la rejilla g y elimina solapes del mismo pitch. Devuelve (notas, modificadas)."""
    out, changed, last_end = [], 0, {}
    for n in sorted(notes, key=lambda n: (n.start, n.pitch)):
        s = round(n.start / g) * g
        d = max(g, round(n.dur / g) * g)
        if (s, d) != (n.start, n.dur):
            changed += 1
        s = max(s, last_end.get(n.pitch, 0))
        out.append(replace(n, start=s, dur=d))
        last_end[n.pitch] = s + d
    return out, changed


# ───────────────────────── planificador ─────────────────────────
class Planner:
    def __init__(self, vp: View, cfg: Cfg):
        self.vp, self.c = vp, cfg

    # --- zoom (ancla el tick del centro del pinch) ---
    def ensure_zoom(self, target):
        vp, c = self.vp, self.c
        for _ in range(6):
            rho = target / vp.zx
            if abs(rho - 1) < c.tol_zoom:
                return
            # un pinch por paso (razón <= 2x): la visión mide cada uno por separado
            n = max(1, math.ceil(abs(math.log(rho)) / math.log(2)))
            per = rho ** (1 / n)
            r = per ** (1 / c.kappa)
            zoom_in = per > 1
            r = r if zoom_in else 1 / r
            d0 = 140.0
            cx, cy = (vp.L + vp.R) / 2, (vp.T + vp.B) / 2
            s0, s1 = (d0, d0 * r) if zoom_in else (d0 * r, d0)
            for _ in range(n):
                tc = vp.t0 + (cx - vp.L) / vp.zx         # supuesto: el tick del centro se mantiene
                vp.zx *= per
                vp.t0 = tc - (cx - vp.L) / vp.zx
                yield Step([Pinch(cx, cy, s0, s1)], True)

    # --- scroll horizontal: dedo_dx = -dt*zx/eta ---
    def scroll_h(self, target_t0):
        vp, c = self.vp, self.c
        for _ in range(8):
            dt = target_t0 - vp.t0
            if abs(dt) * vp.zx <= c.tol_h_frac * vp.width:
                return
            mx = vp.width * c.max_swipe_frac
            dx = max(-mx, min(mx, -dt * vp.zx / c.eta))
            mid = (vp.L + vp.R) / 2
            cmd = Swipe(mid - dx / 2, c.h_scroll_y, mid + dx / 2, c.h_scroll_y,
                        max(250, int(abs(dx) / c.scroll_px_ms)))
            vp.t0 += -dx * c.eta / vp.zx                  # supuesto (open loop)
            yield Step([cmd], True)

    # --- scroll vertical: dedo_dy = +dp*rowH/eta ---
    def scroll_v(self, target):
        vp, c = self.vp, self.c
        for _ in range(8):
            d = target - vp.p_top
            if abs(d) <= c.tol_rows:
                return
            mr = (vp.B - vp.T) * c.max_swipe_frac / vp.row_h
            dy = max(-mr, min(mr, d)) * vp.row_h / c.eta_v
            mid = (vp.T + vp.B) / 2
            cmd = Swipe(c.v_scroll_x, mid - dy / 2, c.v_scroll_x, mid + dy / 2,
                        max(250, int(abs(dy) / c.scroll_px_ms)))
            vp.p_top += dy * c.eta_v / vp.row_h
            yield Step([cmd], True)

    # --- una nota ---
    def emit(self, w: Work, g):
        vp, c = self.vp, self.c
        cell = g * vp.zx
        y = vp.y(w.pitch)
        ms = lambda px: int(max(120, min(2500, px / c.drag_px_ms)))
        if w.extend:
            x0, x1 = vp.x(w.start) - c.grab_px, vp.x(w.start + w.dur)
            return Drag(x0, y, x1, y, ms(abs(x1 - x0)))
        if w.dur <= g:
            return Tap(vp.x(w.start) + cell / 2, y)
        x0, x1 = vp.x(w.start) + cell / 2, vp.x(w.start + w.dur)
        return Drag(x0, y, x1, y, ms(abs(x1 - x0)))

    # --- sección completa (rejilla fija g) como secuencia de pasos ---
    def section(self, notes, g):
        vp, c = self.vp, self.c
        yield from self.ensure_zoom(c.min_cell_px / g)
        pending = deque(Work(n.pitch, n.start, n.dur) for n in sorted(notes, key=lambda n: (n.start, n.pitch)))
        flip, guard = False, 0
        while pending:
            guard += 1
            if guard > 10_000:
                raise RuntimeError("planificador sin progreso")
            yield from self.scroll_h(pending[0].start - c.margin * vp.tv)
            page_end = vp.t0 + vp.tv * (1 - c.margin)

            page, carry = [], []
            while pending and pending[0].start < page_end:
                w = pending.popleft()
                if w.start + w.dur <= page_end:
                    page.append(w)
                    continue
                clipped = int((page_end - w.start) // g) * g
                if clipped < g:                          # no cabe ni una celda: pasa a la página siguiente
                    carry.append(w)
                    continue
                page.append(replace(w, dur=clipped))
                carry.append(Work(w.pitch, w.start + clipped, w.dur - clipped, True))
            for w in sorted(carry, key=lambda w: w.start, reverse=True):
                pending.appendleft(w)

            rem, stall = page, 0
            while rem:
                hr = vp.rows_f
                if flip:
                    target = min(w.pitch for w in rem) + hr - 2.5
                else:
                    target = max(w.pitch for w in rem) + 1.5
                target = max(hr - 1, min(128.0, target))
                yield from self.scroll_v(target)
                lo, hi = math.ceil(vp.p_top - hr + 2), math.floor(vp.p_top - 1)
                band = sorted((w for w in rem if lo <= w.pitch <= hi), key=lambda w: w.start)
                if not band:
                    stall += 1
                    if stall > 3:
                        raise RuntimeError("banda vacía repetida: vista no converge")
                    continue
                ids = {id(w) for w in band}
                rem = [w for w in rem if id(w) not in ids]
                yield Step([self.emit(w, g) for w in band], False)
            flip = not flip


# ───────────────────────── "pantalla" simulada ─────────────────────────
class Screen:
    def __init__(self, view: View, g, eta, eta_v, kappa, sigma, rng):
        self.v, self.g, self.eta, self.eta_v, self.kappa = view, g, eta, eta_v, kappa
        self.sigma, self.rng = sigma, rng
        self.notes = {}                                   # (pitch, start) -> dur

    def _j(self, x, y):
        return x + self.rng.gauss(0, self.sigma), y + self.rng.gauss(0, self.sigma)

    def tick_at(self, x): return self.v.t0 + (x - self.v.L) / self.v.zx
    def pitch_at(self, y): return round(self.v.p_top + .5 - (y - self.v.T) / self.v.row_h)

    def _hit(self, p, t):
        for (pp, s), d in self.notes.items():
            if pp == p and s <= t < s + d:
                return (pp, s)

    def apply(self, c):
        v, g = self.v, self.g
        if isinstance(c, Tap):
            x, y = self._j(c.x, c.y)
            p, s = self.pitch_at(y), math.floor(self.tick_at(x) / g) * g
            self.notes.setdefault((p, s), g)
        elif isinstance(c, Drag):
            x0, y0 = self._j(c.x0, c.y0); x1, _ = self._j(c.x1, c.y1)
            p, t = self.pitch_at(y0), self.tick_at(x0)
            hit = self._hit(p, t)
            end = round(self.tick_at(x1) / g) * g
            if hit:                                       # arrastre desde el borde = redimensionar
                self.notes[hit] = max(g, end - hit[1])
            else:
                s = math.floor(t / g) * g
                self.notes.setdefault((p, s), max(g, end - s))
        elif isinstance(c, Swipe):
            dx, dy = c.x1 - c.x0, c.y1 - c.y0
            if abs(dx) >= abs(dy):
                v.t0 -= dx * self.eta / v.zx
            else:
                v.p_top += dy * self.eta_v / v.row_h
            v.p_top = min(v.p_top, 128.0)
        elif isinstance(c, Pinch):
            ratio = (c.s1 / c.s0) ** self.kappa
            zx = min(max(v.zx * ratio, 0.2), 16.0)
            tc = self.tick_at(c.cx)
            v.t0 = tc - (c.cx - v.L) / zx
            v.zx = zx

    def measure(self, noise: bool):
        v = self.v
        if not noise:
            return v.t0, v.p_top, v.zx
        r = self.rng
        return (v.t0 + r.gauss(0, .5 / v.zx), v.p_top + r.gauss(0, .03), v.zx * (1 + r.gauss(0, .002)))


def cost_ms(c):
    lat, gap = 40, 35
    if isinstance(c, Tap): return 45 + lat + gap
    if isinstance(c, Drag): return 70 + c.ms + 50 + 3 * lat + gap
    if isinstance(c, Swipe): return c.ms + 90 + 2 * lat + gap
    return c.ms + lat + gap


def run(notes, g, *, true_eta=1.0, true_eta_v=1.0, true_kappa=1.0, sigma=0.0, closed_loop=True,
        vision_noise=True, seed=1, plan_cfg=None):
    rng = random.Random(seed)
    start = dict(L=180.0, T=120.0, R=2080.0, B=920.0, t0=0.0, p_top=84.0, zx=0.8, row_h=40.0)
    truth, belief = View(**start), View(**start)
    cfg = plan_cfg or Cfg()
    scr = Screen(truth, g, true_eta, true_eta_v, true_kappa, sigma, rng)
    notes, nchanged = quantize(notes, g)
    expected = {(n.pitch, n.start): n.dur for n in notes}
    stats, t_ms = Counter(), 0
    for step in Planner(belief, cfg).section(notes, g):
        for c in step.cmds:
            scr.apply(c)
            stats[type(c).__name__] += 1
            t_ms += cost_ms(c)
        if step.view and closed_loop:
            belief.t0, belief.p_top, belief.zx = scr.measure(vision_noise)
    ok = sum(1 for k, d in expected.items() if scr.notes.get(k) == d)
    extra = sum(1 for k in scr.notes if k not in expected)
    return dict(n=len(expected), ok=ok, extra=extra, acc=ok / max(1, len(expected)),
                cmds=dict(stats), secs=t_ms / 1000, quantized=nchanged)


# ───────────────────────── escenarios ─────────────────────────
def make_notes(kind, bars, rng):
    N = Note
    out, BAR = [], PPQ * 4
    if kind == "mix16":          # bajo 8vos + acordes + melodía, rejilla 1/16, notas largas que cruzan páginas
        for b in range(bars):
            for s in range(0, 16, 2):
                out.append(N(pitch=40 + (7 if s in (6, 14) else 0), start=b * BAR + s * 24, dur=48))
            if b % 2 == 0:
                for p in (62, 65, 69):
                    out.append(N(pitch=p, start=b * BAR, dur=2 * BAR + 72))   # cruza páginas
            for s in rng.sample(range(16), 5):
                out.append(N(pitch=rng.randint(70, 86), start=b * BAR + s * 24, dur=rng.choice((24, 48, 72))))
    elif kind == "arp32":        # arpegios 1/32 en 3 octavas (estilo Awe)
        for b in range(bars):
            for i in range(32):
                p = 48 + (i * 5 + b * 7) % 36
                out.append(N(pitch=p, start=b * BAR + i * 12, dur=12))
    return out


def report(title, r):
    c = r["cmds"]
    print(f"  {title:<58} precisión {r['acc']*100:6.2f}%  ({r['ok']}/{r['n']}, extra {r['extra']})  "
          f"gestos {sum(c.values()):4}  ~{r['secs']/60:4.1f} min   {c}")


if __name__ == "__main__":
    rng = random.Random(3)
    for kind, g, bars in (("mix16", 24, 16), ("arp32", 12, 8)):
        notes = make_notes(kind, bars, rng)
        print(f"\nEscenario {kind}: {len(notes)} notas, rejilla {g} ticks, {bars} compases")
        report("ideal (sin jitter, eta=kappa=1)", run(notes, g))
        real = dict(true_eta=0.97, true_eta_v=0.96, true_kappa=0.92, sigma=2.0)
        report("real + lazo cerrado (visión con ruido)", run(notes, g, **real))
        report("real + lazo ABIERTO (sin visión)", run(notes, g, closed_loop=False, **real))
        weak = Cfg(min_cell_px=8.0)
        report("real + lazo cerrado, celda mínima 8 px (zoom insuficiente)", run(notes, g, plan_cfg=weak, **real))
