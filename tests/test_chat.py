import json, os, sys, tempfile, unittest
from types import SimpleNamespace as NS
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
import awegpt_chat as C


class FakeClient:
    """Sustituye a anthropic.Anthropic: devuelve respuestas guionizadas y guarda lo que recibe."""
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


def text(t): return NS(type="text", text=t)
def tool(id_, name, inp): return NS(type="tool_use", id=id_, name=name, input=inp)


class ChatTests(unittest.TestCase):
    def test_persona_cargada_y_con_limites(self):
        p = C.load_persona()
        self.assertIn("no** eres Awe", p)
        self.assertIn("compose_song", p)

    def test_flujo_herramienta_compone_de_verdad(self):
        with tempfile.TemporaryDirectory() as d:
            fake = FakeClient([
                NS(stop_reason="tool_use", content=[text("dale"), tool("t1", "compose_song", {"preset": "pibby", "seed": 3, "engine": "rules"})]),
                NS(stop_reason="end_turn", content=[text("listo, quedó en salida")]),
            ])
            chat = C.Chat(client=fake, out_dir=d, ckpt=os.path.join(d, "no-existe.pt"))
            out = chat.send("hazme un pibby")
            self.assertEqual(out, "listo, quedó en salida")
            res = [m for m in chat.messages if m["role"] == "user" and isinstance(m["content"], list)][0]["content"][0]
            self.assertFalse(res["is_error"])
            info = json.loads(res["content"])
            self.assertTrue(info["valid"])
            self.assertEqual(info["engine"], "rules")
            self.assertTrue(os.path.exists(os.path.join(d, info["files"][0])))
            self.assertIn("system", fake.calls[0]); self.assertEqual(fake.calls[0]["tools"], C.TOOLS)

    def test_neural_sin_checkpoint_cae_a_reglas_y_avisa(self):
        with tempfile.TemporaryDirectory() as d:
            chat = C.Chat(client=FakeClient([]), out_dir=d, ckpt=os.path.join(d, "no.pt"))
            res = chat.tool_compose("epic", seed=1, engine="neural", stems=False)
            self.assertEqual(res["engine"], "rules")
            self.assertIn("aviso", res)

    def test_check_no_sale_de_la_carpeta_de_salida(self):
        with tempfile.TemporaryDirectory() as d:
            chat = C.Chat(client=FakeClient([]), out_dir=d)
            out, err = chat.run_tool("check_midi", {"file": "../../etc/passwd"})
            self.assertTrue(err); self.assertIn("fuera", out)

    def test_error_de_herramienta_llega_al_modelo(self):
        with tempfile.TemporaryDirectory() as d:
            chat = C.Chat(client=FakeClient([]), out_dir=d)
            out, err = chat.run_tool("compose_song", {"preset": "inexistente"})
            self.assertTrue(err)
            self.assertTrue(chat.run_tool("otra", {})[1])


class CoreTests(unittest.TestCase):
    def test_compose_files_reglas_y_progreso(self):
        import awegpt_core as core
        with tempfile.TemporaryDirectory() as d:
            r = core.compose_files("rock", d, "rules", seed=2, stems=False)
            self.assertTrue(r["valid"]); self.assertTrue(os.path.exists(r["path"]))

    def test_neural_sin_checkpoint_avisa(self):
        import awegpt_core as core
        with tempfile.TemporaryDirectory() as d:
            r = core.compose_files("rock", d, "neural", seed=2, stems=False, ckpt=os.path.join(d, "x.pt"))
            self.assertEqual(r["engine"], "rules"); self.assertIn("aviso", r)


if __name__ == "__main__":
    unittest.main()
