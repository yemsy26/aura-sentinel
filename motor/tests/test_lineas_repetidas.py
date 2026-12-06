import tempfile
import textwrap
import unittest
from pathlib import Path

from agente.verificacion import Informe, lineas_repetidas

VENTA = """def venta(pedido):
    detalles = []
    {antes}
    for pid, cantidad in pedido:
        prod = buscar(pid)
        if prod.existencia < cantidad:
            return "sin stock"
        detalles.append((pid, cantidad))
    for pid, cantidad in detalles:
        {dentro}
        buscar(pid).existencia -= cantidad
"""


def errores(antes="pass", dentro="pass", nombre="app.py", esquema="", codigo=None):
    with tempfile.TemporaryDirectory() as t:
        ruta = Path(t) / nombre
        ruta.write_text(codigo or VENTA.format(antes=antes, dentro=dentro), encoding="utf-8")
        if esquema:
            (Path(t) / "esquema.sql").write_text(esquema, encoding="utf-8")
        inf = Informe()
        lineas_repetidas(Path(t), [ruta], inf)
        return inf.errores


class LineasRepetidas(unittest.TestCase):
    def test_marca_comprobar_y_restar_en_bucles_distintos(self):
        self.assertEqual(len(errores()), 1)
        sql = VENTA.replace("buscar(pid).existencia -= cantidad", 'db.execute("UPDATE p SET stock = stock - ? WHERE id=?")')
        self.assertEqual(len(errores(codigo=sql.format(antes="pass", dentro="pass"))), 1)

    def test_no_marca_lo_protegido(self):
        for antes in ("suma = {}; suma[1] = suma.get(1, 0) + 1", "vistos = set(); vistos.add(pid)"):
            self.assertEqual(errores(antes), [], antes)
        self.assertEqual(errores(dentro="if buscar(pid).existencia < cantidad: raise ValueError"), [])
        self.assertEqual(errores(esquema="CREATE TABLE p (stock INT CHECK(stock >= 0))"), [])
        self.assertEqual(errores(nombre="test_app.py"), [])

    def test_no_marca_diccionario_por_producto(self):
        codigo = VENTA.format(antes="pass", dentro="pass").replace("in detalles:", "in detalles.items():")
        self.assertEqual(errores(codigo=codigo), [])

    def test_ruta_anidada_una_sola_marca_aunque_haya_session_add(self):
        venta = VENTA.format(antes="db.session.add(producto)", dentro="pass")
        codigo = "def crear(app):" + chr(10) + textwrap.indent(venta, "    ")
        self.assertEqual(len(errores(codigo=codigo)), 1)

    def test_mismo_bucle(self):
        codigo = "def v(p):\n    for q, c in p:\n        if q.stock < c:\n            return\n        q.stock -= c\n"
        self.assertEqual(errores(codigo=codigo), [])


if __name__ == "__main__":
    unittest.main()
