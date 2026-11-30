"""git con accion="log" ignoraba «nombre» y daba el historial de la rama actual (m4216 git_conflicto: pidiendo «ajustes» salía
el de main y el modelo tenía que repetirlo con accion="otro")."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.herramientas import Herramientas, despachar

HAY_GIT = shutil.which("git") is not None
IDENTIDAD = {"GIT_AUTHOR_NAME": "Prueba", "GIT_AUTHOR_EMAIL": "prueba@local", "GIT_COMMITTER_NAME": "Prueba",
             "GIT_COMMITTER_EMAIL": "prueba@local"}


@unittest.skipUnless(HAY_GIT, "sin git")
class TestGitLogRama(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_gitlog_"))
        self.env = mock.patch.dict(os.environ, IDENTIDAD)
        self.env.start()
        self.h = Herramientas(self.dir)
        self.h.git("otro", comando="init -b main")
        self.guardar("main.py", "print(1)\n", "base")
        self.h.git("rama", nombre="ajustes")
        self.guardar("ajustes.txt", "a\n", "solo-en-ajustes")
        self.h.git("rama", nombre="main")
        self.guardar("main.py", "print(2)\n", "solo-en-main")

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def guardar(self, archivo: str, texto: str, mensaje: str):
        (self.dir / archivo).write_text(texto, encoding="utf-8")
        self.assertNotIn("exit=", self.h.git("commit", mensaje=mensaje))

    def assert_ramas(self, salida: str, estan: tuple, faltan: tuple):
        for texto in estan:
            self.assertIn(texto, salida)
        for texto in faltan:
            self.assertNotIn(texto, salida)

    def test_con_nombre_da_el_historial_de_esa_rama(self):
        self.assert_ramas(self.h.git("log", nombre="ajustes"), ("(ajustes) solo-en-ajustes", "base"), ("solo-en-main",))
        self.assert_ramas(self.h.git("log", nombre=" main "), ("solo-en-main", "base"), ("solo-en-ajustes",))

    def test_sin_nombre_sigue_siendo_la_rama_actual(self):
        for kw in ({}, {"nombre": ""}, {"nombre": None}):
            self.assert_ramas(self.h.git("log", **kw), ("solo-en-main", "base"), ("solo-en-ajustes",))

    def test_admite_otras_revisiones(self):
        self.assert_ramas(self.h.git("log", nombre="HEAD~1"), ("base",), ("solo-en-main",))
        self.assert_ramas(self.h.git("log", nombre="main..ajustes"), ("solo-en-ajustes",), ("base", "solo-en-main"))

    def test_con_ruta_se_limita_a_la_rama_y_al_archivo(self):
        salida = self.h.git("log", nombre="ajustes", ruta="ajustes.txt")
        self.assert_ramas(salida, ("solo-en-ajustes",), ("base", "solo-en-main"))

    def test_rama_que_no_existe_o_archivo_es_error_y_no_el_historial_actual(self):
        for nombre in ("no_existe", "main.py"):
            salida = self.h.git("log", nombre=nombre)
            self.assertTrue(salida.startswith("exit=128 git log"), salida)
            self.assert_ramas(salida, (nombre,), ("solo-en-main", "solo-en-ajustes"))

    def test_rama_llamada_como_un_archivo(self):
        self.h.git("otro", comando="branch main.py ajustes")
        self.assert_ramas(self.h.git("log", nombre="main.py"), ("solo-en-ajustes",), ("solo-en-main",))

    def test_nombre_nunca_es_una_opcion(self):
        antes = list(self.h.evidencia)
        for nombre in ("--output=x", "--all", "-p", "ajustes --output=x", "^main"):
            salida = self.h.git("log", nombre=nombre)
            self.assertTrue(salida.startswith("En 'nombre' va una rama"), f"{nombre}: {salida}")
        self.assertFalse((self.dir / "x").exists())
        self.assertEqual(self.h.evidencia, antes)

    def test_la_evidencia_dice_de_que_rama_es_cada_historial(self):
        for _ in range(3):
            self.h.git("log", nombre="ajustes")
            self.h.git("log", nombre="main")
            self.h.git("log")
        for etiqueta in ("git log ajustes -> exit=0", "git log main -> exit=0", "git log -> exit=0"):
            halladas = [e for e in self.h.evidencia if e.startswith(etiqueta)]
            self.assertEqual(len(halladas), 1, self.h.evidencia)
        self.assertIn("solo-en-ajustes", next(e for e in self.h.evidencia if e.startswith("git log ajustes ->")))

    def test_nombre_nulo_o_numero_no_rompe_las_demas_acciones(self):
        for nombre in (None, 5):
            self.assertIn("## main", despachar(self.h, "git", {"accion": "estado", "nombre": nombre}))


if __name__ == "__main__":
    unittest.main()
