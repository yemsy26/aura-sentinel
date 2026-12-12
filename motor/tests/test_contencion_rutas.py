import tempfile
import unittest
from pathlib import Path

from agente import conocimiento
from agente.herramientas import Herramientas


class Contencion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.proyecto, self.ajeno = base / "proyecto", base / "ajeno"
        self.proyecto.mkdir()
        self.ajeno.mkdir()
        (self.ajeno / "roto.py").write_text("def (:\n", encoding="utf-8")
        (self.ajeno / "secreto.md").write_text("CONTENIDO-AJENO", encoding="utf-8")
        self.h = Herramientas(self.proyecto, max_chars=8000, timeout=30)

    def test_verificar_no_sale_del_proyecto(self):
        for ruta in ("../ajeno", str(self.ajeno)):
            with self.assertRaisesRegex(ValueError, "fuera del proyecto"):
                self.h.verificar_cmd(ruta)

    def test_guia_no_lee_archivos_fuera_de_sus_carpetas(self):
        # relpath no sirve entre unidades distintas; la ruta absoluta sirve siempre
        tema = (self.ajeno / "secreto").as_posix()
        self.assertNotIn("CONTENIDO-AJENO", conocimiento.guia(tema))
        self.assertNotIn("CONTENIDO-AJENO", self.h.guia(tema))


if __name__ == "__main__":
    unittest.main()
