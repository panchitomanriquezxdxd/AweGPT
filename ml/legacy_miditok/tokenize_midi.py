"""
Fase 3 - tokenizador (REMI, MidiTok >= 3.0). SIN PROBAR en este entorno: la API de MidiTok
cambia entre versiones; ajusta los imports si tu versión difiere.

    pip install miditok torch transformers
    python tokenize_midi.py --data data/midi --out runs/tok --vocab-size 2000

Resolución: 8 posiciones por negra en los primeros 4 tiempos (= 1/32) y 4 después (1/16), de modo
que los arpegios 1/32 estilo Awe se representan sin perder rejilla.
Tokens especiales propios: sección y mood, para condicionar la generación.
"""
import argparse
from pathlib import Path
from miditok import REMI, TokenizerConfig

SECTION_TOKENS = ["<INTRO>", "<BUILD>", "<DUELO>", "<BREAK>", "<CLIMAX>", "<OUTRO>",
                  "<MOOD:EPIC>", "<MOOD:PIBBY>", "<MOOD:ROCK>", "<KEY+2>", "<KEY+3>"]


def make_tokenizer() -> REMI:
    cfg = TokenizerConfig(
        num_velocities=8,
        use_tempos=True, num_tempos=48, tempo_range=(60, 200),
        use_time_signatures=True,
        use_programs=True, one_token_stream_for_programs=True,
        use_pitch_bends=True,
        beat_res={(0, 4): 8, (4, 12): 4},
        special_tokens=["PAD", "BOS", "EOS", "MASK"] + SECTION_TOKENS,
    )
    return REMI(cfg)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--vocab-size", type=int, default=2000, help="0 = sin BPE")
    a = ap.parse_args()

    files = sorted(Path(a.data).rglob("*.mid")) + sorted(Path(a.data).rglob("*.midi"))
    print(f"{len(files)} archivos MIDI")
    tok = make_tokenizer()
    if a.vocab_size:
        tok.train(vocab_size=a.vocab_size, files_paths=files)   # BPE: secuencias ~3-5x más cortas
    Path(a.out).mkdir(parents=True, exist_ok=True)
    tok.save(Path(a.out) / "tokenizer.json")
    print("vocab:", len(tok))
