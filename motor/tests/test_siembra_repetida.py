"""Cada arranque añadía 5 productos repetidos a la base del negocio y verificar decía «0 errores» (m4325). Arranca webs de
verdad: se salta si no hay un intérprete con Flask (AURA_PRUEBA_PY_FLASK apunta a uno que sí)."""
import importlib.util
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from agente.siembra_repetida import REGISTRO, problemas

FUERA = (".venv", "__pycache__", ".agente")
PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)
APP = '''import sqlite3
from flask import Flask

app = Flask(__name__)


def init_db():
    con = sqlite3.connect("panaderia.db")
    con.execute("CREATE TABLE IF NOT EXISTS productos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL UNIQUE, precio REAL)")
    con.execute("CREATE TABLE IF NOT EXISTS stock (producto_id INTEGER, cantidad INTEGER)")
%s
    con.commit()
    con.close()


@app.route("/")
def inicio():
    return "ok"


@app.route("/alta", methods=["POST"])
def alta():
    sqlite3.connect("panaderia.db").execute("INSERT INTO productos (nombre) VALUES ('x')")
    return "ok"


init_db()
if __name__ == "__main__":
    app.run(port=5050)
'''
SIEMBRA = '''    for nombre in ("Pan", "Croissant"):
        con.execute("INSERT OR IGNORE INTO productos (nombre, precio) VALUES (?, 1.0)", (nombre,))'''


def sql(ruta, *ordenes):
    with closing(sqlite3.connect(ruta)) as con:
        for o in ordenes:
            con.execute(o)
        con.commit()


