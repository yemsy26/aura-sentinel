import tempfile
import unittest
from pathlib import Path

from agente.verificacion import Informe, bat_solo_ayuda

AYUDA = "import sys\n\ndef main():\n    if len(sys.argv) < 2:\n        print('uso')\n        return\n\nmain()\n"
BAT = '@echo off\ncd /d "%~dp0"\npython gastos.py\npause\n'


def errores(py=AYUDA, bat=BAT, extra=None, nombre_py="gastos.py"):
    with tempfile.TemporaryDirectory() as t:
        raiz = Path(t)
        (raiz / "run.bat").write_text(bat, encoding="utf-8")
        (raiz / nombre_py).write_text(py, encoding="utf-8")
        pys = [raiz / nombre_py]
        for nombre, texto in (extra or {}).items():
            (raiz / nombre).write_text(texto, encoding="utf-8")
            pys.append(raiz / nombre)
        inf = Informe()
        bat_solo_ayuda(raiz, pys, inf)
        return inf.errores


class BatSoloAyuda(unittest.TestCase):
    def test_marca(self):
        self.assertEqual(len(errores()), 1)
        self.assertEqual(len(errores(py=AYUDA.replace("< 2", "== 1"))), 1)
        self.assertEqual(len(errores(py=AYUDA.replace("len(sys.argv) < 2", "not sys.argv[1:]"))), 1)

    def test_no_marca(self):
        self.assertEqual(errores(bat=BAT.replace("gastos.py", "gastos.py ver-todos")), [])
        self.assertEqual(errores(bat=BAT.replace("gastos.py", "gastos.py %*")), [])
        self.assertEqual(errores(py=AYUDA + "x = input('> ')\n"), [])
        self.assertEqual(errores(extra={"menu.py": "x = input('> ')\n"}), [])
        self.assertEqual(errores(py=AYUDA + "import tkinter\n"), [])
        self.assertEqual(errores(py="print('hola')\n"), [])
        self.assertEqual(errores(py=AYUDA, bat="@echo off\npython otro.py\n"), [])


if __name__ == "__main__":
    unittest.main()
