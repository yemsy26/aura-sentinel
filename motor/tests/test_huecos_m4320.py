"""Lo que la panadería de la m4320 entregó mal y el motor no vio: consultas a columnas que no existen, cantidades sin mirar,
stock de otro local por id, un ajuste que toca todos los locales, el local 1 por defecto, entregar un pedido dos veces
y un cierre de caja con lo «esperado» tecleado."""
import ast
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import verificacion
from agente.cierre_del_dia import cierre_del_dia
from agente.consultas_rotas import consultas_rotas
from agente.otro_local import otro_local
from agente.pedidos_mal import pedidos_mal
from agente.proyecto import Informe

TABLAS = ["CREATE TABLE locales (id INTEGER PRIMARY KEY, nombre TEXT)",
          "CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT, local_id INTEGER, stock REAL)",
          "CREATE TABLE ventas (id INTEGER PRIMARY KEY, local_id INTEGER, total REAL, fecha TEXT)",
          "CREATE TABLE pedidos (id INTEGER PRIMARY KEY, estado TEXT)",
          "CREATE TABLE cierres_caja (id INTEGER PRIMARY KEY, local_id INTEGER, fecha TEXT, ventas_efectivo REAL, contado REAL)"]


def informe():
    inf = SimpleNamespace(errores=[], avisos=[])
    inf.aviso_arriba = inf.avisos.append
    return inf


def mira(detector, codigo: str, sql: list[str] | None = None, con_base: bool = False) -> list[str]:
    with tempfile.TemporaryDirectory() as d:
        raiz = Path(d).resolve()
        p = raiz / "app.py"
        p.write_text(codigo, encoding="utf-8")
        inf, arboles, sql = informe(), {p: ast.parse(codigo)}, TABLAS if sql is None else sql
        detector(raiz, raiz, arboles, sql, inf) if con_base else detector(raiz, arboles, sql, inf)
        return inf.errores


CABECERA = "import sqlite3\nfrom flask import Flask, request, jsonify\napp = Flask(__name__)\n\n"


class ConsultasRotas(unittest.TestCase):
    def test_columna_que_no_existe(self):
        c = CABECERA + '@app.route("/x")\ndef x():\n    return jsonify(db.execute("SELECT precio_final FROM productos").fetchall())\n'
        e = mira(consultas_rotas, c)
        self.assertEqual(len(e), 1)
        self.assertIn("precio_final", e[0])

    def test_consulta_valida(self):
        c = CABECERA + '@app.route("/x")\ndef x():\n    return jsonify(db.execute("SELECT nombre, stock FROM productos").fetchall())\n'
        self.assertEqual(mira(consultas_rotas, c), [])

    def test_columna_que_el_codigo_migra(self):
        c = CABECERA + ('NUEVAS = [("precio_final", "REAL")]\n'
                        'def migrar():\n    for col, tipo in NUEVAS:\n        db.execute(f"ALTER TABLE productos ADD COLUMN {col} {tipo}")\n'
                        '@app.route("/x")\ndef x():\n    return jsonify(db.execute("SELECT precio_final FROM productos").fetchall())\n')
        self.assertEqual(mira(consultas_rotas, c), [])

    def test_consulta_escrita_en_trozos_no_es_un_error(self):
        c = CABECERA + ('desde = "FROM productos p"\n@app.route("/x")\ndef x():\n'
                        '    return jsonify(db.execute("SELECT p.stock AS n " + desde).fetchall())\n')
        self.assertEqual(mira(consultas_rotas, c), [])

    def test_con_su_from_se_mira_aunque_se_le_anada_algo(self):
        c = CABECERA + ('@app.route("/x")\ndef x():\n'
                        '    return jsonify(db.execute("SELECT precio_final FROM productos " + orden).fetchall())\n')
        self.assertEqual(len(mira(consultas_rotas, c)), 1)

    def test_el_error_dice_las_columnas_que_si_hay(self):
        c = CABECERA + '@app.route("/x")\ndef x():\n    return jsonify(db.execute("SELECT precio_final FROM productos").fetchall())\n'
        self.assertIn("productos tiene: id, nombre, local_id, stock", mira(consultas_rotas, c)[0])