@unittest.skipUnless(PY_FLASK, "sin Flask en este intérprete (ni AURA_PRUEBA_PY_FLASK)")
class Siembra(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name).resolve()

    def probar(self, cuerpo, vieja=True, app=APP):
        (self.dir / "app.py").write_text(app % cuerpo, encoding="utf-8")
        if vieja:  # la base del negocio, creada antes de que el código declarara UNIQUE
            sql(self.dir / "panaderia.db", "CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, precio REAL)",
                "INSERT INTO productos (nombre, precio) VALUES ('Pan', 1.0)",
                "INSERT INTO productos (nombre, precio) VALUES ('Croissant', 1.0)")
        antes = (self.dir / "panaderia.db").read_bytes() if vieja else None
        res = problemas(self.dir, self.dir / "app.py", PY_FLASK, FUERA)
        if vieja:
            self.assertEqual((self.dir / "panaderia.db").read_bytes(), antes, "la base real no se toca")
        return res

    def test_base_vieja_sin_unique(self):
        [e] = self.probar(SIEMBRA)
        self.assertIn("«productos» 4 → 6 (2 repetidas", e)
        self.assertIn("se insertan en app.py:12 (init_db)", e)
        self.assertNotIn("app.py:24", e, "la ruta de alta no es la siembra")
        self.assertIn("no tiene UNIQUE en «nombre»", e)

    def test_base_nueva_con_unique_no_salta(self):
        self.assertEqual(self.probar(SIEMBRA, vieja=False), [])

    def test_siembra_que_comprueba_no_salta(self):
        self.assertEqual(self.probar('''    if not con.execute("SELECT COUNT(*) FROM productos").fetchone()[0]:
        con.execute("INSERT INTO productos (nombre) VALUES ('Pan')")'''), [])

    def test_registros_que_crecen_a_proposito_no_saltan(self):
        self.assertEqual(self.probar('''    con.execute("CREATE TABLE IF NOT EXISTS log_accesos (id INTEGER PRIMARY KEY, nombre TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS eventos (id INTEGER PRIMARY KEY, tipo TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS latidos (id INTEGER PRIMARY KEY, ok INTEGER, creado_en TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS apertura (id INTEGER PRIMARY KEY, nombre TEXT, fecha TEXT UNIQUE)")
    con.execute("INSERT INTO log_accesos (nombre) VALUES ('arranque')")
    con.execute("INSERT INTO eventos (tipo) VALUES ('inicio')")
    con.execute("INSERT INTO latidos (ok, creado_en) VALUES (1, datetime('now'))")
    con.execute("INSERT OR IGNORE INTO apertura (nombre, fecha) VALUES ('hoy', date('now'))")'''), [])

    def test_nombres_distintos_cada_vez_no_salta(self):
        self.assertEqual(self.probar('''    con.execute("CREATE TABLE IF NOT EXISTS tandas (id INTEGER PRIMARY KEY, nombre TEXT)")
    con.execute("INSERT INTO tandas (nombre) VALUES (hex(randomblob(8)))")'''), [])

    def test_sin_nombre_fila_identica(self):
        [e] = self.probar('''    con.execute("CREATE TABLE IF NOT EXISTS precios (id INTEGER PRIMARY KEY, producto_id INTEGER, precio REAL)")
    con.execute("INSERT INTO precios (producto_id, precio) VALUES (1, 2.5)")''')
        self.assertIn("«precios» 1 → 2 (1 repetida;", e)

    def test_orm(self):
        [e] = self.probar('''    pass''', vieja=False, app='''import sqlite3
from flask import Flask
from flask_sqlalchemy import SQLAlchemy

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///tienda.db"
db = SQLAlchemy(app)


class Local(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(50))


def seed():
%s
    db.session.add(Local(nombre="Centro"))
    db.session.commit()


with app.app_context():
    db.create_all()
    seed()
app.run()
''')
        self.assertIn("«local» 1 → 2", e)
        self.assertIn("app.py:17 (seed)", e)

    def test_base_por_ruta_absoluta_se_prueba_en_un_duplicado(self):
        real = self.dir / "panaderia.db"  # el programa la abre por ruta completa aunque se arranque desde la copia
        app = APP.replace('sqlite3.connect("panaderia.db")', f'sqlite3.connect(r"{real}")')
        [e] = self.probar(SIEMBRA, app=app)  # y probar() comprueba que sus bytes no cambian
        self.assertIn("repite datos (panaderia.db)", e)

    def test_base_fuera_del_proyecto_tampoco_se_toca(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        real = Path(t.name).resolve() / "datos.db"  # como una base en %APPDATA%
        sql(real, "CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, precio REAL)",
            "INSERT INTO productos (nombre, precio) VALUES ('Pan', 1.0)")
        antes = real.read_bytes()
        app = APP.replace('sqlite3.connect("panaderia.db")', f'sqlite3.connect(r"{real}")')
        [e] = self.probar(SIEMBRA, vieja=False, app=app)
        self.assertIn("repite datos (datos.db, fuera del proyecto)", e)
        self.assertEqual(real.read_bytes(), antes, "la base real no se toca")

    def test_siembra_en_un_proceso_hijo_no_toca_la_base_de_fuera(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        real = Path(t.name).resolve() / "datos.db"
        sql(real, "CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, precio REAL)",
            "INSERT INTO productos (nombre, precio) VALUES ('Pan', 1.0)")
        antes = real.read_bytes()
        (self.dir / "init_db.py").write_text(
            f'import sqlite3\ncon = sqlite3.connect(r"{real}")\n'
            'con.execute("INSERT OR IGNORE INTO productos (nombre, precio) VALUES (\'Pan\', 1.0)")\ncon.commit()\ncon.close()\n',
            encoding="utf-8")
        app = APP.replace("init_db()\nif", "import subprocess, sys\nsubprocess.run([sys.executable, 'init_db.py'], check=True)\nif")
        [e] = self.probar("    pass", vieja=False, app=app)
        self.assertIn("repite datos (datos.db, fuera del proyecto)", e)
        self.assertIn("init_db.py", e)
        self.assertEqual(real.read_bytes(), antes, "la base real no se toca")

    def test_nombre_en_otra_columna(self):
        for tabla, columna in (("clientes", "nombre_completo"), ("productos2", "nombre"), ("producto", "nombre_producto"),
                               ("clientes", "email")):
            with self.subTest(columna):
                (self.dir / "panaderia.db").unlink(missing_ok=True)
                [e] = self.probar(f'''    con.execute("CREATE TABLE IF NOT EXISTS {tabla} (id INTEGER PRIMARY KEY, {columna} TEXT, creado TEXT)")
    con.execute("INSERT INTO {tabla} ({columna}, creado) VALUES ('Ana', datetime('now', '+' || abs(random() % 999) || ' days'))")''',
                                  vieja=False)
                self.assertIn(f"«{tabla}» 1 → 2", e)

    def test_sin_sqlite_o_sin_arrancar_no_dice_nada(self):
        (self.dir / "app.py").write_text("import nada_de_esto  # sqlite\n", encoding="utf-8")
        self.assertEqual(problemas(self.dir, self.dir / "app.py", PY_FLASK, FUERA), [])

class Tablas(unittest.TestCase):
    def test_nombres_de_tabla(self):
        for t in ("log", "accesslog", "audit_log", "auditoria", "historial_precios", "movimientos_stock", "sesiones", "user_sessions", "runs", "job_runs", "latidos", "ejecuciones", "carritos", "cestas", "cart", "inicios", "aperturas"):
            self.assertTrue(REGISTRO.search(t), t)
        for t in ("catalogo", "catalog", "productos", "colaboradores", "locales", "estados", "usuarios", "stock_producto", "cartas", "apertura"):
            self.assertFalse(REGISTRO.search(t), t)


if __name__ == "__main__":
    unittest.main()
