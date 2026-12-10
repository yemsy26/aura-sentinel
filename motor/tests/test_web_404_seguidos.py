"""web_leer avisa cuando las direcciones inventadas de un mismo sitio no existen, seguidas. Sin red."""
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.herramientas import Herramientas

AVISO = "NO EXISTEN"


class Web404(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.h = Herramientas(self.t.name)
        self.vivas = {"https://a.org/ok"}

        def descargar(url, datos=None, **kw):
            if url in self.vivas:
                return "<html><body><p>hola</p></body></html>", "text/html"
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        self.h._descargar = descargar

    def tearDown(self):
        self.t.cleanup()

    def test_avisa_a_la_tercera(self):
        r = [self.h.web_leer(f"https://a.org/2026/{i}/x.html") for i in range(4)]
        self.assertNotIn(AVISO, r[0] + r[1])
        self.assertIn(AVISO, r[2])
        self.assertIn(AVISO, r[3])

    def test_una_pagina_que_existe_reinicia_la_cuenta(self):
        self.h.web_leer("https://a.org/1"), self.h.web_leer("https://a.org/2")
        self.assertIn("hola", self.h.web_leer("https://a.org/ok"))
        self.assertNotIn(AVISO, self.h.web_leer("https://a.org/3"))

    def test_cada_sitio_cuenta_aparte(self):
        for u in ("https://a.org/1", "https://b.org/1", "https://a.org/2", "https://b.org/2"):
            self.assertNotIn(AVISO, self.h.web_leer(u))

    def test_no_vuelve_a_pedir_la_que_dio_404(self):
        url = "https://a.org/falta"
        self.h.web_leer(url)
        self.vivas.add(url)  # si volviera a pedirla, ahora respondería
        self.assertIn("YA LA PEDISTE", self.h.web_leer(url))
        self.h.nueva_tarea()
        self.assertIn("hola", self.h.web_leer(url))

    def test_una_direccion_local_se_vuelve_a_pedir(self):
        url = "http://localhost:5000/ventas"
        self.h.web_leer(url)
        self.vivas.add(url)  # la ruta se acaba de crear
        self.assertIn("hola", self.h.web_leer(url))

    def test_otros_errores_no_cuentan(self):
        def caido(url, datos=None, **kw):
            raise urllib.error.URLError("sin red")
        self.h._descargar = caido
        for i in range(4):
            self.assertNotIn(AVISO, self.h.web_leer(f"https://a.org/{i}"))


if __name__ == "__main__":
    unittest.main()