class FilaSinEsaColumna(unittest.TestCase):
    """m4326: se cambió el SELECT y no la línea que lee la fila."""

    def mira(self, cuerpo: str) -> list[str]:
        return mira(consultas_rotas, CABECERA + cuerpo)

    def test_clave_que_la_consulta_no_trae(self):
        e = self.mira('def x(pid):\n    prod = uno("SELECT stock FROM productos WHERE id = ?", (pid,))\n'
                      '    return prod["costo_promedio"]\n')
        self.assertEqual(len(e), 1)
        self.assertIn('prod["costo_promedio"]', e[0])
        self.assertIn("solo trae: stock", e[0])

    def test_en_bucles_y_listas(self):
        for cuerpo in ('def x():\n    for p in consultar("SELECT id, nombre FROM productos"):\n        print(p["stock"])\n',
                       'def x():\n    filas = db.execute("SELECT nombre FROM productos").fetchall()\n'
                       '    return [f["stock"] for f in filas]\n',
                       'def x():\n    p = db.execute("SELECT * FROM productos").fetchone()\n    return p["precio"]\n'):
            self.assertEqual(len(self.mira(cuerpo)), 1, cuerpo)

    def test_no_avisa_de_lo_que_si_puede_estar(self):
        for cuerpo in (
            'def x():\n    p = uno("SELECT stock AS hay, nombre FROM productos")\n    return p["hay"], p["Nombre"]\n',
            'def x():\n    p = uno("SELECT nombre FROM productos")\n    p = dict(p)\n    p["extra"] = 1\n    return p["extra"]\n',
            'def x():\n    filas = consultar("SELECT nombre FROM productos")\n    completar(filas)\n'
            '    return [f["extra"] for f in filas]\n',
            'def x():\n    p = uno("SELECT nombre FROM productos")\n    def y(p):\n        return p["otra"]\n    return y\n',
            'def consultar(sql):\n    return [{"extra": 1, **dict(f)} for f in db.execute(sql)]\n'
            'def x():\n    return [f["extra"] for f in consultar("SELECT nombre FROM productos")]\n',
        ):
            self.assertEqual(self.mira(cuerpo), [], cuerpo)


class CantidadPedida(unittest.TestCase):
    VENDER = CABECERA + '''@app.route("/vender", methods=["POST"])
def vender():
    datos = request.get_json()
    for it in datos["items"]:
        db.execute("UPDATE productos SET stock = stock - ? WHERE id = ?", (it["cantidad"], it["id"]))
    return "ok"
'''

    def test_json_sin_mirar(self):
        e = [x for x in mira(pedidos_mal, self.VENDER) if "tal como llega" in x]
        self.assertEqual(len(e), 1)

    def test_con_control(self):
        c = self.VENDER.replace("    for it in", "    if any(float(i['cantidad']) <= 0 for i in datos['items']):\n        return 'no', 400\n    for it in")
        self.assertEqual([x for x in mira(pedidos_mal, c) if "tal como llega" in x], [])


class EntregarDosVeces(unittest.TestCase):
    ESTADO = CABECERA + '''@app.route("/pedido/<int:pid>/estado", methods=["POST"])
def estado(pid):
    nuevo = request.form["estado"]
    db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (nuevo, pid))
    if nuevo == "entregado":
        db.execute("UPDATE productos SET stock = stock - 1 WHERE id = 1")
    return "ok"
'''

    def test_sin_mirar_el_estado_actual(self):
        e = [x for x in mira(pedidos_mal, self.ESTADO) if "no impide salir de" in x]
        self.assertEqual(len(e), 1)

    def test_con_estado_actual(self):
        c = self.ESTADO.replace("    nuevo = request.form", "    ahora = db.execute('SELECT estado FROM pedidos WHERE id = ?', (pid,)).fetchone()\n"
                                "    if ahora['estado'] in ('entregado', 'cancelado'):\n        return 'no', 400\n    nuevo = request.form")
        self.assertEqual([x for x in mira(pedidos_mal, c) if "no impide salir de" in x], [])


class OtroLocal(unittest.TestCase):
    def test_id_de_otro_local(self):
        c = CABECERA + '''@app.route("/merma", methods=["POST"])
def merma():
    pid = request.form["producto_id"]
    db.execute("UPDATE productos SET stock = stock - 1 WHERE id=?", (pid,))
    return "ok"
'''
        self.assertEqual(len([x for x in mira(otro_local, c, con_base=True) if "sin mirar de qué local" in x]), 1)

    def test_con_el_local_de_quien_pide(self):
        c = CABECERA + '''@app.route("/merma", methods=["POST"])
def merma():
    pid = request.form["producto_id"]
    db.execute("UPDATE productos SET stock = stock - 1 WHERE id=? AND local_id=?", (pid, current_user.local_id))
    return "ok"
'''
        self.assertEqual([x for x in mira(otro_local, c, con_base=True) if "sin mirar de qué local" in x], [])

    def test_ajuste_a_todos_los_locales(self):
        c = CABECERA + '''@app.route("/ajustar", methods=["POST"])
def ajustar():
    nuevo = request.form["stock"]
    for l in db.execute("SELECT id FROM locales").fetchall():
        db.execute("UPDATE productos SET stock = ? WHERE id = ? AND local_id = ?", (nuevo, 1, l["id"]))
    return "ok"
'''
        self.assertEqual(len([x for x in mira(otro_local, c, con_base=True) if "en todos los locales a la vez" in x]), 1)

    def test_ajuste_a_un_local(self):
        c = CABECERA + '''@app.route("/ajustar", methods=["POST"])
def ajustar():
    nuevo = request.form["stock"]
    db.execute("UPDATE productos SET stock = ? WHERE id = ? AND local_id = ?", (nuevo, 1, current_user.local_id))
    return "ok"
'''
        self.assertEqual([x for x in mira(otro_local, c, con_base=True) if "en todos los locales a la vez" in x], [])

    def test_local_1_por_defecto(self):
        c = CABECERA + '''@app.route("/vender", methods=["POST"])
def vender():
    local_id = current_user.local_id if current_user.local_id else 1
    db.execute("INSERT INTO ventas (local_id, total) VALUES (?, ?)", (local_id, request.form["total"]))
    return "ok"
'''
        self.assertEqual(len([x for x in mira(otro_local, c, con_base=True) if "no tiene local" in x]), 1)

    def test_local_pedido_en_el_formulario_no_es_por_defecto(self):
        c = CABECERA + '''@app.route("/vender", methods=["POST"])
def vender():
    local_id = request.form.get("local_id", 1)
    db.execute("INSERT INTO ventas (local_id, total) VALUES (?, ?)", (local_id, request.form["total"]))
    return "ok"
'''
        self.assertEqual([x for x in mira(otro_local, c, con_base=True) if "no tiene local" in x], [])


