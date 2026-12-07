"""Cerrar procesos o borrar escrito de otras formas también necesita permiso. Ninguna orden llega a ejecutarse."""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.permisos import PELIGROSOS, pids_a_cerrar

PELIGRAN = [
    "Get-Process node | Stop-Process", "gps node | spps -Force", 'powershell -c "Get-Process node | kill"',
    "pgrep node | xargs kill -9", "find . -name '*.log' -delete", "cd sub && find build -delete",
    "python -c \"import shutil; shutil.rmtree('d')\"", "py -3.12 -c \"import os; os.remove('x')\"",
    "python.exe -B -c \"from pathlib import Path; Path('x').unlink()\"",
    "node -e \"require('fs').rmSync('d',{recursive:true})\"",
]
CIERRAN = {
    "kill 1234": {1234}, "kill -9 1234 5678": {1234, 5678}, "spps 1234": {1234}, "spps -Id 1234": {1234},
    "Stop-Process 1234": {1234}, "Stop-Process -Force 12,34": {12, 34}, "cd x; kill 1234 2>nul": {1234},
    'powershell -Command "Stop-Process 1234 -Force"': {1234},
}
CORRIENTES = [
    "kill -0 1234", "kill -l", "docker kill 1234", "find . -name '*.py'", 'find /c "x" a.txt', "git log --grep kill",
    'grep -E "taskkill|kill" a.py', "python -c \"a=[1]; a.remove(1); print(a)\"", "python -c \"print('ok')\"",
    "python limpiar.py", "node -e \"console.log(1)\"", "npm test || echo kill", "echo kill 1234", "timeout 5 ./kill9",
]


class ProcesosYBorrados(unittest.TestCase):
    def test_piden_permiso(self):
        for orden in PELIGRAN:
            self.assertTrue(PELIGROSOS.search(orden), orden)

    def test_numeros_escritos_sin_id(self):
        for orden, pids in CIERRAN.items():
            self.assertEqual(pids_a_cerrar(orden), pids, orden)

    def test_corrientes(self):
        for orden in CORRIENTES:
            self.assertFalse(PELIGROSOS.search(orden), orden)
            self.assertEqual(pids_a_cerrar(orden), set(), orden)

    def test_linea_larga(self):
        inicio = time.perf_counter()
        for linea in ("python " + "-x " * 3000, "kill " + "-9 " * 3000, "find " + "a " * 3000, "python -c x " * 300):
            PELIGROSOS.search(linea)
            pids_a_cerrar(linea)
        self.assertLess(time.perf_counter() - inicio, 1)


if __name__ == "__main__":
    unittest.main()
