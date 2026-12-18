#!/usr/bin/env python3
"""
awegpt_lm.py - el modelo de lenguaje de AweGPT: un GPT pequeño sobre los tokens de awegpt_tokens.py,
con caché KV y decodificación con restricciones (tonalidad, registro, gramática de eventos).

Arquitectura híbrida (docs/ARQUITECTURA.md): el planificador de forma (`Section` de awegpt_pc.py: nº de
compases, BPM, tonalidad, progresión, intensidad) fija la estructura; este modelo escribe las NOTAS de
cada compás condicionado por esa cabecera y por los compases anteriores.

    from awegpt_lm import load_model, compose
    model, meta = load_model("ml/checkpoints/awe_base.pt")
    lanes, tempos, total = compose(model, meta, PRESETS["epic"], "epic", seed=7)

Necesita PyTorch (pip install torch). El resto del repo funciona sin él.
"""
from __future__ import annotations

import random
from dataclasses import asdict, dataclass

import torch
import torch.nn as nn
import torch.nn.functional as F

import awegpt_tokens as T
from awegpt_pc import BAR, chord


# ───────────────────────── modelo ─────────────────────────
@dataclass
class LMConfig:
    vocab: int = T.VOCAB
    d: int = 128
    layers: int = 4
    heads: int = 4
    ctx: int = 1024
    dropout: float = 0.1


