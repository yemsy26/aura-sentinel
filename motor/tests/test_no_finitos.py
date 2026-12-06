import tempfile
import unittest
from pathlib import Path

from agente.verificacion import Informe, no_finitos_en_terminal


def errores(codigo, nombre="app.py"):
    with tempfile.TemporaryDirectory() as t:
        ruta = Path(t) / nombre
        ruta.write_text(codigo, encoding="utf-8")
        inf = Informe()
        no_finitos_en_terminal(Path(t), [ruta], inf)
        return inf.errores


class NoFinitos(unittest.TestCase):
    def test_marca_argv_input_y_decimal(self):
        for codigo in (
            "import sys\nfecha, monto_str = sys.argv[2], sys.argv[3]\nmonto = float(monto_str)\n",
            "import sys\ndef f():\n    a = sys.argv[5] if len(sys.argv) == 6 else None\n    monto = float(a)\n",
            'p = float(input("Precio: "))\n',
            'from decimal import Decimal\nmonto = Decimal(input("> "))\n',
        ):
            self.assertEqual(len(errores(codigo)), 1, codigo)

    def test_no_marca(self):
        for codigo in (
            'edad = float(input("Edad: "))\n',
            'cantidad = int(input("Cantidad: "))\n',
            'import math\nmonto = float(input("Monto: "))\nif not math.isfinite(monto):\n    raise SystemExit(1)\n',
            'monto = float(input("Monto: "))\nif not (0 < monto < 1e9):\n    raise SystemExit(1)\n',
            'import flask\nmonto = float(input("Monto: "))\n',
            "monto = float(fila[2])\n",
        ):
            self.assertEqual(errores(codigo), [], codigo)
        self.assertEqual(errores('monto = float(input("Monto: "))\n', nombre="test_app.py"), [])


if __name__ == "__main__":
    unittest.main()
