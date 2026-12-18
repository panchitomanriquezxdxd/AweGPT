import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
try:
    import torch
    import awegpt_lm as L
except ImportError:             # sin torch estos tests se saltan
    torch = None
import awegpt_pc as pc
import awegpt_tokens as T


@unittest.skipIf(torch is None, "PyTorch no instalado")
class LM(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.manual_seed(0)
        cls.model = L.AweLM(L.LMConfig(d=32, layers=2, heads=2, ctx=1024)).eval()
        cls.secs = [pc.Section("intro", 2, 100, 50, pc.PROG_MINOR, 0.5), pc.Section("climax", 2, 150, 52, pc.PROG_DARK, 1.0)]

    def test_cache_kv_equivale_a_pasada_completa(self):
        ids = torch.randint(4, T.VOCAB, (1, 40))
        full, _, _ = self.model(ids)
        _, _, caches = self.model(ids[:, :39])
        inc, _, _ = self.model(ids[:, 39:], caches=caches)
        self.assertTrue(torch.allclose(full[0, -1], inc[0, -1], atol=1e-4))

    def test_gramatica_de_eventos_con_modelo_sin_entrenar(self):
        gen = torch.Generator().manual_seed(1)
        key_pc, off = 2, 0
        ref = T.chord_ref(key_pc, off)
        hdr = T.header(2, 5, key_pc, 120, 0, off, False)
        ev = L.generate_bar(self.model, [T.BOS], hdr, ref, key_pc, False, {}, gen, temperature=1.0, top_k=0)
        pos, state, last_note = -1, "start", -1
        for tk in ev:
            if T.is_pos(tk):
                self.assertGreater(tk - T.POS0, pos); self.assertIn(state, ("start", "dv"))
                pos, state, last_note = tk - T.POS0, "pos", -1
            elif T.is_note(tk):
                self.assertIn(state, ("pos", "dv")); self.assertGreater(tk - T.NOTE0, last_note)
                last_note, state = tk - T.NOTE0, "note"
            else:
                self.assertEqual(state, "note"); state = "dv"

    def test_restriccion_de_escala(self):
        key_pc, off = 2, 0
        ref = T.chord_ref(key_pc, off)
        m = L.note_mask(ref, key_pc, False, {}, strict=True)
        for inst in range(T.NI):
            if inst == T.DRUMS or inst in L.CHROMATIC_INSTS:
                continue
            for rel in range(T.NREL):
                if m[T.NOTE0 + inst * T.NREL + rel]:
                    pitch = rel - T.REL_OFF + ref
                    self.assertTrue((pitch - key_pc) % 12 in L.MINOR or (pitch - ref) % 12 in (0, 3, 7), pitch)
        free = L.note_mask(ref, key_pc, False, {}, strict=False)
        self.assertGreater(int(free.sum()), int(m.sum()))

    def test_compose_produce_midi_valido_y_reproducible(self):
        a, tempos, total = L.compose(self.model, {}, self.secs, "epic", seed=4)
        b, _, _ = L.compose(self.model, {}, self.secs, "epic", seed=4)
        self.assertEqual({k: v.notes for k, v in a.items()}, {k: v.notes for k, v in b.items()})
        self.assertEqual(total, 4 * pc.BAR)
        self.assertEqual([bpm for _, bpm in tempos], [100, 150])
        import contextlib, io
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(pc.check(pc.write_midi(a, tempos, os.path.join(d, "n.mid"))))

    def test_guardar_y_cargar(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.pt")
            L.save_model(self.model, p, {"ranges": {1: (30, 50)}})
            m2, meta = L.load_model(p)
            ids = torch.randint(4, T.VOCAB, (1, 10))
            self.assertTrue(torch.allclose(self.model(ids)[0], m2(ids)[0], atol=1e-5))
            self.assertEqual(meta["ranges"][1], (30, 50))


if __name__ == "__main__":
    unittest.main()
