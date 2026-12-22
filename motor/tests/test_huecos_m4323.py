"""Lo que la panadería de la m4323 entregó mal y el motor no vio: el local que llega en el formulario, producción vacía, doble
descuento de ingredientes, insumos comunes a todos los locales, pedidos sin tope ni teléfono válido, estados reabribles y un
cierre de caja con la fecha libre o que deja vender después."""
import ast
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.cierre_del_dia import cierre_del_dia
from agente.consumo_doble import consumo_doble
from agente.lineas_vacias import lineas_vacias
from agente.local_ajeno import local_ajeno
from agente.pedidos_mal import pedidos_mal
from agente.stock_comun import stock_comun

CABECERA = "import sqlite3\nfrom flask import Flask, request, jsonify, abort\napp = Flask(__name__)\n\n"
TABLAS = ["CREATE TABLE locales (id INTEGER PRIMARY KEY, nombre TEXT)",
          "CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT, local_id INTEGER, stock REAL)",
          "CREATE TABLE ventas (id INTEGER PRIMARY KEY, local_id INTEGER, total REAL, fecha TEXT)",
          "CREATE TABLE cierres_caja (id INTEGER PRIMARY KEY, local_id INTEGER, fecha TEXT, ventas_efectivo REAL, contado REAL)"]


def informe():
    inf = SimpleNamespace(errores=[], avisos=[])
    inf.aviso_arriba = inf.avisos.append
    return inf


def mira(detector, codigo: str, forma: str = "r", sql: list[str] | None = None, extra: dict[str, str] | None = None) -> list[str]:
    """forma «r» = (raiz, arboles, inf); «rs» = (raiz, arboles, sql, inf); «rbs» = (raiz, base, arboles, sql, inf)."""
    with tempfile.TemporaryDirectory() as d:
        raiz = Path(d).resolve()
        arboles = {}
        for nombre, texto in {"app.py": codigo, **(extra or {})}.items():
            p = raiz / nombre
            p.write_text(texto, encoding="utf-8")
            arboles[p] = ast.parse(texto)
        inf, sql = informe(), TABLAS if sql is None else sql
        if forma == "r":
            detector(raiz, arboles, inf)
        elif forma == "rs":
            detector(raiz, arboles, sql, inf)
        else:
            detector(raiz, raiz, arboles, sql, inf)
        return inf.errores


class LocalAjeno(unittest.TestCase):
    VENTA = CABECERA + '''@app.route("/venta", methods=["POST"])
def venta():
    local_id = request.form["local_id"]
    db.execute("INSERT INTO ventas (local_id, total, fecha) VALUES (?, ?, ?)", (local_id, request.form["total"], "hoy"))
    return "ok"

@app.route("/yo")
def yo():
    return jsonify(local=current_user.local_id)
'''

    def test_guarda_el_local_del_formulario(self):
        e = mira(local_ajeno, self.VENTA)
        self.assertEqual(len(e), 1)
        self.assertIn("venta()", e[0])

    def test_local_del_usuario_salvo_admin(self):
        c = self.VENTA.replace('local_id = request.form["local_id"]',
                               'local_id = current_user.local_id if not current_user.es_admin else request.form["local_id"]')
        self.assertEqual(mira(local_ajeno, c), [])

    def test_compara_con_el_del_usuario(self):
        c = self.VENTA.replace('    db.execute', '    if int(local_id) != current_user.local_id:\n        abort(403)\n    db.execute')
        self.assertEqual(mira(local_ajeno, c), [])

    def test_ruta_solo_del_dueno(self):
        c = self.VENTA.replace('def venta():', "@rol_required('admin')\ndef venta():")
        self.assertEqual(mira(local_ajeno, c), [])

    def test_sin_usuarios_por_local(self):
        self.assertEqual(mira(local_ajeno, self.VENTA.replace("current_user.local_id", "1")), [])


