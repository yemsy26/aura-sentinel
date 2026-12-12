"""editar y escribir(anadir) no cambian los finales de línea, no eligen entre dos coincidencias y avisan si no compila."""
import tempfile
import unittest
from pathlib import Path

from agente.herramientas import Herramientas


class EditarArchivo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raiz = Path(tmp.name)
        self.h = Herramientas(self.raiz)

    def poner(self, nombre: str, datos: bytes) -> Path:
        p = self.raiz / nombre
        p.write_bytes(datos)
        return p

    def test_editar_conserva_crlf(self):
        p = self.poner("a.py", b"x = 1\r\ny = 2\r\n")
        self.assertIn("OK editado", self.h.editar("a.py", "y = 2", "y = 3"))
        self.assertEqual(p.read_bytes(), b"x = 1\r\ny = 3\r\n")

    def test_editar_conserva_lf(self):
        p = self.poner("a.py", b"x = 1\ny = 2\n")
        self.h.editar("a.py", "y = 2", "y = 3")
        self.assertEqual(p.read_bytes(), b"x = 1\ny = 3\n")

    def test_anadir_conserva_crlf(self):
        p = self.poner("a.py", b"x = 1\r\n")
        self.h.escribir("a.py", "y = 2\n", anadir=True)
        self.assertEqual(p.read_bytes(), b"x = 1\r\ny = 2\r\n")

    def test_dos_coincidencias_sin_la_sangria_no_elige(self):
        antes = b"def a():\n    x = 1\n    return x\n\ndef b():\n    x = 1\n    return x\n"
        p = self.poner("a.py", antes)
        r = self.h.editar("a.py", "x = 1  \nreturn x", "x = 2\nreturn x")
        self.assertIn("aparece 2 veces", r)
        self.assertIn("2, 6", r)
        self.assertEqual(p.read_bytes(), antes)

    def test_una_coincidencia_sin_la_sangria_se_edita(self):
        p = self.poner("a.py", b"def a():\n    x = 1\n    return x\n")
        self.assertIn("OK editado", self.h.editar("a.py", "    x = 1  \n    return x", "    x = 2\n    return x"))
        self.assertIn(b"    x = 2\n", p.read_bytes())

    def test_anadir_avisa_si_no_compila_y_escribe(self):
        p = self.poner("d.py", b"x = 1\n")
        r = self.h.escribir("d.py", "def f(:\n", anadir=True)
        self.assertIn("no compila", r)
        self.assertIn("línea 2", r)
        self.assertEqual(p.read_bytes(), b"x = 1\ndef f(:\n")

    def test_anadir_que_completa_el_archivo_no_avisa(self):
        self.poner("d.json", b'{"a": 1,\n')
        r = self.h.escribir("d.json", '"b": 2}\n', anadir=True)
        self.assertNotIn("no compila", r)


if __name__ == "__main__":
    unittest.main()
