"""La ganancia que resta lo horneado y no lo vendido, y las sumas que salen multiplicadas (m4313)."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from agente.ganancias import ganancias

RECETAS = ('C = """CREATE TABLE recetas (id INTEGER PRIMARY KEY, producto_id INTEGER, ingrediente_id INTEGER, cantidad REAL);\n'
           'CREATE TABLE venta_detalles (id INTEGER PRIMARY KEY, venta_id INTEGER, producto_id INTEGER, cantidad INTEGER);"""\n')
VENTAS = '"SELECT p.nombre, SUM(d.cantidad) AS unidades, SUM(d.subtotal) AS ingresos FROM venta_detalles d JOIN productos p ON p.id = d.producto_id GROUP BY p.id"'
COSTES = '"SELECT p.nombre, SUM(l.cantidad) AS hechas, SUM(l.costo_total) AS costo FROM produccion_lotes l JOIN productos p ON p.id = l.producto_id GROUP BY p.id"'


def mira(codigo: str, visible: str = ""):
    inf = SimpleNamespace(errores=[], avisos=[])
    raiz = Path("C:/x")
    ganancias(raiz, {raiz / "app.py": ast.parse(codigo)}, [], visible, inf)
    return inf


def informe(resta: str, ventas: str = VENTAS, costes: str = COSTES) -> str:
    return f"def reportes():\n    ventas = db.execute({ventas})\n    costos = db.execute({costes})\n    ganancia = {resta}\n    return ganancia\n"


class LaGananciaDeLoVendido(unittest.TestCase):
    def test_todo_en_una_consulta_que_une_las_lineas_de_venta(self):
        """Panadería m4316: los ingresos por LEFT JOIN y el coste de todo lo horneado en una subconsulta."""
        sql = ("SELECT p.nombre, COALESCE(SUM(vd.subtotal), 0) AS ingresos, COALESCE((SELECT SUM(pc.costo) FROM produccion_consumos pc "
               "WHERE pc.producto_id = p.id), 0) AS costo_produccion FROM productos p LEFT JOIN venta_detalles vd ON p.id = vd.producto_id GROUP BY p.id")
        codigo = 'def ver():\n    for d in db.execute("%s"):\n        d["margen"] = d["ingresos"] - d["costo_produccion"]\n'
        self.assertEqual(len(mira(codigo % sql).errores), 1)
        self.assertEqual(mira(codigo % sql.replace("venta_detalles", "recetas")).errores, [])

    def test_restar_todo_lo_producido_es_un_error(self):
        inf = mira(informe('datos["ingresos"] - datos["costo"]'))
        self.assertEqual(len(inf.errores), 1)
        self.assertIn("app.py:4", inf.errores[0])
        self.assertIn("unidades VENDIDAS", inf.errores[0])

    def test_tambien_con_el_coste_en_una_variable(self):
        self.assertEqual(len(mira(informe('(ip["ingresos"] or 0) - costo')).errores), 1)

    def test_en_el_total_del_negocio_solo_se_avisa(self):
        inf = mira(informe("ingresos - costos_produccion", costes='"SELECT SUM(costo_total) FROM producciones"'))
        self.assertEqual((len(inf.errores), len(inf.avisos)), (0, 1))

    def test_con_las_consultas_en_otra_funcion(self):
        inf = mira(f"def ventas_de():\n    return db.execute({VENTAS})\ndef costes_de():\n    return db.execute({COSTES})\n"
                   "def ver():\n    v, c = ventas_de(), costes_de()\n    utilidad = v['ingresos'] - c['costo']\n    return utilidad\n")
        self.assertEqual(len(inf.errores), 1)

    def test_calla_si_se_usa_el_coste_de_cada_unidad(self):
        self.assertFalse(mira(informe('v["ingresos"] - costo_unidad * v["unidades"]')).errores)
        self.assertFalse(mira("def r():\n" f"    a = db.execute({VENTAS})\n    b = db.execute({COSTES})\n    unidad = b['costo'] / b['unidades']\n"
                              "    coste = unidad * a['unidades']\n    ganancia = a['ingresos'] - coste\n").errores)

    def test_calla_si_el_coste_no_sale_de_la_produccion(self):
        inf = mira(informe('v["ingresos"] - v["costo"]', costes='"SELECT SUM(d.cantidad * p.costo) AS costo FROM venta_detalles d JOIN productos p ON p.id = d.producto_id"'))
        self.assertFalse(inf.errores + inf.avisos)

    def test_calla_si_solo_se_ensenan_los_costes(self):
        self.assertFalse(mira(f"def reportes():\n    ventas = db.execute({VENTAS})\n    costos = db.execute({COSTES})\n    ganancia = None\n").errores)


