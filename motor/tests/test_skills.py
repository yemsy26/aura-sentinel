import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agente import conocimiento


class Skills(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.dir = Path(self.t.name) / "skills"
        p = mock.patch.object(conocimiento, "SKILLS", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def test_sin_skills_guia_es_la_de_siempre(self):
        for tema in ("python", "juego", "web", "inexistente", "Bases de datos", ""):
            self.assertEqual(conocimiento.guia(tema), conocimiento._guia_aura(tema))
        self.dir.mkdir()
        self.assertEqual(conocimiento.guia("python"), conocimiento._guia_aura("python"))

    def test_skill_en_carpeta_y_en_archivo(self):
        (self.dir / "mi-estilo").mkdir(parents=True)
        (self.dir / "mi-estilo" / "SKILL.md").write_text("---\nname: x\ndescription: Estilo de mis webs\n---\nUsa azul.", encoding="utf-8")
        (self.dir / "otro.md").write_text("# Otro skill\nCuerpo.", encoding="utf-8")
        r = conocimiento.guia("mi-estilo")
        self.assertIn("Usa azul.", r)
        self.assertIn("mi-estilo: Estilo de mis webs", r)
        self.assertIn("otro: Otro skill", r)
        self.assertIn("Cuerpo.", conocimiento.guia("otro"))

    def test_skill_con_nombre_de_guia_no_la_sustituye(self):
        self.dir.mkdir()
        (self.dir / "python.md").write_text("Siempre usa tipos.", encoding="utf-8")
        r = conocimiento.guia("python")
        self.assertTrue(r.startswith(conocimiento._guia_aura("python")))
        self.assertIn("Siempre usa tipos.", r)

    def test_la_lista_aparece_en_cualquier_guia(self):
        self.dir.mkdir()
        (self.dir / "extra.md").write_text("Texto.", encoding="utf-8")
        self.assertIn("SKILLS DEL USUARIO", conocimiento.guia("web"))
        self.assertIn("extra", conocimiento.guia("tema-que-no-existe"))

    def test_nombres_hostiles_no_salen_de_la_carpeta(self):
        self.dir.mkdir()
        (self.dir.parent / "secreto.md").write_text("contenido-privado", encoding="utf-8")
        for tema in ("../secreto", "..\\secreto", "a/b", "SECRETO", "x" * 80):
            self.assertNotIn("contenido-privado", conocimiento.guia(tema))
        self.assertIsNone(conocimiento._skill("../secreto"))

    def test_skill_enorme_o_ilegible_no_rompe(self):
        self.dir.mkdir()
        (self.dir / "grande.md").write_text("a" * 100_000, encoding="utf-8")
        (self.dir / "binario.md").write_bytes(b"\xff\xfe\x00\x01 raro")
        self.assertLessEqual(len(conocimiento.guia("grande")), len(conocimiento._guia_aura("grande")) + conocimiento.MAX_SKILL + 400)
        self.assertIn("binario", conocimiento.guia("web"))
        (self.dir / "carpeta.md").mkdir()
        self.assertIsInstance(conocimiento.guia("web"), str)

    def test_el_prompt_y_los_esquemas_no_nombran_skills(self):
        from agente import esquemas, prompts
        self.assertNotIn("skill", Path(prompts.__file__).read_text(encoding="utf-8").lower())
        self.assertNotIn("skill", Path(esquemas.__file__).read_text(encoding="utf-8").lower())


if __name__ == "__main__":
    unittest.main()
