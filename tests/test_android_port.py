"""Evita que el port Kotlin (android/.../ai/AweTokens.kt) y los assets ONNX se desincronicen del Python.
No ejecuta Kotlin (no hay SDK aquí): compara constantes, presets y paridad del ONNX con el checkpoint."""
import os, re, sys, unittest
ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "pc"))
import awegpt_pc as pc
import awegpt_tokens as T

KT = open(os.path.join(ROOT, "android/app/src/main/kotlin/com/awegpt/ai/AweTokens.kt"), encoding="utf-8").read()
ASSETS = os.path.join(ROOT, "android/app/src/main/assets")


def kconst(name):
    return int(re.search(rf"const val {name} = (-?\d+)\b", KT).group(1))


class KotlinPort(unittest.TestCase):
    def test_constantes(self):
        self.assertEqual(kconst("PPQ"), pc.PPQ); self.assertEqual(kconst("NI"), T.NI)
        self.assertEqual(kconst("NREL"), T.NREL); self.assertEqual(kconst("REL_OFF"), T.REL_OFF)
        self.assertEqual(kconst("NINT"), T.NINT); self.assertEqual(kconst("NBPM"), T.NBPM)
        self.assertEqual(kconst("NVEL"), T.NVEL); self.assertEqual(kconst("HEADER_LEN"), T.HEADER_LEN)
        self.assertIn("const val GRID = PPQ / 8", KT)
        self.assertIn("const val SCOOP_MIN_DUR = 16 * GRID", KT)
        self.assertEqual(T.SCOOP_MIN_DUR, 16 * T.GRID)

    def test_listas(self):
        durs = [int(x) for x in re.search(r"DURS = intArrayOf\(([^)]*)\)", KT).group(1).split(",")]
        self.assertEqual(durs, T.DURS)
        roles = re.search(r"ROLES = listOf\(([^)]*)\)", KT).group(1).replace('"', "").replace(" ", "").split(",")
        self.assertEqual(roles, T.ROLES)
        moods = re.search(r"MOODS = listOf\(([^)]*)\)", KT).group(1).replace('"', "").replace(" ", "").split(",")
        self.assertEqual(moods, T.MOODS)

    def test_offsets_y_vocab(self):
        # el orden de los bloques en Kotlin debe producir los mismos offsets que Python
        self.assertIn("const val SEC0 = 4", KT)
        for kt, py in (("INT0 = SEC0 + 7", len(T.ROLES) == 7), ("KEY0 = INT0 + NINT", 1), ("BPM0 = KEY0 + 12", 1),
                       ("MOOD0 = BPM0 + NBPM", 1), ("CHORD0 = MOOD0 + 4", len(T.MOODS) == 4),
                       ("POS0 = CHORD0 + 24", 1), ("NOTE0 = POS0 + POS_N", 1), ("DV0 = NOTE0 + NI * NREL", 1),
                       ("VOCAB = DV0 + 11 * NVEL", len(T.DURS) == 11)):
            self.assertIn(kt, KT); self.assertTrue(py)
        self.assertEqual(T.VOCAB, 1091)

    def test_presets_identicos(self):
        names = {"PROG_MINOR": "MINOR", "PROG_DARK": "DARK", "PROG_ROCK": "ROCK"}
        progs = {}
        for kn in ("MINOR", "DARK", "ROCK"):
            body = re.search(rf"private val {kn} = listOf\((.*)\)\s+//", KT).group(1)
            progs[kn] = [(int(a), b == "true") for a, b in re.findall(r"(\d+) to (true|false)", body)]
        for py, kn in names.items():
            self.assertEqual(progs[kn], [(o, q == "M") for o, q in getattr(pc, py)], py)
        for preset, secs in pc.PRESETS.items():
            block = re.search(rf'"{preset}" to listOf\((.*?)\n        \),', KT, re.S).group(1)
            found = re.findall(r'Sec\("([^"]+)", (\d+), (\d+), (\d+), (\w+), ([\d.]+)\)', block)
            self.assertEqual(len(found), len(secs), preset)
            for (n, bars, bpm, key, prog, inten), s in zip(found, secs):
                self.assertEqual((n, int(bars), int(bpm), int(key), float(inten)), (s.name, s.bars, s.bpm, s.key, s.inten))
                self.assertEqual(progs[prog], [(o, q == "M") for o, q in s.prog])

    def test_instrumentos(self):
        found = re.findall(r'Triple\("([^"]+)", (\d+), (\d+)\)', KT)
        self.assertEqual([(n, int(c), int(p)) for n, c, p in found], list(pc.INSTRUMENTS))


