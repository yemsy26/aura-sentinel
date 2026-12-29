"""m4341: un organizador con --ejecutar y --deshacer se lanzaba con «python main.py %1» y run.bat tiraba las opciones."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agente.herramientas import Herramientas
from agente.proyecto import archivos
from agente.verificacion import Informe, bat_pierde_argumentos
from test_agente import borrar

CON_OPCIONES = ("import argparse\np = argparse.ArgumentParser()\np.add_argument('carpeta', nargs='?')\n"
                "p.add_argument('--ejecutar', action='store_true')\np.add_argument('-d', '--deshacer', action='store_true')\n"
                "p.parse_args()\n")
SOLO_CARPETA = ("import argparse, subprocess\np = argparse.ArgumentParser()\np.add_argument('carpeta')\n"
                "p.parse_args()\nsubprocess.run(['git', '--version'])\n")


def errores(bat: str, programa: str = CON_OPCIONES, otros: dict | None = None) -> list[str]:
    with tempfile.TemporaryDirectory() as d:
        raiz = Path(d)
        (raiz / "main.py").write_text(programa, encoding="utf-8")
        for nombre, texto in (otros or {}).items():
            (raiz / nombre).write_text(texto, encoding="utf-8")
        (raiz / "run.bat").write_text(bat, encoding="utf-8")
        inf = Informe()
        bat_pierde_argumentos(raiz, archivos(raiz, ".py"), inf)
        return inf.errores


class Verificar(unittest.TestCase):
    def test_marca_el_del_organizador(self):
        e = errores('@echo off\necho [1/1] python main.py %%1\n%PY% main.py %1\nif errorlevel 1 goto :error\n')
        self.assertEqual(len(e), 1)
        self.assertIn("--deshacer, --ejecutar", e[0])

    def test_marca_otras_formas(self):
        for linea in ('python main.py "%~1"', 'py -3 "%~dp0main.py" %~1 2>nul', "python -m main %1 & pause"):
            self.assertTrue(errores(linea + "\n"), linea)

    def test_marca_dos_posicionales_y_sys_argv(self):
        dos = "import argparse\np = argparse.ArgumentParser()\np.add_argument('origen')\np.add_argument('destino')\n"
        self.assertTrue(errores("python main.py %1\n", dos))
        self.assertTrue(errores("python main.py %1\n", "import sys\nprint(sys.argv[1], sys.argv[2])\n"))
        self.assertTrue(errores("python main.py %1\n", "import sys\nif '--simular' in sys.argv:\n    pass\n"))

    def test_marca_si_los_argumentos_los_lee_un_modulo(self):
        self.assertTrue(errores("python main.py %1\n", "from cli import principal\nprincipal()\n",
                                {"cli.py": CON_OPCIONES}))

    def test_no_marca(self):
        for bat in ("python main.py %*\n", 'python main.py "%~1" --ejecutar\n', "python main.py %1 %2 %3\n",
                    "python main.py %1\nshift\npython main.py %1\n", "python main.py\n", "rem python main.py %1\n"):
            self.assertEqual(errores(bat), [], bat)

    def test_no_marca_el_que_solo_espera_una_cosa(self):
        self.assertEqual(errores("python main.py %1\n", SOLO_CARPETA), [])


class CrearBat(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.h = Herramientas(self.dir)

    def tearDown(self):
        self.h.detener_todos()
        borrar(self.dir)

    def crear(self, programa: str, comandos: list[str]) -> tuple[str, str]:
        (self.dir / "main.py").write_text(programa, encoding="utf-8")
        salida = self.h.crear_bat("run.bat", comandos)
        return salida, (self.dir / "run.bat").read_text(encoding="utf-8")

    def test_cambia_solo_el_primero_por_todos(self):
        salida, bat = self.crear(CON_OPCIONES, ["python main.py %1"])
        self.assertIn("%PY% main.py %*\n", bat)
        self.assertIn("echo [1/1] python main.py %%*\n", bat)
        self.assertIn("Cambié `%1` por `%*`", salida)

    def test_no_toca_el_que_solo_espera_una_cosa(self):
        salida, bat = self.crear(SOLO_CARPETA, ["python main.py %1"])
        self.assertIn("%PY% main.py %1\n", bat)
        self.assertNotIn("Cambié", salida)


if __name__ == "__main__":
    unittest.main()