class Block(nn.Module):
    def __init__(self, c: LMConfig):
        super().__init__()
        self.h, self.p = c.heads, c.dropout
        self.ln1, self.ln2 = nn.LayerNorm(c.d), nn.LayerNorm(c.d)
        self.qkv, self.proj = nn.Linear(c.d, 3 * c.d), nn.Linear(c.d, c.d)
        self.fc1, self.fc2 = nn.Linear(c.d, 4 * c.d), nn.Linear(4 * c.d, c.d)
        self.drop = nn.Dropout(c.dropout)

    def forward(self, x, cache=None):
        B, T_, D = x.shape
        q, k, v = self.qkv(self.ln1(x)).view(B, T_, 3, self.h, D // self.h).permute(2, 0, 3, 1, 4)
        if cache is not None:                      # decodificación incremental: T_ == 1
            k, v = torch.cat([cache[0], k], 2), torch.cat([cache[1], v], 2)
        y = F.scaled_dot_product_attention(q, k, v, is_causal=(T_ > 1),
                                           dropout_p=self.p if self.training else 0.0)
        x = x + self.drop(self.proj(y.transpose(1, 2).reshape(B, T_, D)))
        x = x + self.drop(self.fc2(F.gelu(self.fc1(self.ln2(x)))))
        return x, (k, v)


class AweLM(nn.Module):
    def __init__(self, c: LMConfig | None = None):
        super().__init__()
        self.c = c or LMConfig()
        self.tok = nn.Embedding(self.c.vocab, self.c.d)
        self.pos = nn.Embedding(self.c.ctx, self.c.d)
        self.blocks = nn.ModuleList(Block(self.c) for _ in range(self.c.layers))
        self.ln_f = nn.LayerNorm(self.c.d)
        self.drop = nn.Dropout(self.c.dropout)
        self.apply(self._init)

    @staticmethod
    def _init(m):
        if isinstance(m, (nn.Linear, nn.Embedding)):
            nn.init.normal_(m.weight, 0.0, 0.02)
        if isinstance(m, nn.Linear) and m.bias is not None:
            nn.init.zeros_(m.bias)

    def forward(self, idx, targets=None, caches=None):
        B, T_ = idx.shape
        start = 0 if caches is None else caches[0][0].shape[2]
        if start + T_ > self.c.ctx:
            raise ValueError(f"contexto {start + T_} > {self.c.ctx}")
        x = self.drop(self.tok(idx) + self.pos(torch.arange(start, start + T_, device=idx.device)))
        new = []
        for i, blk in enumerate(self.blocks):
            x, kv = blk(x, None if caches is None else caches[i])
            new.append(kv)
        logits = self.ln_f(x) @ self.tok.weight.T            # pesos atados
        loss = None if targets is None else F.cross_entropy(logits.reshape(-1, logits.size(-1)),
                                                            targets.reshape(-1), ignore_index=-100)
        return logits, loss, new

    def n_params(self):
        return sum(p.numel() for p in self.parameters())


def save_model(model: AweLM, path: str, meta: dict):
    torch.save({"cfg": asdict(model.c), "state": model.state_dict(), "meta": meta}, path)


def load_model(path: str, device="cpu"):
    ck = torch.load(path, map_location=device, weights_only=False)
    model = AweLM(LMConfig(**ck["cfg"]))
    model.load_state_dict(ck["state"])
    return model.eval().to(device), ck.get("meta", {})


# ───────────────────────── restricciones ─────────────────────────
MINOR = {0, 2, 3, 5, 7, 8, 10}                       # escala menor natural (relativa a la tónica)
CHROMATIC_INSTS = {T.INST_NAMES.index("Vocal Opp"), T.INST_NAMES.index("Vocal Ply")}
DEFAULT_RANGES = {i: (0, 127) for i in range(T.NI)}


def note_mask(ref: int, key_pc: int, major: bool, meta: dict, strict: bool = True) -> torch.Tensor:
    """Máscara booleana sobre todo el vocabulario: qué tokens NOTE son admisibles en este compás.
    - batería: solo los pitches GM vistos en el corpus;
    - melódicos: dentro del registro visto en el corpus y, si `strict`, en la escala menor de la tónica
      o en el acorde del compás (las voces cromáticas del duelo quedan exentas)."""
    ranges = meta.get("ranges") or DEFAULT_RANGES
    drums = meta.get("drum_pitches")
    chord_pcs = {(ref + i) % 12 for i in ((0, 4, 7) if major else (0, 3, 7))}
    scale = {(key_pc + i) % 12 for i in MINOR}
    m = torch.zeros(T.VOCAB, dtype=torch.bool)
    for inst in range(T.NI):
        lo, hi = ranges.get(inst, ranges.get(str(inst), (0, 127)))
        for rel in range(T.NREL):
            pitch = rel - T.REL_OFF + (0 if inst == T.DRUMS else ref)
            if not 0 <= pitch <= 127:
                continue
            if inst == T.DRUMS:
                ok = drums is None or pitch in drums
            else:
                ok = lo <= pitch <= hi and (not strict or inst in CHROMATIC_INSTS
                                            or pitch % 12 in chord_pcs or pitch % 12 in scale)
            if ok:
                m[T.NOTE0 + inst * T.NREL + rel] = True
    return m


# ───────────────────────── generación ─────────────────────────
def _sample(logits, allowed, temperature, top_k, gen):
    lg = logits.float().masked_fill(~allowed, float("-inf"))
    if temperature <= 1e-6:
        return int(lg.argmax())
    lg = lg / temperature
    if top_k and top_k < int(allowed.sum()):
        kth = torch.topk(lg, top_k).values[-1]
        lg = lg.masked_fill(lg < kth, float("-inf"))
    return int(torch.multinomial(F.softmax(lg, -1), 1, generator=gen))


@torch.no_grad()
def generate_bar(model, window, hdr, ref, key_pc, major, meta, gen, temperature=0.9, top_k=40,
                 strict=True, max_new=420):
    """Un compás: prefill de (ventana + cabecera) y decodificación incremental con gramática.
    Devuelve los tokens de EVENTOS (sin cabecera) del compás."""
    dev = next(model.parameters()).device
    notes_ok = note_mask(ref, key_pc, major, meta, strict).to(dev)
    pos_ids = torch.zeros(T.VOCAB, dtype=torch.bool, device=dev)
    pos_ids[T.POS0:T.POS0 + T.POS_N] = True
    dv_ids = torch.zeros(T.VOCAB, dtype=torch.bool, device=dev)
    dv_ids[T.DV0:] = True
    bar_only = torch.zeros(T.VOCAB, dtype=torch.bool, device=dev)
    bar_only[T.BAR_T] = True

    ids = torch.tensor([window + hdr], device=dev)
    logits, _, caches = model(ids)
    logits = logits[0, -1]
    out, cur_pos, last_note, state = [], -1, -1, "start"          # state: start | pos | note | dv
    for _ in range(max_new):
        if state == "start":
            allowed = pos_ids | bar_only
        elif state == "pos":
            allowed = notes_ok
        elif state == "note":
            allowed = dv_ids
        else:                                                      # tras DV: otra nota, otra POS o fin
            allowed = bar_only.clone()
            nxt = notes_ok.clone()
            nxt[:T.NOTE0 + last_note + 1] = False                  # canónico: notas crecientes dentro de una POS
            allowed |= nxt
            p2 = pos_ids.clone()
            p2[:T.POS0 + cur_pos + 1] = False                      # POS estrictamente creciente
            allowed |= p2
        if not bool(allowed.any()):
            break
        tk = _sample(logits, allowed, temperature, top_k, gen)
        if tk == T.BAR_T:
            break
        out.append(tk)
        if T.is_pos(tk):
            cur_pos, last_note, state = tk - T.POS0, -1, "pos"
        elif T.is_note(tk):
            last_note, state = tk - T.NOTE0, "note"
        else:
            state = "dv"
        if len(window) + len(hdr) + len(out) >= model.c.ctx - 1:
            break
        logits, _, caches = model(torch.tensor([[tk]], device=dev), caches=caches)
        logits = logits[0, -1]
    # un evento a medias (POS sin nota, NOTE sin DV) se descarta al decodificar (bar_events lo ignora)
    return out


def compose(model, meta, sections, mood, seed=None, temperature=0.9, top_k=40, strict=True, progress=None):
    """Mismo contrato que awegpt_pc.build(): devuelve (lanes, tempos, total_ticks)."""
    gen = torch.Generator().manual_seed(seed if seed is not None else random.randrange(2 ** 31))
    budget = model.c.ctx - 440                           # hueco para cabecera + eventos del compás nuevo
    done, bars, tempos, t0 = [], [], [], 0               # done: tokens (cabecera+eventos) de cada compás
    total_bars = sum(s.bars for s in sections)
    for sec in sections:
        tempos.append((t0, sec.bpm))
        key_pc = sec.key % 12
        for b in range(sec.bars):
            root, _ = chord(sec, b)
            off, major = (root - sec.key) % 12, sec.prog[b % len(sec.prog)][1] == "M"
            ref = T.chord_ref(key_pc, off)
            hdr = T.header(T.role_of(sec.name), int(round(sec.inten * (T.NINT - 1))), key_pc, sec.bpm,
                           T.mood_of(mood), off, major)
            # ventana: los compases previos que caben (siempre empieza en un BAR; lleva BOS si incluye el primero,
            # igual que en el entrenamiento, donde las ventanas parten del inicio de la canción o de un BAR)
            n_used, used = 0, 0
            for prev in reversed(done):
                if used + len(prev) > budget:
                    break
                used += len(prev)
                n_used += 1
            window = [tk for prev in done[len(done) - n_used:] for tk in prev]
            if n_used == len(done):
                window = [T.BOS] + window
            ev = generate_bar(model, window, hdr, ref, key_pc, major, meta, gen, temperature, top_k, strict)
            done.append(hdr + ev)
            bars.append((len(done) - 1, ref, T.bar_events(ev, ref)))
            if progress:
                progress(len(done), total_bars)
        t0 += sec.bars * BAR
    return T.tokens_to_lanes(bars), tempos, t0
