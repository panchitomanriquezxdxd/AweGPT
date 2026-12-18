#!/usr/bin/env python3
"""
awegpt_chat.py - chat de AweGPT: un LLM (API de Anthropic) con la personalidad de pc/persona/awe.md que,
cuando le pides música, llama de verdad al generador del repo (motor neuronal o de reglas).

    export ANTHROPIC_API_KEY=sk-ant-...
    python pc/awegpt_chat.py                       # conversación
    python pc/awegpt_chat.py --once "hazme un tema épico a 150 bpm"
    python pc/awegpt_chat.py --persona mi_persona.md --out-dir salida

Variables: AWEGPT_CHAT_MODEL (por defecto claude-sonnet-5-5), AWEGPT_MODEL (checkpoint del motor neuronal).
La personalidad vive en un archivo de texto: edítalo para cambiar cómo habla y qué gustos tiene.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import awegpt_pc as pc  # noqa: E402

import awegpt_core as core  # noqa: E402

DEFAULT_PERSONA = core.resource("persona", "awe.md") if hasattr(sys, "_MEIPASS") else os.path.join(HERE, "persona", "awe.md")
DEFAULT_CHAT_MODEL = os.environ.get("AWEGPT_CHAT_MODEL", "claude-sonnet-5-5")
DEFAULT_CKPT = os.environ.get("AWEGPT_MODEL", pc.DEFAULT_MODEL)

TOOLS = [
    {
        "name": "compose_song",
        "description": "Genera una canción de FNF (MIDI multipista + un MIDI por instrumento). "
                       "engine='neural' usa el modelo de IA entrenado; 'rules' el generador por reglas.",
        "input_schema": {
            "type": "object",
            "properties": {
                "preset": {"type": "string", "enum": list(pc.PRESETS), "description": "estilo/forma de la canción"},
                "seed": {"type": "integer", "description": "semilla (misma semilla = misma canción)"},
                "engine": {"type": "string", "enum": ["neural", "rules"]},
                "temperature": {"type": "number", "description": "creatividad del motor neuronal, 0.5-1.2"},
                "stems": {"type": "boolean", "description": "escribir también un .mid por instrumento"},
            },
            "required": ["preset"],
        },
    },
    {
        "name": "check_midi",
        "description": "Valida un MIDI ya generado (notas colgadas, notas del mismo pitch solapadas, tempos).",
        "input_schema": {"type": "object", "properties": {"file": {"type": "string"}}, "required": ["file"]},
    },
]


def load_persona(path: str = DEFAULT_PERSONA) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


class Chat:
    def __init__(self, client=None, persona_path: str = DEFAULT_PERSONA, out_dir: str = "salida",
                 model: str = DEFAULT_CHAT_MODEL, ckpt: str = DEFAULT_CKPT, max_tool_rounds: int = 6):
        if client is None:
            try:
                import anthropic
            except ImportError:
                raise SystemExit("falta el SDK:  pip install anthropic")
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise SystemExit("define ANTHROPIC_API_KEY para hablar con AweGPT")
            client = anthropic.Anthropic()
        self.client, self.model, self.ckpt = client, model, ckpt
        self.system = load_persona(persona_path)
        self.out_dir = os.path.abspath(out_dir)
        self.messages: list = []
        self.max_tool_rounds = max_tool_rounds

    # ───────── herramientas ─────────
    def _safe_path(self, name: str) -> str:
        """Solo archivos dentro de out_dir (el modelo no debe poder leer cualquier ruta del disco)."""
        full = os.path.abspath(os.path.join(self.out_dir, name))
        if os.path.commonpath([full, self.out_dir]) != self.out_dir:
            raise ValueError("ruta fuera de la carpeta de salida")
        return full

    def tool_compose(self, preset, seed=None, engine=None, temperature=0.9, stems=True) -> dict:
        if preset not in pc.PRESETS:
            raise ValueError(f"preset desconocido: {preset}")
        engine = engine or ("neural" if core.neural_available(self.ckpt)[0] else "rules")
        res = core.compose_files(preset, self.out_dir, engine, seed, temperature, True, stems, self.ckpt)
        res["files"] = [os.path.relpath(f, self.out_dir) for f in res["files"]]
        res.pop("path")
        return res

    def tool_check(self, file) -> dict:
        path = self._safe_path(file)
        return dict(file=file, valid=core.quiet_check(path))

    def run_tool(self, name: str, args: dict):
        try:
            if name == "compose_song":
                return json.dumps(self.tool_compose(**args), ensure_ascii=False), False
            if name == "check_midi":
                return json.dumps(self.tool_check(**args), ensure_ascii=False), False
            return f"herramienta desconocida: {name}", True
        except Exception as e:                       # el modelo recibe el error y puede corregirse
            return f"error: {e}", True

    # ───────── conversación ─────────
    def send(self, text: str) -> str:
        self.messages.append({"role": "user", "content": text})
        for _ in range(self.max_tool_rounds):
            resp = self.client.messages.create(model=self.model, max_tokens=1500, system=self.system,
                                               tools=TOOLS, messages=self.messages)
            self.messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason != "tool_use":
                return "".join(b.text for b in resp.content if b.type == "text").strip()
            results = []
            for b in resp.content:
                if b.type == "tool_use":
                    out, err = self.run_tool(b.name, dict(b.input))
                    results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": err})
            self.messages.append({"role": "user", "content": results})
        return "(demasiadas llamadas a herramientas seguidas; vuelve a pedírmelo más concreto)"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--persona", default=DEFAULT_PERSONA, help="archivo de texto con la personalidad")
    ap.add_argument("--out-dir", default="salida")
    ap.add_argument("--model", default=DEFAULT_CHAT_MODEL, help="modelo de lenguaje del chat")
    ap.add_argument("--ckpt", default=DEFAULT_CKPT, help="checkpoint del motor neuronal de música")
    ap.add_argument("--once", metavar="TEXTO", help="un solo mensaje y salir")
    a = ap.parse_args()
    chat = Chat(persona_path=a.persona, out_dir=a.out_dir, model=a.model, ckpt=a.ckpt)
    if a.once:
        print(chat.send(a.once))
        return
    print("AweGPT listo. Escribe tu mensaje (Ctrl+C o 'salir' para terminar).")
    while True:
        try:
            msg = input("\ntú > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if msg.lower() in ("salir", "exit", "quit"):
            break
        if msg:
            print("\nawegpt >", chat.send(msg))


if __name__ == "__main__":
    main()
