import tempfile
import unittest
from pathlib import Path

from agente.verificacion import Informe, numeros_sin_atrapar


def errores(cuerpo, antes="", nombre="app.py"):
    with tempfile.TemporaryDirectory() as t:
        ruta = Path(t) / nombre
        ruta.write_text(f"{antes}\ndef alta():\n    {cuerpo}\n", encoding="utf-8")
        inf = Informe()
        numeros_sin_atrapar(Path(t), [ruta], inf)
        return inf.errores


class NumerosSinAtrapar(unittest.TestCase):
    def test_marca_directo_y_por_variable(self):
        self.assertEqual(len(errores('x = int(request.form.get("existencia", 0))')), 1)
        self.assertEqual(len(errores('x = float(request.form["precio"])')), 1)
        self.assertEqual(len(errores('cant = request.form.get(f"cantidad_{0}")\n    x = int(cant)')), 1)

    def test_recorriendo_todo_el_formulario(self):
        self.assertEqual(len(errores('for campo, val in request.form.items():\n        if campo.startswith("cantidad_"):\n'
                                     '            x = int(val)')), 1)
        self.assertEqual(errores('for campo, val in request.form.items():\n        if campo.startswith("cantidad_") and val.isdigit():\n'
                                 '            x = int(val)'), [])

    def test_no_marca_lo_protegido(self):
        for cuerpo in (
            'try:\n        x = int(request.form["cantidad"])\n    except ValueError:\n        x = 0',
            's = request.form["cantidad"]\n    x = int(s) if s.isdigit() else 0',
            'x = request.form.get("cantidad", 0, type=int)',
            'x = int(request.form["cliente_id"])',
            'x = int(request.get_json()["cantidad"])',
        ):
            self.assertEqual(errores(cuerpo), [], cuerpo)
        mal = 'x = int(request.form["cantidad"])'
        self.assertEqual(errores(mal, antes="@app.errorhandler(ValueError)\ndef e(x): return 'mal', 400"), [])
        self.assertEqual(errores(mal, nombre="test_app.py"), [])


if __name__ == "__main__":
    unittest.main()