class CierreFecha(unittest.TestCase):
    CIERRE = CABECERA + '''@app.route("/cierre", methods=["POST"])
def cierre():
    fecha = request.form["fecha"]
    total = db.execute("SELECT SUM(total) FROM ventas WHERE local_id = ? AND fecha = ?", (current_user.local_id, fecha)).fetchone()[0]
    db.execute("INSERT INTO cierres_caja (local_id, fecha, ventas_efectivo, contado) VALUES (?, ?, ?, ?)",
               (current_user.local_id, fecha, total, request.form["contado"]))
    return "ok"

@app.route("/venta", methods=["POST"])
def venta():
    db.execute("INSERT INTO ventas (local_id, total, fecha) VALUES (?, ?, ?)", (current_user.local_id, request.form["total"], "hoy"))
    return "ok"
'''

    def con(self, c):
        return mira(cierre_del_dia, c, "rbs")

    def test_fecha_libre(self):
        e = [x for x in self.con(self.CIERRE) if "fecha tal como llega" in x]
        self.assertEqual(len(e), 1)

    def test_fecha_validada(self):
        c = self.CIERRE.replace('    fecha = request.form["fecha"]\n',
                                '    fecha = date.fromisoformat(request.form["fecha"])\n    if fecha > date.today():\n        abort(400)\n')
        self.assertEqual([x for x in self.con(c) if "fecha tal como llega" in x], [])

    def test_fecha_convertida_pero_no_comparada(self):
        c = self.CIERRE.replace('    fecha = request.form["fecha"]\n',
                                '    fecha = date.fromisoformat(request.form["fecha"]).isoformat()\n')
        self.assertEqual(len([x for x in self.con(c) if "fecha tal como llega" in x]), 1)

    def test_venta_despues_del_cierre(self):
        e = [x for x in self.con(self.CIERRE) if "después del cierre" in x]
        self.assertEqual(len(e), 1)
        self.assertIn("venta()", e[0])

    def test_venta_que_mira_el_cierre(self):
        c = self.CIERRE.replace('    db.execute("INSERT INTO ventas',
                                '    if db.execute("SELECT 1 FROM cierres_caja WHERE local_id = ? AND fecha = ?", (current_user.local_id, "hoy")).fetchone():\n'
                                '        abort(409)\n    db.execute("INSERT INTO ventas')
        self.assertEqual([x for x in self.con(c) if "después del cierre" in x], [])

    def test_una_funcion_de_test_no_cuenta_como_venta(self):
        c = self.CIERRE.replace("def venta():", "def test_venta():").replace('@app.route("/venta", methods=["POST"])\n', "")
        self.assertEqual([x for x in self.con(c) if "después del cierre" in x], [])


class LineasVacias(unittest.TestCase):
    PRODUCE = CABECERA + '''@app.route("/produccion", methods=["POST"])
def produccion():
    datos = request.get_json()
    hecho = {}
    for fila in datos["filas"]:
        c = float(fila.get("cantidad") or 0)
        if c <= 0:
            continue
        hecho[fila["id"]] = c
    db.execute("INSERT INTO producciones (local_id, fecha) VALUES (?, ?)", (1, "hoy"))
    return "ok"
'''

    def test_guarda_con_todas_las_lineas_saltadas(self):
        e = mira(lineas_vacias, self.PRODUCE)
        self.assertEqual(len(e), 1)
        self.assertIn("produccion()", e[0])

    def test_rechaza_si_no_queda_nada(self):
        c = self.PRODUCE.replace("    db.execute", "    if not hecho:\n        return jsonify(error='sin lineas'), 400\n    db.execute")
        self.assertEqual(mira(lineas_vacias, c), [])

    def test_aborta_si_no_queda_nada(self):
        c = self.PRODUCE.replace("    db.execute", "    if len(hecho) == 0:\n        abort(400)\n    db.execute")
        self.assertEqual(mira(lineas_vacias, c), [])

    def test_lo_pasa_a_una_funcion_de_la_casa(self):
        c = self.PRODUCE.replace('    db.execute("INSERT INTO producciones (local_id, fecha) VALUES (?, ?)", (1, "hoy"))',
                                 '    guardar(hecho)\n    db.execute("INSERT INTO producciones (local_id, fecha) VALUES (?, ?)", (1, "hoy"))')
        c = "def guardar(h):\n    return h\n\n" + c
        self.assertEqual(mira(lineas_vacias, c), [])

    def test_insercion_solo_dentro_del_bucle(self):
        c = self.PRODUCE.replace('    db.execute("INSERT INTO producciones (local_id, fecha) VALUES (?, ?)", (1, "hoy"))',
                                 '    for k, v in hecho.items():\n        db.execute("INSERT INTO producciones (local_id, fecha) VALUES (?, ?)", (k, v))')
        self.assertEqual(mira(lineas_vacias, c), [])


