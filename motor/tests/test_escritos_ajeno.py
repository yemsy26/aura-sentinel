"""Una carpeta .agente/escritos.json, traída con el proyecto, no impide escribir ni empezar otra orden (m4214)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.autoria import ARCHIVO, Autoria
from agente.herramientas import Herramientas


class EscritosCarpetaTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_escritos_")).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        carpeta = self.dir / ".agente" / ARCHIVO
        carpeta.mkdir(parents=True)
        self.dentro = carpeta / "de_alguien.txt"
        self.dentro.write_text("x", encoding="utf-8")
        self.h = Herramientas(self.dir, max_chars=3000, timeout=30)
        self.addCleanup(self.h.detener_todos)

    def test_se_escribe_texto_y_codigo(self):
        self.h.nueva_tarea(1, "crea notas.txt y app.py")
        for nombre, texto in (("notas.txt", "hola\n"), ("app.py", "print(1)\n")):
            respuesta = self.h.escribir(nombre, texto)
            self.assertTrue(respuesta.startswith("OK"), respuesta)
            self.assertTrue((self.dir / nombre).is_file())
        self.assertTrue(self.h.autoria.puede_ejecutar())
        self.assertTrue(self.dentro.is_file())
        # lo que no se pudo guardar no se da por suyo al volver a abrir
        self.assertFalse(Autoria(self.dir, self.dir / ".agente").puede_ejecutar())

    def test_la_orden_siguiente_empieza(self):
        self.h.autoria.tarea_cambia = True  # como queda tras escribir código
        self.h.nueva_tarea(2, "ahora notas.txt")
        self.assertFalse(self.h.autoria.tarea_cambia)
        self.assertTrue(self.dentro.is_file())

    def test_el_modo_grande_no_para(self):
        self.h.autoria.cambia(True)
        self.assertTrue(self.h.autoria.puede_ejecutar())
        self.assertTrue(self.dentro.is_file())


if __name__ == "__main__":
    unittest.main()
