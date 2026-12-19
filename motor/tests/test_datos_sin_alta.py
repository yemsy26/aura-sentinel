"""Datos que el sistema necesita y que nadie puede crear (m4311): un punto de venta sin ninguna forma de dar de alta un producto."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.datos_sin_alta import datos_sin_alta
from agente.proyecto import Informe

MODELOS = '''from flask_sqlalchemy import SQLAlchemy
db = SQLAlchemy()

class Producto(db.Model):
    __tablename__ = "productos"
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(80), nullable=False)

class Venta(db.Model):
    __tablename__ = "ventas"
    id = db.Column(db.Integer, primary_key=True)

class DetalleVenta(db.Model):
    __tablename__ = "detalle_ventas"
    id = db.Column(db.Integer, primary_key=True)
    venta_id = db.Column(db.Integer, db.ForeignKey("ventas.id"), nullable=False)
    producto_id = db.Column(db.Integer, db.ForeignKey("productos.id"), nullable=False)
'''
VENDER = '''from models import db, Producto, Venta, DetalleVenta

def vender(datos):
    v = Venta()
    db.session.add(v)
    for linea in datos:
        p = Producto.query.get(linea["id"])
        db.session.add(DetalleVenta(venta_id=v.id, producto_id=p.id))
    db.session.commit()
'''
SQL = '''import sqlite3
con = sqlite3.connect("datos.db")
con.execute("""CREATE TABLE IF NOT EXISTS productos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL)""")
con.execute("""CREATE TABLE IF NOT EXISTS ventas (id INTEGER PRIMARY KEY, producto_id INTEGER NOT NULL REFERENCES productos(id))""")

def productos():
    return con.execute("SELECT * FROM productos").fetchall()

def vender(pid):
    con.execute("INSERT INTO ventas (producto_id) VALUES (?)", (pid,))
'''


class DatosSinAlta(unittest.TestCase):
    def mirar(self, archivos: dict, filas: int = 0) -> Informe:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        raiz = Path(tmp.name)
        for nombre, texto in archivos.items():
            (raiz / nombre).parent.mkdir(parents=True, exist_ok=True)
            (raiz / nombre).write_text(texto, encoding="utf-8")
        if filas:
            con = sqlite3.connect(raiz / "datos.db")
            con.execute("CREATE TABLE productos (id INTEGER, nombre TEXT)")
            con.executemany("INSERT INTO productos VALUES (?, 'pan')", [(i,) for i in range(filas)])
            con.commit()
            con.close()
        inf = Informe()
        datos_sin_alta(raiz, raiz, inf)
        return inf

    def nada(self, archivos: dict) -> None:
        inf = self.mirar(archivos)
        self.assertEqual((inf.errores, inf.avisos), ([], []))

    def test_nadie_puede_crear_un_producto(self):
        [e] = self.mirar({"models.py": MODELOS, "ventas.py": VENDER}).errores
        self.assertTrue(e.startswith("models.py:4: «productos» (Producto) está vacía y NADIE puede llenarla"), e)
        self.assertIn("detalle_ventas la necesita", e)

    def test_lo_mismo_con_sql_a_mano(self):
        [e] = self.mirar({"app.py": SQL}).errores
        self.assertIn("«productos» está vacía y NADIE puede llenarla", e)

    def test_lo_que_solo_crean_las_pruebas_no_vale(self):
        self.assertEqual(len(self.mirar({"models.py": MODELOS, "ventas.py": VENDER,
                                         "tests/test_v.py": "from models import Producto\np = Producto(nombre='pan')\n"}).errores), 1)

    def test_si_la_base_ya_trae_filas_es_un_aviso(self):
        inf = self.mirar({"models.py": MODELOS, "ventas.py": VENDER}, filas=3)
        self.assertEqual(inf.errores, [])
        self.assertIn("solo existen las 3 que ya trae la base", inf.avisos[0])

    def test_con_alta_o_datos_iniciales_no_dice_nada(self):
        for alta in ("p = Producto(nombre='pan')\n", "for c in (Producto, Venta):\n    db.session.add(c(nombre='pan'))\n",
                     "Producto(**datos)\n", "crear(Producto, datos)\n"):
            with self.subTest(alta):
                self.nada({"models.py": MODELOS, "ventas.py": VENDER, "altas.py": "from models import *\n" + alta})

    def test_sql_con_alta_o_con_la_tabla_en_una_variable(self):
        for alta in ('con.execute("INSERT INTO productos (nombre) VALUES (?)", (n,))\n',
                     'con.execute(f"INSERT INTO {tabla} VALUES (?)", (n,))\n', "df.to_sql('productos', con)\n"):
            with self.subTest(alta):
                self.nada({"app.py": SQL + alta})
        self.nada({"app.py": SQL, "datos.sql": "INSERT INTO productos (nombre) VALUES ('pan');\n"})

    def test_un_programa_que_solo_lee_una_base_ajena(self):
        self.nada({"models.py": MODELOS, "lista.py": "from models import Producto\nprint(Producto.query.all())\n"})


if __name__ == "__main__":
    unittest.main()
