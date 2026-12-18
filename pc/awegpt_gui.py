#!/usr/bin/env python3
"""
awegpt_gui.py - ventana de AweGPT (tkinter, sin dependencias extra). Es lo que abre el .exe con doble clic.

  Componer      preset, motor (reglas / IA neuronal), semilla, creatividad, stems -> .mid reales
  Chat          habla con AweGPT (necesita clave de Anthropic); él mismo puede componer por ti
  Personalidad  edita el texto que define cómo habla el chat (se guarda en tu carpeta de usuario)

    python pc/awegpt_gui.py        (o  python pc/awegpt_pc.py --gui)
"""
import os
import queue
import random
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import awegpt_chat as chat_mod  # noqa: E402
import awegpt_core as core      # noqa: E402
import awegpt_pc as pc          # noqa: E402

APP_DIR = os.path.join(os.path.expanduser("~"), "AweGPT")
USER_PERSONA = os.path.join(APP_DIR, "persona.md")
ENGINES = {"IA neuronal (modelo entrenado)": "neural", "Reglas (rápido, sin IA)": "rules"}


def open_path(path):
    if sys.platform.startswith("win"):
        os.startfile(path)                                  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AweGPT")
        self.geometry("760x620")
        self.minsize(680, 540)
        os.makedirs(APP_DIR, exist_ok=True)
        self.out_dir = tk.StringVar(value=os.path.join(APP_DIR, "salida"))
        self.q = queue.Queue()                              # los hilos hablan con la ventana solo por aquí
        self.chat = None
        self.last = None
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self._tab_compose(nb)
        self._tab_chat(nb)
        self._tab_persona(nb)
        self.after(100, self._pump)

    # ───────── cola de eventos hilo -> UI ─────────
    def _pump(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        self.after(100, self._pump)

    def ui(self, fn):
        self.q.put(fn)

    # ───────── Componer ─────────
    def _tab_compose(self, nb):
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="Componer")
        self.preset = tk.StringVar(value="epic")
        self.engine = tk.StringVar(value=next(iter(ENGINES)))
        self.seed = tk.StringVar()
        self.temp = tk.DoubleVar(value=0.9)
        self.free = tk.BooleanVar(value=False)
        self.stems = tk.BooleanVar(value=True)
        ok, why = core.neural_available(pc.DEFAULT_MODEL)
        self.neural_ok = ok
        if not ok:
            self.engine.set("Reglas (rápido, sin IA)")

        g = ttk.Frame(f)
        g.pack(fill="x")
        g.columnconfigure(1, weight=1)
        rows = [("Estilo", ttk.Combobox(g, textvariable=self.preset, values=list(pc.PRESETS), state="readonly")),
                ("Motor", ttk.Combobox(g, textvariable=self.engine, values=list(ENGINES), state="readonly"))]
        for i, (label, w) in enumerate(rows):
            ttk.Label(g, text=label).grid(row=i, column=0, sticky="w", pady=4)
            w.grid(row=i, column=1, sticky="ew", padx=8)
        ttk.Label(g, text="Semilla").grid(row=2, column=0, sticky="w", pady=4)
        sf = ttk.Frame(g)
        sf.grid(row=2, column=1, sticky="w", padx=8)
        ttk.Entry(sf, textvariable=self.seed, width=10).pack(side="left")
        ttk.Button(sf, text="🎲", width=3, command=lambda: self.seed.set(str(random.randrange(1, 10000)))).pack(side="left", padx=4)
        ttk.Label(sf, text="(vacía = al azar; misma semilla = misma canción)").pack(side="left")
        ttk.Label(g, text="Creatividad").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Scale(g, from_=0.3, to=1.3, variable=self.temp, orient="horizontal").grid(row=3, column=1, sticky="ew", padx=8)
        ttk.Checkbutton(g, text="Un .mid por instrumento (stems)", variable=self.stems).grid(row=4, column=1, sticky="w", padx=8)
        ttk.Checkbutton(g, text="IA sin restricción de escala (más arriesgada)", variable=self.free).grid(row=5, column=1, sticky="w", padx=8)
        ttk.Label(g, text="Carpeta").grid(row=6, column=0, sticky="w", pady=4)
        df = ttk.Frame(g)
        df.grid(row=6, column=1, sticky="ew", padx=8)
        df.columnconfigure(0, weight=1)
        ttk.Entry(df, textvariable=self.out_dir).grid(row=0, column=0, sticky="ew")
        ttk.Button(df, text="…", width=3, command=self._pick_dir).grid(row=0, column=1, padx=4)

        if not ok:
            ttk.Label(f, foreground="#a15c00", wraplength=700,
                      text=f"La IA neuronal no está disponible: {why}. Se usará el generador por reglas.").pack(anchor="w", pady=(8, 0))

        bf = ttk.Frame(f)
        bf.pack(fill="x", pady=10)
        self.btn = ttk.Button(bf, text="Componer", command=self._compose)
        self.btn.pack(side="left")
        self.btn_folder = ttk.Button(bf, text="Abrir carpeta", command=lambda: open_path(self.out_dir.get()), state="disabled")
        self.btn_folder.pack(side="left", padx=6)
        self.btn_play = ttk.Button(bf, text="Abrir el .mid (FL Studio)", command=lambda: open_path(self.last["path"]), state="disabled")
        self.btn_play.pack(side="left")
        self.bar = ttk.Progressbar(f, mode="determinate")
        self.bar.pack(fill="x")
        self.log = scrolledtext.ScrolledText(f, height=12, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True, pady=(8, 0))

    def _pick_dir(self):
        d = filedialog.askdirectory(initialdir=self.out_dir.get())
        if d:
            self.out_dir.set(d)

    def _log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _compose(self):
        seed = self.seed.get().strip()
        if seed and not seed.isdigit():
            return messagebox.showerror("AweGPT", "La semilla debe ser un número entero.")
        args = dict(preset=self.preset.get(), out_dir=self.out_dir.get(), engine=ENGINES[self.engine.get()],
                    seed=seed or None, temperature=self.temp.get(), strict=not self.free.get(), stems=self.stems.get())
        self.btn.configure(state="disabled")
        self.bar.configure(value=0)
        self._log(f"Componiendo «{args['preset']}» con {self.engine.get()}…")

        def work():
            try:
                res = core.compose_files(progress=lambda i, n: self.ui(lambda: self.bar.configure(value=100 * i / n)), **args)
                self.ui(lambda: self._done(res))
            except Exception as e:                           # se muestra, no se traga
                self.ui(lambda: (self._log(f"ERROR: {e}"), self.btn.configure(state="normal")))
        threading.Thread(target=work, daemon=True).start()

    def _done(self, r):
        self.last = r
        self.bar.configure(value=100)
        self.btn.configure(state="normal")
        self.btn_folder.configure(state="normal")
        self.btn_play.configure(state="normal")
        if r.get("aviso"):
            self._log("AVISO: " + r["aviso"])
        self._log(f"Listo ({r['engine']}, semilla {r['seed']}): {r['bars']} compases, {r['notes']} notas, "
                  f"BPM {r['bpm_changes']}, MIDI {'válido' if r['valid'] else 'CON PROBLEMAS'}.\n  {r['path']}"
                  + (f"\n  + {len(r['files']) - 1} stems" if len(r["files"]) > 1 else ""))

    # ───────── Chat ─────────
    def _tab_chat(self, nb):
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="Chat")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Clave de Anthropic").pack(side="left")
        self.key = tk.StringVar(value=os.environ.get("ANTHROPIC_API_KEY", ""))
        ttk.Entry(top, textvariable=self.key, show="•", width=44).pack(side="left", padx=8)
        ttk.Label(top, text="(solo en memoria; no se guarda)").pack(side="left")
        self.chat_log = scrolledtext.ScrolledText(f, state="disabled", wrap="word")
        self.chat_log.pack(fill="both", expand=True, pady=8)
        bf = ttk.Frame(f)
        bf.pack(fill="x")
        bf.columnconfigure(0, weight=1)
        self.msg = tk.StringVar()
        e = ttk.Entry(bf, textvariable=self.msg)
        e.grid(row=0, column=0, sticky="ew")
        e.bind("<Return>", lambda _: self._send())
        self.send_btn = ttk.Button(bf, text="Enviar", command=self._send)
        self.send_btn.grid(row=0, column=1, padx=6)

    def _chat_add(self, who, text):
        self.chat_log.configure(state="normal")
        self.chat_log.insert("end", f"{who}: {text}\n\n")
        self.chat_log.see("end")
        self.chat_log.configure(state="disabled")

    def _send(self):
        text = self.msg.get().strip()
        if not text:
            return
        if self.chat is None:
            key = self.key.get().strip()
            if not key:
                return messagebox.showinfo("AweGPT", "Pega tu clave de API de Anthropic para chatear.")
            try:
                import anthropic
            except ImportError:
                return messagebox.showerror("AweGPT", "Esta versión no incluye el SDK de Anthropic.")
            persona = USER_PERSONA if os.path.exists(USER_PERSONA) else chat_mod.DEFAULT_PERSONA
            self.chat = chat_mod.Chat(client=anthropic.Anthropic(api_key=key), persona_path=persona,
                                      out_dir=self.out_dir.get())
        self.msg.set("")
        self.send_btn.configure(state="disabled")
        self._chat_add("tú", text)

        def work():
            try:
                out = self.chat.send(text)
            except Exception as e:
                out = f"(error: {e})"
                if "auth" in str(e).lower() or "401" in str(e):
                    self.chat = None                         # clave mala: se vuelve a pedir
            self.ui(lambda: (self._chat_add("AweGPT", out), self.send_btn.configure(state="normal")))
        threading.Thread(target=work, daemon=True).start()

    # ───────── Personalidad ─────────
    def _tab_persona(self, nb):
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="Personalidad")
        ttk.Label(f, wraplength=700, text="Este texto define cómo habla y qué sabe el chat. Edítalo y pulsa Guardar; "
                  "se aplica al abrir un chat nuevo (reinicia la ventana). Se guarda en tu carpeta de usuario, "
                  "el original no se toca.").pack(anchor="w")
        self.persona = scrolledtext.ScrolledText(f, wrap="word")
        self.persona.pack(fill="both", expand=True, pady=8)
        path = USER_PERSONA if os.path.exists(USER_PERSONA) else chat_mod.DEFAULT_PERSONA
        self.persona.insert("1.0", chat_mod.load_persona(path))
        bf = ttk.Frame(f)
        bf.pack(fill="x")
        ttk.Button(bf, text="Guardar", command=self._save_persona).pack(side="left")
        ttk.Button(bf, text="Restaurar original", command=self._reset_persona).pack(side="left", padx=6)

    def _save_persona(self):
        with open(USER_PERSONA, "w", encoding="utf-8") as fh:
            fh.write(self.persona.get("1.0", "end").strip() + "\n")
        messagebox.showinfo("AweGPT", f"Guardado en {USER_PERSONA}\nReinicia AweGPT para usarla en el chat.")

    def _reset_persona(self):
        if os.path.exists(USER_PERSONA):
            os.remove(USER_PERSONA)
        self.persona.delete("1.0", "end")
        self.persona.insert("1.0", chat_mod.load_persona(chat_mod.DEFAULT_PERSONA))


def run():
    App().mainloop()


if __name__ == "__main__":
    run()
