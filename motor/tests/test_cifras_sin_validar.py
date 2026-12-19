import tempfile
import unittest
from pathlib import Path

from agente.verificacion import Informe, cifras_sin_validar

RUTA = """from flask import request
def nuevo():
    precio = float(request.form.get("precio", 0))
    {extra}
    guardar(precio)
def venta(i):
    data = request.form
    return int(data[f"cantidad_{{i}}"])
"""


def errores(extra="pass", nombre="app.py", otro=""):
    with tempfile.TemporaryDirectory() as t:
        rutas = [Path(t) / nombre]
        rutas[0].write_text(RUTA.format(extra=extra), encoding="utf-8")
        if otro:
            rutas.append(Path(t) / "servicios.py")
            rutas[1].write_text(otro, encoding="utf-8")
        inf = Informe()
        cifras_sin_validar(Path(t), rutas, inf)
        return inf.errores


class CifrasSinValidar(unittest.TestCase):
    def test_marca_cada_dato_sin_validar(self):
        self.assertEqual(len(errores()), 2)
        self.assertEqual(len(errores("q = P.query.filter(P.precio > 0)")), 2)

    def test_validado_aqui_o_en_otro_archivo(self):
        for extra in ("if precio < 0: return", "precio = max(0, precio)", "if int(cant_str) <= 0: return", "c = int(cant); assert c > 0"):
            self.assertEqual(len(errores(extra)), 1, extra)
        self.assertEqual(errores(otro="def g(precio, cantidad):\\n    if precio <= 0 or cantidad < 1:\\n        raise ValueError\\n"), [])

    def test_restriccion_del_modelo_y_archivos_de_pruebas(self):
        self.assertEqual(errores(otro="x = CheckConstraint('precio >= 0')\\n"), [])
        self.assertEqual(errores(otro="ESQUEMA = 'precio REAL CHECK(precio >= 0)'\n"), [])
        # una lista de valores permitidos no dice nada de las cifras (m4312)
        self.assertEqual(len(errores(otro="ESQUEMA = \"rol TEXT CHECK(rol IN ('jefe', 'venta'))\"\n")), 2)
        self.assertEqual(errores(nombre="test_app.py"), [])

    def test_lo_que_sale_de_la_base_no_lo_escribe_nadie(self):
        self.assertEqual(len(errores("total = float(fila['total'])\n    guardar(total)")), 2)
        for lee in ("con.execute('SELECT total FROM ventas WHERE id = ?', (request.form['id'],)).fetchone()", "db.session.get(Venta, 1)",
                    "buscar_venta(conn, request.form['id'])"):
            self.assertEqual(len(errores(f"fila = {lee}\n    total = float(fila['total'])\n    guardar(total)")), 2, lee)

    def test_un_ajuste_de_inventario_puede_ser_negativo(self):
        self.assertEqual(len(errores(otro="from flask import request\ndef a(p):\n    cambio = int(request.form['cantidad'])\n")), 2)


if __name__ == "__main__":
    unittest.main()
