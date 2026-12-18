import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
import awegpt_pc as pc
import awegpt_tokens as T

EJ = os.path.join(os.path.dirname(__file__), "..", "pc", "ejemplo")


def decode_all(toks, secs):
    bars, i, bi = [], 1, 0
    for sec in secs:
        for _ in range(sec.bars):
            assert toks[i] == T.BAR_T
            h, i = toks[i:i + T.HEADER_LEN], i + T.HEADER_LEN
            j = i
            while toks[j] not in (T.BAR_T, T.EOS):
                j += 1
            hd = T.parse_header(h)
            ref = T.chord_ref(hd["key_pc"], hd["chord_off"])
            bars.append((bi, ref, T.bar_events(toks[i:j], ref)))
            i, bi = j, bi + 1
    return bars


class Tokens(unittest.TestCase):
    def test_vocab_consistente(self):
        self.assertEqual(T.VOCAB, T.DV0 + len(T.DURS) * T.NVEL)
        self.assertEqual(T.NOTE0 + T.NI * T.NREL, T.DV0)

    def test_ida_y_vuelta_sin_perder_notas(self):
        for preset, secs in pc.PRESETS.items():
            lanes, _, _ = pc.build(secs, 5)
            toks = T.encode_song(lanes, secs, preset)
            out = T.tokens_to_lanes(decode_all(toks, secs))
            for name, lane in lanes.items():
                a = sorted((n[0], n[2]) for n in lane.notes)
                b = sorted((n[0], n[2]) for n in out[name].notes)
                self.assertEqual(a, b, (preset, name))
            self.assertEqual(sum(len(l.bends) for l in lanes.values()), sum(len(l.bends) for l in out.values()))

    def test_tokens_en_rango_y_posiciones_crecientes(self):
        secs = pc.PRESETS["pibby"]
        lanes, _, _ = pc.build(secs, 2)
        toks = T.encode_song(lanes, secs, "pibby")
        self.assertTrue(all(0 <= t < T.VOCAB for t in toks))
        last = -1
        for t in toks:
            if t == T.BAR_T:
                last = -1
            elif T.is_pos(t):
                self.assertGreater(t - T.POS0, last)
                last = t - T.POS0

    def test_midi_ajeno_se_tokeniza(self):
        toks = T.midi_to_tokens(os.path.join(EJ, "awegpt_epic.mid"))
        self.assertIsNotNone(toks)
        self.assertEqual(toks[0], T.BOS)
        self.assertGreater(sum(1 for t in toks if t == T.BAR_T), 40)

    def test_midi_no_4_4_se_rechaza(self):
        from mido import MetaMessage, Message, MidiFile, MidiTrack
        import tempfile
        mid = MidiFile(ticks_per_beat=96); tr = MidiTrack(); mid.tracks.append(tr)
        tr += [MetaMessage("time_signature", numerator=3, denominator=4), Message("note_on", note=60, velocity=90, time=0),
               Message("note_off", note=60, time=96)]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "v.mid"); mid.save(p)
            self.assertIsNone(T.midi_to_tokens(p))


if __name__ == "__main__":
    unittest.main()
