import tempfile
import unittest
from pathlib import Path

from agente.herramientas import Herramientas


class EchoEjecutar(unittest.TestCase):
    def test_flecha_no_crea_archivo(self):
        with tempfile.TemporaryDirectory() as t:
            h = Herramientas(t)
            r = h._ejecutar("echo === CORREGIR gasto 1 (Transporte 300 -> 450) ===")
            self.assertIn("300 -> 450)", r)
            self.assertEqual(list(Path(t).iterdir()), [])

    def test_redireccion_real_sigue(self):
        with tempfile.TemporaryDirectory() as t:
            h = Herramientas(t)
            h._ejecutar("echo hola > salida.txt")
            self.assertEqual((Path(t) / "salida.txt").read_text().strip(), "hola")


if __name__ == "__main__":
    unittest.main()
