import contextlib, io, os, sys, tempfile, unittest
from collections import defaultdict
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
import awegpt_pc as pc
from mido import MidiFile

EJ = os.path.join(os.path.dirname(__file__), "..", "pc", "ejemplo")


def same_pitch_overlaps(path):
    n = 0
    for tr in MidiFile(path).tracks:
        open_ = defaultdict(int)
        for m in tr:
            if m.type == "note_on" and m.velocity > 0:
                n += open_[(m.channel, m.note)] > 0
                open_[(m.channel, m.note)] += 1
            elif m.type in ("note_off", "note_on"):
                open_[(m.channel, m.note)] -= 1
    return n


def quiet_check(p):
    with contextlib.redirect_stdout(io.StringIO()):
        return pc.check(p)


class Generator(unittest.TestCase):
    def test_presets_validos_y_sin_solapes(self):
        for preset in pc.PRESETS:
            for seed in (1, 7):
                lanes, tempos, _ = pc.build(pc.PRESETS[preset], seed)
                with tempfile.TemporaryDirectory() as d:
                    p = pc.write_midi(lanes, tempos, os.path.join(d, "x.mid"))
                    self.assertTrue(quiet_check(p), (preset, seed))
                    self.assertEqual(same_pitch_overlaps(p), 0, (preset, seed))

    def test_check_detecta_solapes(self):
        # el bug original: dos note_on del mismo pitch sin note_off intermedio
        from mido import Message, MidiTrack
        mid = MidiFile(type=1, ticks_per_beat=96)
        tr = MidiTrack(); mid.tracks.append(tr)
        tr += [Message("note_on", note=60, velocity=80, time=0), Message("note_on", note=60, velocity=80, time=24),
               Message("note_off", note=60, time=6), Message("note_off", note=60, time=24)]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "o.mid"); mid.save(p)
            self.assertFalse(quiet_check(p))

    def test_lane_recorta_solapes_y_duplicados(self):
        L = pc.Lane("x", 1, 0)
        L.note(0, 30, 60, 80); L.note(24, 30, 60, 80); L.note(24, 10, 60, 90)
        L.normalize()
        self.assertEqual([(n[0], n[1]) for n in L.notes], [(0, 24), (24, 30)])

    def test_humanize_no_pierde_notas_y_sigue_valido(self):
        import random
        lanes, tempos, _ = pc.build(pc.PRESETS["epic"], 3)
        n0 = sum(l.nnotes for l in lanes.values())
        pc.humanize(lanes, random.Random(1))
        self.assertGreaterEqual(sum(l.nnotes for l in lanes.values()), .99 * n0)
        with tempfile.TemporaryDirectory() as d:
            p = pc.write_midi(lanes, tempos, os.path.join(d, "h.mid"))
            self.assertTrue(quiet_check(p))
            self.assertEqual(same_pitch_overlaps(p), 0)

    def test_scoop_armonia_una_sola_curva(self):
        L = pc.Lane("v", 5, 80)
        pc.scoop(L, 0, 300, 60, 100, harmony=[(63, 80)])
        self.assertEqual(len(L.bends), 8)       # 1 inicial + 6 de la rampa + 1 final, no el doble
        self.assertEqual(L.nnotes, 2)

    def test_ejemplos_del_repo_validos(self):
        for root, _, files in os.walk(EJ):
            for f in files:
                if f.endswith(".mid"):
                    self.assertTrue(quiet_check(os.path.join(root, f)), f)

    def test_render_sin_fl_se_rechaza(self):
        import subprocess
        r = subprocess.run([sys.executable, os.path.join(os.path.dirname(pc.__file__), "awegpt_pc.py"), "--render"],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--fl", r.stderr)


if __name__ == "__main__":
    unittest.main()
