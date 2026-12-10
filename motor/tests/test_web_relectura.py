"""web_leer avisa cuando una lectura no trae ningún párrafo que no se hubiera mostrado ya. Sin red."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.herramientas import Herramientas

AVISO = "YA LEÍSTE"
PAGINA = "<html><body><p>alfa uno</p><p></p><p>beta dos</p></body></html>"


class Relectura(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.h = Herramientas(self.t.name)
        self.pagina = PAGINA
        self.h._descargar = lambda url, datos=None, **kw: (self.pagina, "text/html")

    def tearDown(self):
        self.t.cleanup()

    def test_otras_palabras_con_los_mismos_parrafos(self):
        self.assertNotIn(AVISO, self.h.web_leer("https://a.org/x", "alfa"))
        r = self.h.web_leer("https://a.org/x", "uno alfa")
        self.assertIn(AVISO, r)
        self.assertIn("alfa uno", r)  # el contenido sigue ahí: el contexto pudo recortarse

    def test_un_parrafo_nuevo_no_avisa(self):
        self.h.web_leer("https://a.org/x", "alfa")
        self.assertNotIn(AVISO, self.h.web_leer("https://a.org/x", "beta"))

    def test_otra_pagina_y_otra_tarea_no_avisan(self):
        self.h.web_leer("https://a.org/x")
        self.assertNotIn(AVISO, self.h.web_leer("https://a.org/y"))
        self.h.nueva_tarea()
        self.assertNotIn(AVISO, self.h.web_leer("https://a.org/x"))

    def test_la_pagina_que_cambia_no_avisa(self):
        self.h.web_leer("https://a.org/x")
        self.pagina = PAGINA.replace("dos", "tres")
        self.assertNotIn(AVISO, self.h.web_leer("https://a.org/x"))

    def test_la_propia_en_local_no_avisa(self):
        self.h.web_leer("http://localhost:5000/")
        self.assertNotIn(AVISO, self.h.web_leer("http://localhost:5000/"))


if __name__ == "__main__":
    unittest.main()