class LocalPorDefectoSinStockPorLocal(unittest.TestCase):
    """r8v: el stock es global (sin local_id en productos), pero ventas sí lleva local."""

    GLOBAL = ("CREATE TABLE locales (id INTEGER PRIMARY KEY, nombre TEXT)",
              "CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT, stock REAL)",
              "CREATE TABLE ventas (id INTEGER PRIMARY KEY, local_id INTEGER, total REAL)")

    def test_cae_en_el_local_1(self):
        c = CABECERA + '''@app.route("/vender", methods=["POST"])
def vender():
    local_id = current_user.local_id or 1
    db.execute("INSERT INTO ventas (local_id, total) VALUES (?, ?)", (local_id, request.form["total"]))
    return "ok"
'''
        self.assertEqual(len([x for x in mira(otro_local, c, sql=self.GLOBAL, con_base=True) if "no tiene local" in x]), 1)

    def test_cantidad_por_defecto_no_es_local(self):
        c = CABECERA + '''@app.route("/vender", methods=["POST"])
def vender():
    cantidad = request.form.get("cantidad") or 1
    db.execute("INSERT INTO ventas (local_id, total) VALUES (?, ?)", (current_user.local_id, cantidad))
    return "ok"
'''
        self.assertEqual([x for x in mira(otro_local, c, sql=self.GLOBAL, con_base=True) if "no tiene local" in x], [])


class SeAcabaElTiempo(unittest.TestCase):
    def test_las_secciones_sin_abrir_se_dicen(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            raiz = Path(d)
            (raiz / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\napp.run()\n", encoding="utf-8")
            nav = {"errores": [], "avisos_js": [], "usuario": "admin", "sin_entrar": False, "secciones": 2, "formularios": 0, "menu_quieto": [],
                   "nuevo_sin_campos": [], "registro": False, "otro_puerto": None, "clave_a_la_vista": False, "cambio_clave": False,
                   "login_invisible": None, "sin_autorizacion": [], "sin_tiempo": ["Historial", "Reportes"]}
            r = {"errores": [], "rotos": [], "paginas": 3, "formularios": 1, "usuario": "admin", "sin_entrar": False, "entrar_js": True,
                 "navegador": nav, "plantillas": []}
            inf = Informe()
            with mock.patch.object(verificacion, "recorrer", return_value=r):
                verificacion.probar_web(raiz, raiz / "app.py", sys.executable, inf)
            sin = [a for a in inf.avisos if "SIN PROBAR" in a]
            self.assertEqual(len(sin), 1)
            self.assertIn("«Historial», «Reportes»", sin[0])
            self.assertIn("se acabó el tiempo", sin[0])


class CierreTecleado(unittest.TestCase):
    CIERRE = CABECERA + '''@app.route("/cierre", methods=["POST"])
def cierre():
    esperado = request.form["ventas_efectivo"]
    contado = request.form["contado"]
    db.execute("INSERT INTO cierres_caja (local_id, fecha, ventas_efectivo, contado) VALUES (?, ?, ?, ?)",
               (current_user.local_id, "hoy", esperado, contado))
    return "ok"
'''

    def test_esperado_tecleado(self):
        e = [x for x in mira(cierre_del_dia, self.CIERRE, con_base=True) if "tal como lo teclea" in x]
        self.assertEqual(len(e), 1)

    def test_esperado_sumado(self):
        c = self.CIERRE.replace('    esperado = request.form["ventas_efectivo"]\n',
                                '    esperado = db.execute("SELECT SUM(total) FROM ventas WHERE local_id = ? AND fecha = ?", (current_user.local_id, "hoy")).fetchone()[0]\n')
        self.assertEqual([x for x in mira(cierre_del_dia, c, con_base=True) if "tal como lo teclea" in x], [])


if __name__ == "__main__":
    unittest.main()
