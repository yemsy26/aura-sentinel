import tempfile
import unittest
from pathlib import Path

from agente.verificacion import Informe, texto_guardado_como_cero

AYUDA = "def _f(v):\n    try:\n        return float(v)\n    except (ValueError, TypeError):\n        return 0.0\n"


def errores(cuerpo, antes=AYUDA, nombre="app.py"):
    with tempfile.TemporaryDirectory() as t:
        ruta = Path(t) / nombre
        ruta.write_text(f"{antes}\ndef alta():\n    {cuerpo}\n", encoding="utf-8")
        inf = Informe()
        texto_guardado_como_cero(Path(t), [ruta], inf)
        return inf.errores


class TextoComoCero(unittest.TestCase):
    def test_marca_funcion_try_y_get(self):
        self.assertEqual(len(errores('p = _f(request.form.get("precio", "0"))\n    guardar(p)')), 1)
        self.assertEqual(len(errores('s = request.form["precio"]\n    guardar(_f(s))')), 1)
        self.assertEqual(len(errores('try:\n        p = float(request.form["precio"])\n    except ValueError:\n        p = 0', antes="")), 1)
        self.assertEqual(len(errores('p = request.form.get("cantidad", 0, type=int)', antes="")), 1)

    def test_no_marca(self):
        for cuerpo in (
            'p = _f(request.form["precio"])\n    if p <= 0:\n        return "mal"',
            'p = _f(request.form["precio"])\n    if not p:\n        return "mal"',
            'p = _f(request.form["cantidad"])\n    if p > 0:\n        guardar(p)',
            'p = _f(request.args.get("precio"))',
            'p = _f(request.form["descuento_id"])',
            'p = request.form.get("cantidad", type=int)',
            'p = request.form.get("cantidad", 1, type=int)',
        ):
            self.assertEqual(errores(cuerpo), [], cuerpo)
        self.assertEqual(errores('p = _f(request.form["precio"])', antes=AYUDA.replace("return 0.0", "return None")), [])
        self.assertEqual(errores('p = _f(request.form["precio"])', nombre="test_app.py"), [])


if __name__ == "__main__":
    unittest.main()