class PedidosEstados(unittest.TestCase):
    ESTADOS = CABECERA + '''ESTADOS = ["pendiente", "en_produccion", "listo", "entregado", "cancelado"]

@app.route("/pedidos/<int:pid>/estado", methods=["POST"])
def cambiar_estado(pid):
    nuevo = request.form["estado"]
    if nuevo not in ESTADOS:
        abort(400)
    db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (nuevo, pid))
    return "ok"
'''
    TABLAS = (*TABLAS, "CREATE TABLE pedidos (id INTEGER PRIMARY KEY, estado TEXT, cliente_telefono TEXT)")

    def con(self, c):
        return mira(pedidos_mal, c, "rs", sql=self.TABLAS)

    def test_estado_que_llega_sin_mirar_el_actual(self):
        e = [x for x in self.con(self.ESTADOS) if "sin mirar el que ya tiene" in x]
        self.assertEqual(len(e), 1)
        self.assertIn("cambiar_estado()", e[0])

    def test_con_venta_al_entregar_avisa_una_sola_vez(self):
        c = self.ESTADOS.replace('    return "ok"', '    if nuevo == "entregado":\n        db.execute("UPDATE productos SET stock = stock - 1 WHERE id = ?", (pid,))\n    return "ok"')
        e = [x for x in self.con(c) if "cambiar_estado()" in x]
        self.assertEqual(len(e), 1)
        self.assertIn("pone al pedido el estado", e[0])

    def test_mira_el_estado_actual(self):
        c = self.ESTADOS.replace('    db.execute("UPDATE pedidos SET estado',
                                 '    fila = db.execute("SELECT * FROM pedidos WHERE id = ?", (pid,)).fetchone()\n'
                                 '    if fila["estado"] in ("entregado", "cancelado"):\n        abort(409)\n    db.execute("UPDATE pedidos SET estado')
        self.assertEqual([x for x in self.con(c) if "sin mirar el que ya tiene" in x], [])

    def test_where_con_el_estado(self):
        c = self.ESTADOS.replace("WHERE id = ?\", (nuevo, pid)", "WHERE id = ? AND estado NOT IN ('entregado', 'cancelado')\", (nuevo, pid)")
        self.assertEqual([x for x in self.con(c) if "sin mirar el que ya tiene" in x], [])

    def test_sin_estados_de_cierre(self):
        c = self.ESTADOS.replace('"entregado", "cancelado"', '"abierto", "otro"').replace("entregado", "otro")
        self.assertEqual([x for x in self.con(c) if "sin mirar el que ya tiene" in x], [])

    def test_metodo_del_modelo_con_el_mismo_nombre(self):
        c = CABECERA + '''ESTADOS = ["pendiente", "listo", "entregado", "cancelado"]

class Pedido:
    def cambiar_estado(self, nuevo):
        self.estado = nuevo
        if nuevo == "entregado":
            db.execute("UPDATE productos SET stock = stock - 1")

@app.route("/pedidos/<int:pid>/estado", methods=["POST"])
def cambiar_estado(pid):
    pedido = Pedido.query.get(pid)
    nuevo = request.form["estado"]
    if nuevo not in ESTADOS:
        abort(400)
    pedido.cambiar_estado(nuevo)
    return "ok"
'''
        e = [x for x in self.con(c) if "sin mirar el que ya tiene" in x]
        self.assertEqual(len(e), 1)
        c2 = c.replace("        self.estado = nuevo\n", '        if self.estado in ("entregado", "cancelado"):\n            raise ValueError("cerrado")\n        self.estado = nuevo\n')
        self.assertEqual([x for x in self.con(c2) if "sin mirar el que ya tiene" in x], [])