class LasSumasMultiplicadas(unittest.TestCase):
    def suma(self, sql: str):
        inf = mira(f'{RECETAS}def r():\n    return db.execute("""{sql}""")\n')
        self.assertFalse(inf.avisos)
        return inf.errores

    def test_lo_horneado_por_cada_ingrediente_de_la_receta(self):
        e = self.suma("SELECT p.nombre, SUM(pl.cantidad) AS unidades, SUM(pl.cantidad * r.cantidad * i.costo) AS costo FROM produccion_lotes pl "
                      "JOIN productos p ON pl.producto_id = p.id JOIN recetas r ON r.producto_id = p.id "
                      "JOIN ingredientes i ON r.ingrediente_id = i.id WHERE pl.panaderia_id=? GROUP BY p.id")
        self.assertEqual(len(e), 1)
        self.assertIn("SUM(pl.cantidad)", e[0])
        self.assertIn("recetas", e[0])

    def test_el_total_de_la_venta_por_cada_linea(self):
        self.assertEqual(len(self.suma("SELECT SUM(v.total) FROM ventas v JOIN venta_detalles d ON d.venta_id = v.id")), 1)

    def test_calla_cuando_la_suma_es_de_las_lineas(self):
        self.assertFalse(self.suma("SELECT SUM(d.cantidad * d.precio) FROM ventas v JOIN venta_detalles d ON d.venta_id = v.id"))
        self.assertFalse(self.suma("SELECT SUM(d.cantidad) FROM venta_detalles d JOIN ventas v ON d.venta_id = v.id JOIN productos p ON d.producto_id = p.id"))

    def test_calla_si_se_agrupa_o_se_filtra_por_la_linea(self):
        self.assertFalse(self.suma("SELECT d.producto_id, SUM(v.total) FROM ventas v JOIN venta_detalles d ON d.venta_id = v.id GROUP BY d.producto_id"))
        self.assertFalse(self.suma("SELECT SUM(v.total) FROM ventas v JOIN venta_detalles d ON d.venta_id = v.id WHERE d.producto_id = 3"))

    def test_calla_con_subconsultas_y_tablas_de_una_fila(self):
        self.assertFalse(self.suma("SELECT SUM(v.total) FROM ventas v JOIN (SELECT venta_id FROM venta_detalles GROUP BY venta_id) d ON d.venta_id = v.id"))
        self.assertFalse(self.suma("SELECT SUM(v.total) FROM ventas v JOIN clientes c ON v.cliente_id = c.id"))


class LaGananciaQueNoSale(unittest.TestCase):
    """m4314: `reporte_ganancias()` devolvía ingresos y costes sueltos, y el dueño no veía su ganancia en ningún sitio."""
    RUTA = "\n@app.route('/reportes')\ndef reportes():\n    return render_template('reportes.html', r=reporte_ganancias())\n"
    SUELTOS = "def reporte_ganancias():\n    return {'ingresos': 10, 'costos': 4}\n"

    def test_ni_la_calcula_ni_la_ensena(self):
        inf = mira(self.SUELTOS + self.RUTA, "<h1>Reportes</h1><td>Ingresos</td>")
        self.assertEqual(len(inf.errores), 1)
        self.assertIn("app.py:1 reporte_ganancias()", inf.errores[0])
        self.assertIn("sin restar", inf.errores[0])
        self.assertEqual(len(mira(self.SUELTOS + self.RUTA, "<h1>Reportes de rentabilidad</h1><a href='/r'>Ganancias</a><td>Ingresos</td>").errores), 1)

    def test_la_calcula_y_no_la_ensena_solo_se_avisa(self):
        inf = mira("def reporte_ganancias():\n    return ingresos() - costos()\n" + self.RUTA, "<h1>Reportes</h1>")
        self.assertEqual((inf.errores, len(inf.avisos)), ([], 1))

    def test_si_sale_en_alguna_pantalla_no_se_dice_nada(self):
        for pantalla in ("<td>Ganancia</td>", "<td>{{ r.utilidad }}</td>", "<h2>Balance</h2>", "<td>{{ r.ingresos - r.costos }}</td>", "<h1>Ganancias</h1><td>Ganancia</td>"):
            inf = mira(self.SUELTOS + self.RUTA, pantalla)
            self.assertEqual((inf.errores, inf.avisos), ([], []), pantalla)

    def test_si_la_pantalla_va_dentro_del_python_tampoco(self):
        inf = mira(self.SUELTOS + self.RUTA + 'HTML = "<td>Ganancia del mes</td>"\n', "<h1>Reportes</h1>")
        self.assertEqual((inf.errores, inf.avisos), ([], []))

    def test_la_que_no_usa_ninguna_pagina_no_cuenta(self):
        inf = mira(self.SUELTOS, "<h1>Reportes</h1>")
        self.assertEqual((inf.errores, inf.avisos), ([], []))


if __name__ == "__main__":
    unittest.main()
