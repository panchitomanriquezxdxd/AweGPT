#!/usr/bin/env python3
"""
export_onnx.py - exporta el modelo a ONNX (con caché KV) para la app Android (ONNX Runtime Mobile).

    python ml/export_onnx.py --model ml/checkpoints/awe_base.pt --out android/app/src/main/assets

Genera `awe_prefill.onnx`, `awe_step.onnx` y `awe_meta.json` (registro por instrumento, pitches de batería, dimensiones).
Dos grafos con los mismos pesos:
  awe_prefill: ids[1,T] -> logits[1,V] (último token), present[L,2,1,H,T,Dh]            (sin caché previa)
  awe_step:    ids[1,1], past[L,2,1,H,P,Dh] -> logits[1,V], present[L,2,1,H,P+1,Dh]      (un token con caché)
La atención es explícita (máscara causal con desplazamiento P), así un solo grafo sirve para ambos usos.
Tras exportar se comprueba la paridad numérica con PyTorch y con onnxruntime en un bucle incremental.
"""
import argparse
import json
import math
import os
import sys

import numpy as np
import torch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pc"))
import awegpt_lm as L  # noqa: E402


class Step(torch.nn.Module):
    def __init__(self, m: L.AweLM, prefill: bool = False):
        super().__init__()
        self.m, self.prefill = m, prefill

    def forward(self, ids, past=None):
        m, c = self.m, self.m.c
        if self.prefill:                      # sin caché: evita pasar tensores de tamaño 0 desde Java
            past = torch.zeros(c.layers, 2, 1, c.heads, 0, c.d // c.heads)
        T_, P = ids.shape[1], past.shape[4]
        dh = c.d // c.heads
        x = m.tok(ids) + m.pos(torch.arange(P, P + T_).unsqueeze(0))
        i = torch.arange(T_).unsqueeze(1)
        j = torch.arange(P + T_).unsqueeze(0)
        mask = torch.zeros(T_, P + T_).masked_fill(j > i + P, float("-inf"))
        presents = []
        for li, blk in enumerate(m.blocks):
            q, k, v = blk.qkv(blk.ln1(x)).view(1, T_, 3, c.heads, dh).permute(2, 0, 3, 1, 4)
            k = torch.cat([past[li, 0], k], 2)
            v = torch.cat([past[li, 1], v], 2)
            att = torch.softmax((q @ k.transpose(-1, -2)) / math.sqrt(dh) + mask, -1)
            y = (att @ v).transpose(1, 2).reshape(1, T_, c.d)
            x = x + blk.proj(y)
            x = x + blk.fc2(torch.nn.functional.gelu(blk.fc1(blk.ln2(x))))
            presents.append(torch.stack([k, v]))
        logits = m.ln_f(x[:, -1]) @ m.tok.weight.T
        return logits, torch.stack(presents)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    model, meta = L.load_model(a.model)
    c = model.c
    dh = c.d // c.heads
    os.makedirs(a.out, exist_ok=True)
    kw = {"dynamo": False} if "dynamo" in torch.onnx.export.__code__.co_varnames else {}
    pre_path, step_path = os.path.join(a.out, "awe_prefill.onnx"), os.path.join(a.out, "awe_step.onnx")
    ids = torch.randint(4, c.vocab, (1, 12))
    torch.onnx.export(Step(model, True).eval(), (ids,), pre_path, input_names=["ids"],
                      output_names=["logits", "present"], dynamic_axes={"ids": {1: "T"}, "present": {4: "S"}},
                      opset_version=17, **kw)
    past = torch.randn(c.layers, 2, 1, c.heads, 5, dh)
    torch.onnx.export(Step(model).eval(), (ids[:, :1], past), step_path, input_names=["ids", "past"],
                      output_names=["logits", "present"],
                      dynamic_axes={"past": {4: "P"}, "present": {4: "S"}}, opset_version=17, **kw)

    # ---- paridad: PyTorch (modelo original) vs onnxruntime, prefill + 20 pasos incrementales ----
    import onnxruntime as ort
    pre = ort.InferenceSession(pre_path, providers=["CPUExecutionProvider"])
    stp = ort.InferenceSession(step_path, providers=["CPUExecutionProvider"])
    seq = torch.randint(4, c.vocab, (1, 60))
    split = 40
    ref_logits, _, _ = model(seq)
    lg, past_np = pre.run(None, {"ids": seq[:, :split].numpy()})
    worst = float(np.abs(lg[0] - ref_logits[0, split - 1].detach().numpy()).max())
    for t in range(split, 60):
        lg, past_np = stp.run(None, {"ids": seq[:, t:t + 1].numpy(), "past": past_np})
        worst = max(worst, float(np.abs(lg[0] - ref_logits[0, t].detach().numpy()).max()))
    print(f"paridad máx |Δlogit| = {worst:.2e}")
    if worst > 1e-3:
        sys.exit("el ONNX no coincide con PyTorch: no se publica")

    meta_out = dict(layers=c.layers, heads=c.heads, head_dim=dh, ctx=c.ctx, vocab=c.vocab,
                    ranges={str(k): list(v) for k, v in (meta.get("ranges") or {}).items()},
                    drum_pitches=meta.get("drum_pitches"), trained_on=meta.get("trained_on"),
                    params=meta.get("params"))
    with open(os.path.join(a.out, "awe_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta_out, f, ensure_ascii=False, indent=1)
    print(f"ok: awe_prefill.onnx + awe_step.onnx ({(os.path.getsize(pre_path) + os.path.getsize(step_path)) / 1e6:.1f} MB) + awe_meta.json")


if __name__ == "__main__":
    main()