class PedidoCantidadYTelefono(unittest.TestCase):
    PEDIDO = CABECERA + '''@app.route("/pedidos", methods=["POST"])
def nuevo_pedido():
    cantidad = int(request.form["cantidad"])
    if cantidad <= 0:
        return jsonify(error="cantidad"), 400
    telefono = request.form["cliente_telefono"]
    db.execute("INSERT INTO pedidos (cliente_telefono, cantidad) VALUES (?, ?)", (telefono, cantidad))
    return "ok"
'''
    TABLAS = (*TABLAS, "CREATE TABLE pedidos (id INTEGER PRIMARY KEY, estado TEXT, cliente_telefono TEXT, cantidad INTEGER)")

    def con(self, c):
        return mira(pedidos_mal, c, "rs", sql=self.TABLAS)

    def test_sin_tope_de_cantidad(self):
        e = [x for x in self.con(self.PEDIDO) if "cualquier cantidad grande" in x]
        self.assertEqual(len(e), 1)

    def test_con_tope_de_cantidad(self):
        c = self.PEDIDO.replace("cantidad <= 0", "cantidad <= 0 or cantidad > 1000")
        self.assertEqual([x for x in self.con(c) if "cualquier cantidad grande" in x], [])

    def test_telefono_sin_comprobar(self):
        e = [x for x in self.con(self.PEDIDO) if "teléfono del pedido" in x]
        self.assertEqual(len(e), 1)

    def test_telefono_comprobado(self):
        for comprueba in ("if len(telefono) < 7:\n        abort(400)\n", "if not telefono.isdigit():\n        abort(400)\n",
                          "telefono = validar_telefono(telefono)\n"):
            c = self.PEDIDO.replace("    db.execute", "    " + comprueba + "    db.execute")
            self.assertEqual([x for x in self.con(c) if "teléfono del pedido" in x], [], comprueba)

    def test_lista_de_cantidades(self):
        c = CABECERA + '''@app.route("/pedidos", methods=["POST"])
def nuevo_pedido():
    for cant in request.form.getlist("cantidad"):
        cant_f = float(cant)
        if cant_f <= 0:
            continue
        db.execute("INSERT INTO pedidos (cliente_telefono, cantidad) VALUES (?, ?)", (request.form["cliente_telefono"], cant_f))
    return "ok"
'''
        self.assertEqual(len([x for x in self.con(c) if "cualquier cantidad grande" in x]), 1)


class ConsumoDoble(unittest.TestCase):
    DOBLE = CABECERA + '''@app.route("/produccion", methods=["POST"])
def nueva_produccion():
    db.execute("INSERT INTO producciones (producto_id, cantidad) VALUES (?, ?)", (1, 5))
    db.execute("UPDATE insumos SET stock = stock - ? WHERE id = ?", (2, 1))
    db.execute("UPDATE productos SET stock = stock + ? WHERE id = ?", (5, 1))
    return "ok"

@app.route("/ventas", methods=["POST"])
def nueva_venta():
    db.execute("INSERT INTO ventas (producto_id, cantidad) VALUES (?, ?)", (1, 5))
    db.execute("UPDATE insumos SET stock = stock - ? WHERE id = ?", (2, 1))
    return "ok"
'''

    def test_los_dos_bajan_los_ingredientes(self):
        e = mira(consumo_doble, self.DOBLE)
        self.assertEqual(len(e), 1)
        self.assertIn("insumos", e[0])

    def test_la_venta_solo_baja_el_producto(self):
        c = self.DOBLE.replace("""    db.execute("INSERT INTO ventas (producto_id, cantidad) VALUES (?, ?)", (1, 5))
    db.execute("UPDATE insumos SET stock = stock - ? WHERE id = ?", (2, 1))""",
                               """    db.execute("INSERT INTO ventas (producto_id, cantidad) VALUES (?, ?)", (1, 5))
    db.execute("UPDATE productos SET stock = stock - ? WHERE id = ?", (5, 1))""")
        self.assertEqual(mira(consumo_doble, c), [])

    def test_solo_baja_al_producir(self):
        c = self.DOBLE.replace("""    db.execute("INSERT INTO ventas (producto_id, cantidad) VALUES (?, ?)", (1, 5))
    db.execute("UPDATE insumos SET stock = stock - ? WHERE id = ?", (2, 1))""",
                               """    db.execute("INSERT INTO ventas (producto_id, cantidad) VALUES (?, ?)", (1, 5))""")
        self.assertEqual(mira(consumo_doble, c), [])

    def test_baja_desde_una_funcion_de_la_casa(self):
        c = self.DOBLE.replace("""    db.execute("INSERT INTO ventas (producto_id, cantidad) VALUES (?, ?)", (1, 5))
    db.execute("UPDATE insumos SET stock = stock - ? WHERE id = ?", (2, 1))""",
                               """    db.execute("INSERT INTO ventas (producto_id, cantidad) VALUES (?, ?)", (1, 5))
    gastar_insumos(1)""") + '''
def gastar_insumos(i):
    db.execute("UPDATE insumos SET stock = stock - ? WHERE id = ?", (2, i))
'''
        self.assertEqual(len(mira(consumo_doble, c)), 1)