class Android9Compat(unittest.TestCase):
    """Comprobaciones estáticas de la compatibilidad con Android 9 (no compilan Kotlin: solo evitan regresiones obvias)."""
    APP = os.path.join(ROOT, "android/app/src/main")

    @staticmethod
    def read(*parts):
        with open(os.path.join(*parts), encoding="utf-8") as fh:
            return fh.read()

    def test_minsdk_cubre_android9(self):
        g = self.read(ROOT, "android/app/build.gradle.kts")
        self.assertLessEqual(int(re.search(r"minSdk = (\d+)", g).group(1)), 28)

    def test_manifest(self):
        m = self.read(self.APP, "AndroidManifest.xml")
        self.assertRegex(m, r'WRITE_EXTERNAL_STORAGE"\s+android:maxSdkVersion="28"')
        self.assertIn("android.permission.FOREGROUND_SERVICE", m)
        self.assertRegex(m, r'\.touch\.CaptureService"[^>]*foregroundServiceType="mediaProjection"')
        self.assertIn("${applicationId}.fileprovider", m)
        self.assertIn("@xml/file_paths", m)
        self.assertIn('path="Download/AweGPT/"', self.read(self.APP, "res/xml/file_paths.xml"))

    def test_fileprovider_coincide_con_el_codigo(self):
        main = self.read(self.APP, "kotlin/com/awegpt/MainActivity.kt")
        self.assertIn('"$packageName.fileprovider"', main)

    def test_apis_nuevas_solo_con_guarda(self):
        main = self.read(self.APP, "kotlin/com/awegpt/MainActivity.kt")
        # MediaStore.Downloads es API 29: solo dentro de saveViaMediaStore, que se llama bajo SDK_INT >= 29
        self.assertIn("if (Build.VERSION.SDK_INT >= 29) saveViaMediaStore", main)
        body = main.split("private fun saveViaMediaStore", 1)[1].split("private fun saveViaFile", 1)[0]
        self.assertIn("MediaStore.Downloads", body)
        self.assertEqual(main.count("MediaStore.Downloads.EXTERNAL_CONTENT_URI"), 1)
        # takeScreenshot es API 30: solo en systemScreenshot (@RequiresApi) y screenshot() elige según la versión
        svc = self.read(self.APP, "kotlin/com/awegpt/touch/AweTouchService.kt")
        self.assertRegex(svc, r"@RequiresApi\(Build\.VERSION_CODES\.R\)\s+private suspend fun systemScreenshot")
        self.assertIn("if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) systemScreenshot() else projectionScreenshot()", svc)
        self.assertEqual(svc.count("takeScreenshot("), 1)

    def test_servicio_de_captura(self):
        sc = self.read(self.APP, "kotlin/com/awegpt/touch/ScreenCapture.kt")
        self.assertIn("FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION", sc)
        # startForeground antes de pedir la proyección (Android 10 lo exige)
        self.assertLess(sc.index("goForeground()\n"), sc.index("mgr.getMediaProjection"))


class OnnxAssets(unittest.TestCase):
    def test_assets_coinciden_con_el_checkpoint(self):
        try:
            import numpy as np, onnxruntime as ort, torch, awegpt_lm as L
        except ImportError:
            self.skipTest("faltan torch/onnxruntime")
        ck = os.path.join(ROOT, "ml", "checkpoints", "awe_base.pt")
        model, meta = L.load_model(ck)
        pre = ort.InferenceSession(os.path.join(ASSETS, "awe_prefill.onnx"), providers=["CPUExecutionProvider"])
        stp = ort.InferenceSession(os.path.join(ASSETS, "awe_step.onnx"), providers=["CPUExecutionProvider"])
        seq = torch.randint(4, T.VOCAB, (1, 30))
        ref = model(seq)[0]
        lg, past = pre.run(None, {"ids": seq[:, :25].numpy()})
        self.assertLess(abs(lg[0] - ref[0, 24].detach().numpy()).max(), 1e-3)
        for t in range(25, 30):
            lg, past = stp.run(None, {"ids": seq[:, t:t + 1].numpy(), "past": past})
        self.assertLess(abs(lg[0] - ref[0, 29].detach().numpy()).max(), 1e-3,
                        "awe_*.onnx desactualizado: python ml/export_onnx.py --model ml/checkpoints/awe_base.pt --out android/app/src/main/assets")
        import json
        with open(os.path.join(ASSETS, "awe_meta.json"), encoding="utf-8") as fh:
            m = json.load(fh)
        self.assertEqual((m["vocab"], m["layers"], m["heads"], m["ctx"]), (T.VOCAB, model.c.layers, model.c.heads, model.c.ctx))


if __name__ == "__main__":
    unittest.main()
