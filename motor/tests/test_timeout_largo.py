"""Prueba aparte 4.13.63: «docker compose build» se cortó a los 300 s y el modelo no pasó a segundo plano. El aviso de TIMEOUT
distingue una orden larga (instalar/compilar) de un servidor y manda lanzarla con fondo=true."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import herramientas
from agente.herramientas import Herramientas


class TimeoutLargo(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_tlargo_"))
        self.h = Herramientas(self.dir)

    def tearDown(self):
        self.h.detener_todos()
        shutil.rmtree(self.dir, ignore_errors=True)

    def _cortar(self, comando):
        with mock.patch.object(herramientas, "correr", return_value=(None, b"Step 3/9")):
            return self.h.ejecutar(comando)

    def test_una_compilacion_cortada_manda_a_segundo_plano(self):
        r = self._cortar("cargo build --release")
        self.assertIn("TIMEOUT", r)
        self.assertIn("orden larga", r)
        self.assertIn("fondo=true", r)

    def test_otro_comando_conserva_el_aviso_de_servidor(self):
        r = self._cortar("python servidor.py")
        self.assertIn("Si es un servidor", r)
        self.assertNotIn("orden larga", r)


if __name__ == "__main__":
    unittest.main()