class MermaNoEsProducir(unittest.TestCase):
    VENTA = '''
@app.route("/ventas", methods=["POST"])
def nueva_venta():
    db.execute("UPDATE productos SET stock = stock - ? WHERE id = ?", (5, 1))
    return "ok"
'''

    def con(self, ruta, nombre, *ordenes):
        cuerpo = "".join(f'    db.execute("{o}", (2, 1))\n' for o in ordenes)
        return mira(consumo_doble, CABECERA + f'@app.route("{ruta}", methods=["POST"])\ndef {nombre}():\n{cuerpo}    return "ok"\n' + self.VENTA)

    def test_la_merma_colgada_de_produccion(self):
        self.assertEqual(self.con("/produccion/merma", "registrar_merma", "UPDATE productos SET stock = stock - ? WHERE id = ?"), [])

    def test_la_merma_apuntada_como_merma_de_produccion(self):
        self.assertEqual(self.con("/produccion/merma", "registrar_merma", "INSERT INTO mermas_produccion (a, b) VALUES (?, ?)",
                                  "UPDATE productos SET stock = stock - ? WHERE id = ?"), [])

    def test_la_direccion_sola_no_basta(self):
        self.assertEqual(self.con("/produccion/salida", "registrar", "UPDATE productos SET stock = stock - ? WHERE id = ?"), [])

    def test_la_direccion_con_algo_que_sube_si_es_producir(self):
        venta = self.VENTA.replace("productos", "insumos")
        c = (CABECERA + '''@app.route("/produccion", methods=["POST"])
def registrar():
    db.execute("UPDATE insumos SET stock = stock - ? WHERE id = ?", (2, 1))
    db.execute("UPDATE productos SET stock = stock + ? WHERE id = ?", (5, 1))
    return "ok"
''' + venta)
        self.assertEqual(len(mira(consumo_doble, c)), 1)


class InsumosComunes(unittest.TestCase):
    CODIGO = CABECERA + '''@app.route("/produccion", methods=["POST"])
def nueva_produccion():
    db.execute("INSERT INTO producciones (local_id, producto_id) VALUES (?, ?)", (current_user.local_id, 1))
    db.execute("UPDATE insumos SET stock = stock - ? WHERE id = ?", (2, 1))
    return "ok"

@app.route("/ventas", methods=["POST"])
def nueva_venta():
    db.execute("INSERT INTO ventas (local_id, total) VALUES (?, ?)", (current_user.local_id, 3))
    return "ok"
'''
    ESQUEMA = ("CREATE TABLE locales (id INTEGER PRIMARY KEY, nombre TEXT)",
               "CREATE TABLE insumos (id INTEGER PRIMARY KEY, nombre TEXT, stock REAL)",
               "CREATE TABLE producciones (id INTEGER PRIMARY KEY, local_id INTEGER, producto_id INTEGER)",
               "CREATE TABLE ventas (id INTEGER PRIMARY KEY, local_id INTEGER, total REAL)")

    def con(self, codigo):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d).resolve()
            p = raiz / "app.py"
            p.write_text(codigo, encoding="utf-8")
            import sqlite3
            c = sqlite3.connect(raiz / "panaderia.db")
            for s in self.ESQUEMA:
                c.execute(s)
            c.executemany("INSERT INTO locales (nombre) VALUES (?)", [("Centro",), ("Norte",), ("Sur",)])
            c.commit()
            c.close()
            inf = informe()
            stock_comun(raiz, raiz, {p: ast.parse(codigo)}, self.ESQUEMA, inf)
            return inf.errores

    def test_insumos_compartidos(self):
        e = [x for x in self.con(self.CODIGO) if "ingredientes" in x]
        self.assertEqual(len(e), 1)
        self.assertIn("insumos.stock", e[0])

    def test_con_almacen_central(self):
        c = self.CODIGO + "\n# el almacén central reparte a todos los locales\n"
        self.assertEqual([x for x in self.con(c) if "ingredientes" in x], [])


if __name__ == "__main__":
    unittest.main()
