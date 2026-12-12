"""El servidor MCP 'agente-local' se comporta como el bucle propio: escribe por partes y cuenta los pasos."""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

MOTOR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(MOTOR))
HAY_MCP = importlib.util.find_spec("mcp") is not None


@unittest.skipUnless(HAY_MCP, "mcp no instalado")
class TestAgenteMcp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_srv_"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        with mock.patch.dict(os.environ, {"AGENTE_RAIZ": str(self.dir)}), mock.patch("agente.entorno.aislar_temporales"):
            spec = importlib.util.spec_from_file_location("agente_mcp_pasos", MOTOR / "agente_mcp.py")
            self.mcp = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.mcp)

    def test_escribir_anade_partes(self):
        self.mcp.escribir("notas.txt", "uno\n")
        self.mcp.escribir("notas.txt", "dos\n", anadir=True)
        self.assertEqual((self.dir / "notas.txt").read_text(encoding="utf-8"), "uno\ndos\n")

    def test_tras_cambiar_el_codigo_hay_que_volver_a_probar(self):
        self.mcp.plan(["Probar el programa"])
        self.mcp.escribir("prueba.py", "print(1)\n")
        self.assertIn("exit=0", self.mcp.ejecutar(f'"{sys.executable}" prueba.py'))
        self.mcp.escribir("prueba.py", "def (:\n")
        self.assertIn("RECHAZADO", self.mcp.paso_hecho(1))


if __name__ == "__main__":
    unittest.main()
