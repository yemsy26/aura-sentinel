"""Lo que la panadería de la m4319 entregó mal y el motor no vio: cuentas del README que no existen, un solo stock para varios
locales, cancelar sin devolver lo descontado al crear y un cierre de caja que se repite y cuenta encargos sin cobrar."""
import ast
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from agente.acabado import acabado
from agente.cierre_del_dia import cierre_del_dia
from agente.cuentas_web import nombres_de_la_base, parejas_tabla_md
from agente.pedidos_mal import pedidos_mal
from agente.stock_comun import stock_comun

README = "## Cuentas\n\n| Usuario | Contraseña | Rol |\n|---|---|---|\n| juan | juan123 | cajero |\n| maria | maria123 | panadero |\n\nFin."

PEDIDOS = '''
def crear_pedido(conn, producto_id, cantidad):
    conn.execute("INSERT INTO pedidos (producto_id, cantidad, estado) VALUES (?, ?, 'pendiente')", (producto_id, cantidad))
    conn.execute("UPDATE productos SET stock = stock - ? WHERE id = ?", (cantidad, producto_id))

def cambiar_estado(conn, pedido_id, estado):
    ESTADOS = ['pendiente', 'entregado', 'cancelado']
    if estado not in ESTADOS:
        return
    conn.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (estado, pedido_id))
'''

VENDER = '''
def vender(conn, producto_id, cantidad):
    conn.execute("UPDATE productos SET stock = stock - ? WHERE id = ?", (cantidad, producto_id))
'''

CIERRE = '''
def cerrar(conn, local_id, fecha):
    ventas = conn.execute("SELECT SUM(total) FROM ventas WHERE local_id = ? AND fecha = ?", (local_id, fecha)).fetchone()[0]
    encargos = conn.execute("SELECT SUM(total) FROM pedidos WHERE local_id = ? AND fecha = ? AND estado != 'cancelado'", (local_id, fecha)).fetchone()[0]
    conn.execute("INSERT INTO cierres_caja (local_id, fecha, total) VALUES (?, ?, ?)", (local_id, fecha, ventas + encargos))

def cobrar(conn, local_id, total):
    conn.execute("INSERT INTO ventas (local_id, fecha, total) VALUES (?, date('now'), ?)", (local_id, total))

def entregar(conn, pedido_id):
    conn.execute("UPDATE pedidos SET estado = 'entregado' WHERE id = ?", (pedido_id,))
'''

ESQUEMA = """CREATE TABLE cierres_caja (id INTEGER PRIMARY KEY, local_id INTEGER, fecha TEXT, total REAL);
CREATE TABLE pedidos (id INTEGER PRIMARY KEY, local_id INTEGER, fecha TEXT, total REAL, estado TEXT);
CREATE TABLE ventas (id INTEGER PRIMARY KEY, local_id INTEGER, fecha TEXT, total REAL);"""

TABLAS = ["CREATE TABLE locales (id INTEGER PRIMARY KEY, nombre TEXT)",
          "CREATE TABLE producciones (id INTEGER PRIMARY KEY, local_id INTEGER, producto_id INTEGER, cantidad REAL)",
          "CREATE TABLE ventas (id INTEGER PRIMARY KEY, local_id INTEGER, total REAL)",
          "CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT, precio REAL, stock REAL)"]


def informe():
    inf = SimpleNamespace(errores=[], avisos=[], hechos={})
    inf.aviso_arriba = inf.avisos.append
    return inf


def base(raiz: Path, tablas: list[str], locales: int = 2) -> None:
    with closing(sqlite3.connect(raiz / "datos.db")) as con:
        for t in tablas:
            con.execute(t)
        con.executemany("INSERT INTO locales (nombre) VALUES (?)", [(f"Local {i}",) for i in range(locales)])
        con.commit()


class CuentasDelReadme(unittest.TestCase):
    def test_tabla_markdown(self):
        self.assertEqual(parejas_tabla_md(README), [("juan", "juan123"), ("maria", "maria123")])

    def test_tabla_de_cuentas_por_crear(self):
        self.assertEqual(parejas_tabla_md("Crea estas cuentas desde el panel:\n\n" + README.split("\n\n", 1)[1]), [])

    def test_nombres_de_la_base(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d).resolve()
            with closing(sqlite3.connect(raiz / "app.db")) as con:
                con.execute("CREATE TABLE usuarios (id INTEGER PRIMARY KEY, username TEXT, password_hash TEXT)")
                con.execute("INSERT INTO usuarios (username, password_hash) VALUES ('Admin', 'x')")
                con.commit()
            self.assertEqual(nombres_de_la_base(raiz), {"admin"})


