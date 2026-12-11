import json
import tempfile
import unittest
from pathlib import Path

from agente import conocimiento
from agente import extensiones as ex


class ExtensionesTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.raiz = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def test_vacio(self):
        r = ex.listar(self.raiz)
        self.assertEqual((r["mcp"], r["skills"]), ([], []))
        self.assertTrue(r["catalogo"])

    def test_agregar_activar_quitar_mcp(self):
        ex.mcp_agregar({"nombre": "web", "command": "uvx", "args": ["mcp-server-fetch"], "env": {"K": "secreto"}}, self.raiz)
        m = ex.listar(self.raiz)["mcp"][0]
        self.assertEqual((m["nombre"], m["activo"], m["claves"]), ("web", True, ["K"]))
        self.assertNotIn("secreto", json.dumps(ex.listar(self.raiz)))  # los valores nunca salen
        ex.mcp_activar("web", False, self.raiz)
        self.assertFalse(ex.listar(self.raiz)["mcp"][0]["activo"])
        configurados, _ = __import__("agente.mcp_cliente", fromlist=["x"]).configurados(self.raiz / "mcp.json")
        self.assertEqual(configurados, {})  # el motor respeta «disabled»
        ex.mcp_activar("web", True, self.raiz)
        ex.mcp_quitar("web", self.raiz)
        self.assertEqual(ex.listar(self.raiz)["mcp"], [])

    def test_catalogo_oculta_los_ya_agregados(self):
        ex.mcp_agregar({"nombre": "web", "command": "uvx"}, self.raiz)
        self.assertNotIn("web", [c["nombre"] for c in ex.listar(self.raiz)["catalogo"]])

    def test_respeta_lo_existente(self):
        (self.raiz / "mcp.json").write_text(json.dumps({"mcpServers": {"mio": {"command": "x", "otro": 1}}}), encoding="utf-8")
        ex.mcp_agregar({"nombre": "web", "command": "uvx"}, self.raiz)
        datos = json.loads((self.raiz / "mcp.json").read_text(encoding="utf-8"))
        self.assertEqual(datos["mcpServers"]["mio"], {"command": "x", "otro": 1})
        with self.assertRaises(ValueError):
            ex.mcp_agregar({"nombre": "mio", "command": "y"}, self.raiz)

    def test_no_pisa_un_mcp_json_ilegible(self):
        (self.raiz / "mcp.json").write_text("{roto", encoding="utf-8")
        with self.assertRaises(ValueError):
            ex.mcp_agregar({"nombre": "web", "command": "uvx"}, self.raiz)
        self.assertEqual((self.raiz / "mcp.json").read_text(encoding="utf-8"), "{roto")

    def test_validaciones(self):
        for malo in ({"nombre": "A", "command": "x"}, {"nombre": "a__b", "command": "x"}, {"nombre": "../a", "command": "x"},
                     {"nombre": "ok", "command": ""}, {"nombre": "ok", "command": "x", "args": "no"},
                     {"nombre": "ok", "command": "x", "env": {"a": 1}}):
            with self.assertRaises(ValueError, msg=malo):
                ex.mcp_agregar(malo, self.raiz)
        with self.assertRaises(ValueError):
            ex.skill_agregar("../x", "texto", self.raiz)

    def test_skills_el_motor_los_ve_y_deja_de_verlos(self):
        ex.skill_agregar("mi-guia", "# Mi guía\n\nCómo hago X.", self.raiz)
        s = ex.listar(self.raiz)["skills"][0]
        self.assertEqual((s["nombre"], s["descripcion"], s["activo"]), ("mi-guia", "Mi guía", True))
        viejo = conocimiento.SKILLS
        conocimiento.SKILLS = self.raiz / "skills"
        try:
            self.assertIn("mi-guia", conocimiento._lista_skills())
            ex.skill_activar("mi-guia", False, self.raiz)
            self.assertEqual(conocimiento._lista_skills(), "")
            self.assertFalse(ex.listar(self.raiz)["skills"][0]["activo"])
            ex.skill_activar("mi-guia", True, self.raiz)
            self.assertIn("mi-guia", conocimiento._lista_skills())
        finally:
            conocimiento.SKILLS = viejo
        ex.skill_quitar("mi-guia", self.raiz)
        self.assertEqual(ex.listar(self.raiz)["skills"], [])

    def test_skill_de_carpeta_se_activa_pero_no_se_borra(self):
        (self.raiz / "skills" / "con-recursos").mkdir(parents=True)
        (self.raiz / "skills" / "con-recursos" / "SKILL.md").write_text("# Con recursos", encoding="utf-8")
        ex.skill_activar("con-recursos", False, self.raiz)
        self.assertTrue((self.raiz / "skills" / "_desactivados" / "con-recursos" / "SKILL.md").is_file())
        with self.assertRaises(ValueError):
            ex.skill_quitar("con-recursos", self.raiz)

    def test_skill_demasiado_largo_o_repetido(self):
        with self.assertRaises(ValueError):
            ex.skill_agregar("largo", "x" * (ex.MAX_SKILL + 1), self.raiz)
        ex.skill_agregar("uno", "a", self.raiz)
        with self.assertRaises(ValueError):
            ex.skill_agregar("uno", "b", self.raiz)


if __name__ == "__main__":
    unittest.main()
