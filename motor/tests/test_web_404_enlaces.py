"""Ante un 404, web_leer ofrece las direcciones parecidas que sí enlazaban las páginas leídas. Sin red."""
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.herramientas import Herramientas

BUENA = "https://a.org/2026/11/12/Rust-1.100.0/"
MALA = "https://a.org/2026/11/12/Rust-1.100.0.html"
INDICE = ('<html><body><header><a href="/2026/11/12/Rust-1.100.0/#top">Rust 1.100.0</a></header>'
          '<a href="https://otro.org/2026/11/12/Rust-1.100.0.html">otro</a><a href="http://[">roto</a>'
          '<p>hola</p></body></html>')


class Enlaces404(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.h = Herramientas(self.t.name)

        def descargar(url, datos=None, **kw):
            if url == "https://a.org/":
                return INDICE, "text/html"
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        self.h._descargar = descargar

    def tearDown(self):
        self.t.cleanup()

    def test_ofrece_la_enlazada_al_fallar_y_al_insistir(self):
        self.h.web_leer("https://a.org/")
        for r in (self.h.web_leer(MALA), self.h.web_leer(MALA)):
            self.assertIn(BUENA, r)
            self.assertNotIn("otro.org", r)

    def test_sin_paginas_leidas_o_sin_parecido_no_ofrece_nada(self):
        self.assertNotIn("parecidas", self.h.web_leer(MALA))
        self.h.web_leer("https://a.org/")
        self.assertNotIn("parecidas", self.h.web_leer("https://a.org/descargas/instalador"))

    def test_otra_tarea_empieza_sin_enlaces(self):
        self.h.web_leer("https://a.org/")
        self.h.nueva_tarea()
        self.assertNotIn("parecidas", self.h.web_leer(MALA))


if __name__ == "__main__":
    unittest.main()