class CancelarTrasCrear(unittest.TestCase):
    def mira(self, codigo: str) -> list[str]:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d).resolve() / "app.py"
            p.write_text(codigo, encoding="utf-8")
            inf = informe()
            pedidos_mal(p.parent, {p: ast.parse(codigo)}, [], inf)
            return [e for e in inf.errores if "Cancelar no devuelve" in e]

    def test_cancelar_no_devuelve(self):
        errores = self.mira(PEDIDOS)
        self.assertEqual(len(errores), 1)
        self.assertIn("crear_pedido()", errores[0])
        self.assertIn("«cancelado»", errores[0])

    def test_cancelar_que_devuelve(self):
        self.assertEqual(self.mira(PEDIDOS + '    conn.execute("UPDATE productos SET stock = stock + 1 WHERE id = ?", (1,))\n'), [])

    def test_cancelado_aparte(self):
        self.assertEqual(self.mira(PEDIDOS.replace("    if estado not in ESTADOS:", "    if estado == 'cancelado':\n        return\n    if estado not in ESTADOS:")), [])


class StockComun(unittest.TestCase):
    def mira(self, tablas: list[str], locales: int = 2, codigo: str = VENDER) -> list[str]:
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d).resolve()
            base(raiz, tablas, locales)
            (raiz / "app.py").write_text(codigo, encoding="utf-8")
            inf = informe()
            stock_comun(raiz, raiz, {raiz / "app.py": ast.parse(codigo)}, [], inf)
            return inf.errores

    def test_un_solo_stock(self):
        errores = self.mira(TABLAS)
        self.assertEqual(len(errores), 1)
        self.assertIn("Un solo stock para todos los locales", errores[0])
        self.assertIn("«productos.stock»", errores[0])

    def test_stock_por_local(self):
        self.assertEqual(self.mira([*TABLAS, "CREATE TABLE stock_local (producto_id INTEGER, local_id INTEGER, cantidad REAL)"]), [])

    def test_un_local(self):
        self.assertEqual(self.mira(TABLAS, locales=1), [])

    def test_solo_ingredientes(self):
        errores = self.mira([t.replace("productos", "ingredientes") for t in TABLAS], codigo=VENDER.replace("productos", "ingredientes"))
        self.assertFalse([e for e in errores if "Un solo stock para todos los locales" in e])
        self.assertEqual(len(errores), 1)
        self.assertIn("Los ingredientes («ingredientes.stock») son una sola cantidad", errores[0])


class CierreDelDia(unittest.TestCase):
    def mira(self, codigo: str = CIERRE, esquema: str = ESQUEMA) -> list[str]:
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d).resolve()
            (raiz / "app.py").write_text(codigo, encoding="utf-8")
            inf = informe()
            cierre_del_dia(raiz, raiz, {raiz / "app.py": ast.parse(codigo)}, [esquema], inf)
            return inf.errores

    def test_cierre_repetido_y_encargos(self):
        errores = self.mira()
        self.assertEqual(len(errores), 1)
        for texto in ("app.py:2", "se puede hacer dos veces", "sigue aceptando ventas", "encargos sin entregar ni cobrar"):
            self.assertIn(texto, errores[0])

    def test_unico_por_dia(self):
        errores = self.mira(esquema=ESQUEMA.replace("total REAL);", "total REAL, UNIQUE(local_id, fecha));", 1))
        self.assertEqual(len(errores), 1)
        self.assertNotIn("dos veces", errores[0])
        self.assertIn("sigue aceptando ventas", errores[0])
        self.assertIn("encargos sin entregar ni cobrar", errores[0])

    def test_mira_si_ya_cerro(self):
        mira = '    if conn.execute("SELECT id FROM cierres_caja WHERE local_id = ? AND fecha = ?", (local_id, fecha)).fetchone():\n        return\n'
        errores = self.mira(CIERRE.replace("def cerrar(conn, local_id, fecha):\n", "def cerrar(conn, local_id, fecha):\n" + mira))
        self.assertEqual(len(errores), 1)
        self.assertNotIn("dos veces", errores[0])

    def test_cierre_por_turno(self):
        self.assertEqual(self.mira(esquema=ESQUEMA.replace("total REAL);", "total REAL, abierta INTEGER);", 1)), [])

    def test_solo_entregados(self):
        errores = self.mira(CIERRE.replace("estado != 'cancelado'", "estado = 'entregado'"))
        self.assertNotIn("encargos sin entregar", errores[0])

    def test_encargos_con_pago(self):
        errores = self.mira(esquema=ESQUEMA.replace("estado TEXT", "estado TEXT, pagado REAL"))
        self.assertNotIn("encargos sin entregar", errores[0])


class Enchufados(unittest.TestCase):
    def test_acabado_los_llama(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d).resolve()
            base(raiz, TABLAS)
            (raiz / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n" + VENDER + CIERRE, encoding="utf-8")
            (raiz / "esquema.sql").write_text(ESQUEMA, encoding="utf-8")
            inf = informe()
            acabado(raiz, raiz, inf)
            todo = "\n".join(inf.errores + inf.avisos)
            self.assertIn("Un solo stock para todos los locales", todo)
            self.assertIn("se puede hacer dos veces", todo)


if __name__ == "__main__":
    unittest.main()
