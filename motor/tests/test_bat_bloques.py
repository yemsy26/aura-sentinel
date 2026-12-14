"""crear_bat con un bloque entre paréntesis de varias líneas («if exist x ( ... ) else ( ... )»): se partía en pasos sueltos y
el .bat salía con error de sintaxis o ejecutaba el interior sin su condición. Se ejecuta de verdad."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agente import borrar

from agente.herramientas import Herramientas, agrupar_bloques

BLOQUE = ["if exist marca.txt (", "  echo HAY_MARCA", ") else (", "  echo NO_HAY_MARCA", ")"]


class BloquesBat(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="agente_bloque_"))
        self.h = Herramientas(self.dir)

    def tearDown(self):
        self.h.detener_todos()
        borrar(self.dir)

    def abrir(self) -> subprocess.CompletedProcess:
        return subprocess.run(["cmd", "/c", str(self.dir / "run.bat")], cwd=self.dir, env={**os.environ, "AGENTE_NOPAUSE": "1"},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=60, check=False)

    def test_agrupar_une_el_bloque_y_deja_sueltas_las_ordenes(self):
        self.assertEqual(agrupar_bloques(["cd x", *BLOQUE, "dir"]), ["cd x", "\n".join(BLOQUE), "dir"])
        self.assertEqual(agrupar_bloques(["echo hola (", "dir"]), ["echo hola (", "dir"])  # un echo no abre bloque
        self.assertEqual(agrupar_bloques(["if x (\n  dir\n)"]), ["if x (\n  dir\n)"])  # una sola cadena con saltos

    def test_bloque_en_lista_se_ejecuta_entero_y_con_su_condicion(self):
        self.h.crear_bat("run", [*BLOQUE, "echo despues"])
        self.assertIn("NO_HAY_MARCA", (r := self.abrir()).stdout)
        self.assertNotIn("HAY_MARCA\n", r.stdout.replace("NO_HAY_MARCA", ""))
        self.assertIn("despues", r.stdout)
        self.assertEqual(r.returncode, 0, r.stdout)
        (self.dir / "marca.txt").write_text("x", encoding="utf-8")
        self.assertIn("HAY_MARCA", (r := self.abrir()).stdout)
        self.assertNotIn("NO_HAY_MARCA", r.stdout)

    def test_bloque_en_una_cadena_con_saltos(self):
        self.h.crear_bat("run", ["\n".join(BLOQUE)])
        self.assertIn("NO_HAY_MARCA", self.abrir().stdout)

    def test_un_fallo_dentro_del_paso_sigue_cortando(self):
        self.h.crear_bat("run", ["if 1==1 (", "  exit /b 3", ")", "echo no debe llegar"])
        r = self.abrir()
        self.assertNotIn("no debe llegar", r.stdout)
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
