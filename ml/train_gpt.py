"""
Fases 4 - preentrenamiento y ajuste fino (LoRA) de un GPT pequeño sobre tokens MIDI.
SIN PROBAR en este entorno (esqueleto). Requiere: torch transformers peft miditok

    # 1) preentrenar con un corpus grande de licencia clara (p. ej. Lakh MIDI)
    python train_gpt.py --tok runs/tok --data data/pretrain --out runs/base --epochs 5

    # 2) ajustar al estilo con tu corpus (transcripciones propias / MIDIs de fans)
    python train_gpt.py --tok runs/tok --data data/awe_style --out runs/awe \
           --init runs/base --lora --epochs 8 --lr 2e-4

Sobre los datos: entrenar para captar ESTILO (armonía, ritmo, forma), no para memorizar obras.
Pasa siempre el detector de plagio (compases idénticos a cualquier obra del corpus < 5 %).
"""
import argparse
from pathlib import Path
from miditok import REMI
from miditok.pytorch_data import DatasetMIDI, DataCollator
from transformers import GPT2Config, GPT2LMHeadModel, Trainer, TrainingArguments

ap = argparse.ArgumentParser()
ap.add_argument("--tok", required=True)
ap.add_argument("--data", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--init", default=None, help="checkpoint a continuar (ajuste fino)")
ap.add_argument("--lora", action="store_true")
ap.add_argument("--epochs", type=int, default=5)
ap.add_argument("--lr", type=float, default=3e-4)
ap.add_argument("--max-len", type=int, default=2048)
ap.add_argument("--batch", type=int, default=8)
a = ap.parse_args()

tok = REMI(params=Path(a.tok) / "tokenizer.json")
files = sorted(Path(a.data).rglob("*.mid")) + sorted(Path(a.data).rglob("*.midi"))

# Aumentos: transposición ±5 semitonos y tempo ±10 % (ver parámetros de DatasetMIDI en tu versión)
ds = DatasetMIDI(files, tok, max_seq_len=a.max_len,
                 bos_token_id=tok["BOS_None"], eos_token_id=tok["EOS_None"])
collator = DataCollator(tok.pad_token_id, copy_inputs_as_labels=True)

if a.init:
    model = GPT2LMHeadModel.from_pretrained(a.init)
else:   # ~30 M parámetros
    model = GPT2LMHeadModel(GPT2Config(vocab_size=len(tok), n_positions=a.max_len, n_embd=512,
                                       n_layer=8, n_head=8, bos_token_id=tok["BOS_None"],
                                       eos_token_id=tok["EOS_None"], pad_token_id=tok.pad_token_id))
if a.lora:
    from peft import LoraConfig, get_peft_model
    model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05,
                                             target_modules=["c_attn", "c_proj"], task_type="CAUSAL_LM"))
    model.print_trainable_parameters()

args = TrainingArguments(output_dir=a.out, num_train_epochs=a.epochs, learning_rate=a.lr,
                         per_device_train_batch_size=a.batch, gradient_accumulation_steps=4,
                         lr_scheduler_type="cosine", warmup_ratio=0.03, weight_decay=0.01,
                         bf16=True, logging_steps=50, save_strategy="epoch", report_to="none")
Trainer(model=model, args=args, train_dataset=ds, data_collator=collator).train()

if a.lora:
    model = model.merge_and_unload()
model.save_pretrained(a.out)
print("guardado en", a.out)
