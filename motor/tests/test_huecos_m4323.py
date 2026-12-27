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

    def con_freno(self, antes):
        c = self.ESTADOS.replace('    db.execute("UPDATE pedidos SET estado', antes + '    db.execute("UPDATE pedidos SET estado')
        return [x for x in self.con(c) if "sin mirar el que ya tiene" in x]

    FILA = '    fila = db.execute("SELECT * FROM pedidos WHERE id = ?", (pid,)).fetchone()\n'
    SALTOS = '    saltos = {"pendiente": ["listo"], "listo": ["entregado"]}\n'

    def test_mira_el_estado_actual_por_una_variable(self):
        for antes in (
            self.FILA + '    actual = fila["estado"]\n' + self.SALTOS + '    if nuevo not in saltos.get(actual, []):\n        abort(409)\n',
            self.FILA + '    actual = fila["estado"]\n' + self.SALTOS + '    permitidos = saltos[actual]\n    if nuevo not in permitidos:\n        abort(409)\n',
            '    actual = db.execute("SELECT estado FROM pedidos WHERE id = ?", (pid,)).fetchone()[0]\n    if not puede_pasar(actual, nuevo):\n        abort(409)\n',
            self.FILA + '    if fila.get("estado") == "cancelado":\n        abort(409)\n',
        ):
            with self.subTest(antes=antes):
                self.assertEqual(self.con_freno(antes), [])

    def test_variable_que_no_frena(self):
        for antes in (
            self.FILA + '    if not fila:\n        abort(404)\n',
            '    fila = db.execute("SELECT estado FROM pedidos WHERE id = ?", (pid,)).fetchone()\n    if fila is None:\n        abort(404)\n',
            '    datos = request.form\n    actual = datos["estado"]\n    if actual not in ESTADOS:\n        abort(400)\n',
        ):
            with self.subTest(antes=antes):
                self.assertEqual(len(self.con_freno(antes)), 1)

    def test_guarda_solo_si_el_estado_lo_permite(self):
        c = self.ESTADOS.replace('    db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (nuevo, pid))\n',
                                 self.FILA + self.SALTOS + '    if nuevo in saltos.get(fila["estado"], []):\n'
                                 '        db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (nuevo, pid))\n    else:\n        flash("No se puede")\n')
        self.assertEqual([x for x in self.con(c) if "sin mirar el que ya tiene" in x], [])
        # Si el `if` solo mira el estado que llega, el que ya tiene sigue sin mirarse.
        c2 = c.replace('if nuevo in saltos.get(fila["estado"], []):', 'if nuevo in ESTADOS:')
        self.assertEqual(len([x for x in self.con(c2) if "sin mirar el que ya tiene" in x]), 1)

    def test_estado_leido_por_posicion_o_con_mas_columnas(self):
        for antes in (
            '    fila = db.execute("SELECT estado, total FROM pedidos WHERE id = ?", (pid,)).fetchone()\n    if fila[0] in ("entregado", "cancelado"):\n        abort(409)\n',
            '    fila = db.execute("SELECT id, estado FROM pedidos WHERE id = ?", (pid,)).fetchone()\n    if fila[1] == "cancelado":\n        abort(409)\n',
            '    actual, total = db.execute("SELECT estado, total FROM pedidos WHERE id = ?", (pid,)).fetchone()\n    if actual == "cancelado":\n        abort(409)\n',
            '    cur = db.cursor()\n    cur.execute("SELECT estado FROM pedidos WHERE id = ?", (pid,))\n    fila = cur.fetchone()\n    if fila[0] == "cancelado":\n        abort(409)\n',
        ):
            with self.subTest(antes=antes):
                self.assertEqual(self.con_freno(antes), [])
        otra = '    fila = db.execute("SELECT estado, total FROM pedidos WHERE id = ?", (pid,)).fetchone()\n    if fila[1] > 100:\n        abort(409)\n'
        self.assertEqual(len(self.con_freno(otra)), 1, "mirar otra columna no es mirar el estado")

    def test_el_juicio_guardado_en_una_variable(self):
        antes = self.FILA + self.SALTOS + '    permitido = nuevo in saltos.get(fila["estado"], [])\n    if not permitido:\n        abort(409)\n'
        self.assertEqual(self.con_freno(antes), [])
        solo_llega = '    permitido = nuevo in ESTADOS\n    if not permitido:\n        abort(400)\n'
        self.assertEqual(len(self.con_freno(solo_llega)), 1)

    def test_lo_juzga_otra_funcion(self):
        validar = ('def validar_salto(pid, nuevo):\n    fila = db.execute("SELECT estado FROM pedidos WHERE id = ?", (pid,)).fetchone()\n'
                   '    if nuevo not in SALTOS[fila["estado"]]:\n        raise ValueError("salto no permitido")\n\n\n')
        recibe = 'def puede_cambiar(pedido, nuevo):\n    return nuevo in SALTOS[pedido["estado"]]\n\n\n'
        for funcion, antes in ((validar, '    validar_salto(pid, nuevo)\n'), (recibe, self.FILA + '    if not puede_cambiar(fila, nuevo):\n        abort(409)\n')):
            c = self.ESTADOS.replace('@app.route("/pedidos', funcion + '@app.route("/pedidos').replace(
                '    db.execute("UPDATE pedidos SET estado', antes + '    db.execute("UPDATE pedidos SET estado')
            with self.subTest(antes=antes):
                self.assertEqual([x for x in self.con(c) if "sin mirar el que ya tiene" in x], [])
        # Comprobar solo el estado que llega no es juzgar el salto.
        valido = 'def estado_valido(datos):\n    return datos["estado"] in ESTADOS\n\n\n'
        c = self.ESTADOS.replace('@app.route("/pedidos', valido + '@app.route("/pedidos').replace(
            '    db.execute("UPDATE pedidos SET estado', '    if not estado_valido(request.form):\n        abort(400)\n    db.execute("UPDATE pedidos SET estado')
        self.assertEqual(len([x for x in self.con(c) if "sin mirar el que ya tiene" in x]), 1)

    def test_frena_por_posicion_match_y_where_sin_sangria(self):
        por_match = self.FILA + '    match fila["estado"]:\n        case "entregado" | "cancelado":\n            abort(409)\n'
        for antes in (
            self.FILA + '    if fila[1] == "entregado":\n        abort(409)\n',
            self.FILA + '    if fila[1] in ("entregado", "cancelado"):\n        abort(409)\n',
            por_match,
            '    db.execute("""SELECT * FROM pedidos\nWHERE estado = \'pendiente\'""")\n',
        ):
            with self.subTest(antes=antes):
                self.assertEqual(self.con_freno(antes), [])

    def test_posicion_y_match_que_no_frenan(self):
        for antes in (
            '    partes = nuevo.split(":")\n    if partes[0] == "cancelado":\n        abort(400)\n',
            '    if request.form.getlist("estado")[0] == "cancelado":\n        abort(400)\n',
            '    match nuevo:\n        case "entregado":\n            return "no"\n',
            self.FILA + '    if fila[2] == "cancelar":\n        abort(409)\n',
        ):
            with self.subTest(antes=antes):
                self.assertEqual(len(self.con_freno(antes)), 1)

    def test_el_metodo_del_modelo_solo_guarda_saltos_permitidos(self):
        modelo = CABECERA + '''SALTOS = {"pendiente": ["listo", "cancelado"], "listo": ["entregado"], "entregado": [], "cancelado": []}


class Pedido:
    def cambiar_estado(self, nuevo):
        if nuevo in SALTOS[self.estado]:
            self.estado = nuevo


@app.route("/pedidos/<int:pid>/estado", methods=["POST"])
def cambiar_estado(pid):
    nuevo = request.form["estado"]
    pedido = Pedido.query.get_or_404(pid)
    pedido.cambiar_estado(nuevo)
    db.session.commit()
    return "ok"
'''
        self.assertEqual([x for x in self.con(modelo) if "sin mirar el que ya tiene" in x], [])
        # Mirar solo si cambia, o si el que llega está en la lista, no es mirar desde qué estado se salta.
        for condicion in ("nuevo != self.estado", "nuevo in SALTOS"):
            c = modelo.replace("nuevo in SALTOS[self.estado]", condicion)
            with self.subTest(condicion=condicion):
                self.assertEqual(len([x for x in self.con(c) if "sin mirar el que ya tiene" in x]), 1)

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

    def con_ayudante(self, funcion, antes):
        return self.con_freno_en(self.ESTADOS.replace('@app.route("/pedidos', funcion + '@app.route("/pedidos'), antes)

    def con_freno_en(self, c, antes):
        c = c.replace('    db.execute("UPDATE pedidos SET estado', antes + '    db.execute("UPDATE pedidos SET estado')
        return [x for x in self.con(c) if "sin mirar el que ya tiene" in x]

    def test_ayudante_que_recibe_el_estado_actual_y_lanza(self):
        llamada = self.FILA + '    validar_cambio(fila["estado"], nuevo)\n'
        for cuerpo in ('    if actual in ("entregado", "cancelado"):\n        raise ValueError("cerrado")\n',
                       '    if nuevo not in TRANSICIONES.get(actual, []):\n        raise ValueError("salto")\n'):
            with self.subTest(cuerpo=cuerpo):
                self.assertEqual(self.con_ayudante("def validar_cambio(actual, nuevo):\n" + cuerpo + "\n\n", llamada), [])
        # sin rechazar nada, o sin recibir el estado actual, sigue sin mirarse
        avisa = 'def validar_cambio(actual, nuevo):\n    if actual == "entregado":\n        print("ya entregado")\n\n\n'
        self.assertEqual(len(self.con_ayudante(avisa, llamada)), 1)
        solo_llega = 'def validar_cambio(nuevo):\n    if nuevo not in ESTADOS:\n        raise ValueError("no")\n\n\n'
        self.assertEqual(len(self.con_ayudante(solo_llega, '    validar_cambio(nuevo)\n')), 1)

    def test_la_fila_buscada_con_un_id_del_formulario_no_es_lo_que_llega(self):
        ayuda = 'def obtener_pedido(pid):\n    return db.execute("SELECT * FROM pedidos WHERE id = ?", (pid,)).fetchone()\n\n\n'
        c = self.ESTADOS.replace("/pedidos/<int:pid>/estado", "/pedidos/estado").replace(
            "def cambiar_estado(pid):\n", 'def cambiar_estado():\n    pid = request.form["id"]\n').replace('@app.route("/pedidos', ayuda + '@app.route("/pedidos')
        freno = '    fila = obtener_pedido(pid)\n    if fila["estado"] in ("entregado", "cancelado"):\n        abort(409)\n'
        self.assertEqual(self.con_freno_en(c, freno), [])
        self.assertEqual(len(self.con_freno_en(c, '    fila = obtener_pedido(pid)\n    if not fila:\n        abort(404)\n')), 1)
        falso = '    actual = request.form.get("estado")\n    if actual == "cancelado":\n        abort(409)\n'
        self.assertEqual(len(self.con_freno_en(c, falso)), 1, "lo que escribe el cliente no es el estado que ya tiene")

    def test_el_estado_de_la_fila_buscada_leido_sin_guardarla_antes(self):
        ayuda = 'def obtener_pedido(pid):\n    return db.execute("SELECT * FROM pedidos WHERE id = ?", (pid,)).fetchone()\n\n\n'
        c = self.ESTADOS.replace("/pedidos/<int:pid>/estado", "/pedidos/estado").replace(
            "def cambiar_estado(pid):\n", 'def cambiar_estado():\n    pid = request.form["id"]\n').replace('@app.route("/pedidos', ayuda + '@app.route("/pedidos')
        for lee in ('obtener_pedido(pid)["estado"]', 'db.execute("SELECT estado FROM pedidos WHERE id = ?", (pid,)).fetchone()["estado"]',
                    'db.session.get(Pedido, pid).estado', 'Pedido.query.get_or_404(pid).estado'):
            with self.subTest(lee=lee):
                self.assertEqual(self.con_freno_en(c, f'    if {lee} == "entregado":\n        abort(409)\n'), [])
                self.assertEqual(self.con_freno_en(c, f'    actual = {lee}\n    if actual == "entregado":\n        abort(409)\n'), [])
                # leerlo sin rechazar, o mirar solo si cambia, no frena
                self.assertEqual(len(self.con_freno_en(c, f'    actual = {lee}\n    print(actual)\n')), 1)
                self.assertEqual(len(self.con_freno_en(c, f'    if nuevo == {lee}:\n        return "igual"\n')), 1)

    def test_la_fila_del_orm_sigue_siendo_la_de_la_base_al_escribirle_el_estado(self):
        c = CABECERA + '''ESTADOS = ["pendiente", "listo", "entregado", "cancelado"]
SALTOS = {"pendiente": ["listo", "cancelado"], "listo": ["entregado"], "entregado": [], "cancelado": []}

@app.route("/api/pedidos/estado", methods=["POST"])
def cambiar_estado():
    datos = request.get_json()
    nuevo = datos["estado"]
    if nuevo not in ESTADOS:
        abort(400)
    pedido = db.session.get(Pedido, datos["id"])
    if nuevo not in SALTOS[pedido.estado]:
        abort(409)
    pedido.estado = nuevo
    db.session.commit()
    return "ok"
'''
        self.assertEqual([x for x in self.con(c) if "sin mirar el que ya tiene" in x], [])
        sin = c.replace("    if nuevo not in SALTOS[pedido.estado]:\n        abort(409)\n", "")
        self.assertEqual(len([x for x in self.con(sin) if "sin mirar el que ya tiene" in x]), 1)
        # la venta que se registra mirando el estado recién guardado se sigue viendo, se haya leído antes o no
        venta = c.replace("    db.session.commit()\n", '    if pedido.estado == "entregado":\n        db.session.add(Venta(total=pedido.total))\n    db.session.commit()\n')
        for antes in ('    anterior = pedido.estado\n', ""):
            cambiado = venta.replace("    if nuevo not in SALTOS[pedido.estado]:\n        abort(409)\n", antes)
            with self.subTest(antes=antes):
                self.assertEqual(len([x for x in self.con(cambiado) if "pone al pedido el estado" in x]), 1)

    def test_mirar_solo_si_cambia_no_frena(self):
        for antes in (self.FILA + '    if nuevo == fila["estado"]:\n        return "igual"\n',
                      self.FILA + '    actual = fila["estado"]\n    if nuevo == actual:\n        return "igual"\n'):
            with self.subTest(antes=antes):
                self.assertEqual(len(self.con_freno(antes)), 1)
        envuelto = self.ESTADOS.replace('    db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (nuevo, pid))\n',
                                        self.FILA + '    if nuevo != fila["estado"]:\n        db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (nuevo, pid))\n')
        self.assertEqual(len([x for x in self.con(envuelto) if "sin mirar el que ya tiene" in x]), 1)
        for antes in (self.FILA + '    if fila["estado"] != "pendiente":\n        abort(409)\n',
                      self.FILA + '    if fila["estado"] == "entregado" or nuevo == fila["estado"]:\n        abort(409)\n'):
            with self.subTest(antes=antes):
                self.assertEqual(self.con_freno(antes), [])

    def test_mirar_el_estado_de_otra_cosa_no_frena(self):
        usuario = ('def usuario_actual():\n    u = db.execute("SELECT * FROM usuarios WHERE id = ?", (session["uid"],)).fetchone()\n'
                   '    if u["estado"] != "activo":\n        abort(403)\n    return u\n\n\n')
        rol = ('def requiere_rol(rol):\n    def deco(f):\n        def w(*a, **k):\n            u = actual()\n            if u["estado"] != "activo":\n                abort(403)\n'
               '            return f(*a, **k)\n        return w\n    return deco\n\n\n')
        filtro = 'def por_estado(filas, estado):\n    return [f for f in filas if f["estado"] == estado]\n\n\n'
        self.assertEqual(len(self.con_ayudante(usuario, '    usuario_actual()\n')), 1)
        self.assertEqual(len(self.con_ayudante(filtro, '    por_estado(db.execute("SELECT * FROM pedidos").fetchall(), "listo")\n')), 1)
        c = self.ESTADOS.replace('@app.route("/pedidos', rol + '@app.route("/pedidos').replace("def cambiar_estado(pid):", '@requiere_rol("admin")\ndef cambiar_estado(pid):')
        self.assertEqual(len([x for x in self.con(c) if "sin mirar el que ya tiene" in x]), 1)
        # la que lee el pedido por su cuenta sí cuenta, aunque no reciba nada
        propio = ('def exigir_abierto():\n    p = db.execute("SELECT estado FROM pedidos WHERE id = ?", (request.view_args["pid"],)).fetchone()\n'
                  '    if p["estado"] in ("entregado", "cancelado"):\n        abort(409)\n\n\n')
        self.assertEqual(self.con_ayudante(propio, '    exigir_abierto()\n'), [])

    def test_el_modelo_contesta_si_esta_cerrado(self):
        modelo = ('class Pedido:\n    def esta_cerrado(self):\n        return self.estado in ("entregado", "cancelado")\n\n'
                  '    @property\n    def cerrado(self):\n        return self.estado in ("entregado", "cancelado")\n\n'
                  '    def tiene_nota(self):\n        return self.nota != ""\n')
        c = CABECERA + '''from models import Pedido
ESTADOS = ["pendiente", "listo", "entregado", "cancelado"]

@app.route("/pedidos/<int:pid>/estado", methods=["POST"])
def cambiar_estado(pid):
    pedido = Pedido.query.get_or_404(pid)
    nuevo = request.form["estado"]
    if nuevo not in ESTADOS:
        abort(400)
    if pedido.esta_cerrado():
        abort(409)
    pedido.estado = nuevo
    return "ok"
'''
        def con(codigo):
            return [x for x in mira(pedidos_mal, codigo, "rs", sql=self.TABLAS, extra={"models.py": modelo}) if "sin mirar el que ya tiene" in x]
        for freno in ("pedido.esta_cerrado()", "pedido.cerrado"):
            with self.subTest(freno=freno):
                self.assertEqual(con(c.replace("pedido.esta_cerrado()", freno)), [])
        self.assertEqual(len(con(c.replace("pedido.esta_cerrado()", "pedido.tiene_nota()"))), 1)
        self.assertEqual(len(con(c.replace("        abort(409)\n", '        print("cerrado")\n'))), 1)


class PedidosEstadosSinFalsaAlarma(unittest.TestCase):
    """Frenos corrientes que no se reconocían, cada uno con el parecido que sí deja el estado abierto."""
    ESTADOS, TABLAS, FILA = PedidosEstados.ESTADOS, PedidosEstados.TABLAS, PedidosEstados.FILA
    con, con_freno = PedidosEstados.con, PedidosEstados.con_freno
    con_ayudante, con_freno_en = PedidosEstados.con_ayudante, PedidosEstados.con_freno_en
    CERRADO = '    if fila["estado"] in ("entregado", "cancelado"):\n'
    GUARDA = '    db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (nuevo, pid))\n'
    OBTENER = ('def obtener_estado(pid):\n    fila = db.execute("SELECT estado FROM pedidos WHERE id = ?", (pid,)).fetchone()\n'
               '    return fila["estado"] if fila else None\n\n\n')

    def test_freno_con_aviso_lista_de_errores_o_bandera(self):
        for antes in (
            '    error = None\n' + self.CERRADO + '        error = "cerrado"\n    if error:\n        abort(409)\n',
            '    error = None\n' + self.CERRADO + '        error = "cerrado"\n    if error is not None:\n        return error\n',
            '    errores = []\n' + self.CERRADO + '        errores.append("cerrado")\n    if len(errores) > 0:\n        return "no"\n',
            '    puede = True\n' + self.CERRADO + '        puede = False\n    if not puede:\n        abort(409)\n',
        ):
            with self.subTest(antes=antes):
                self.assertEqual(self.con_freno(self.FILA + antes), [])
                # el aviso no sale del estado que ya tiene
                otro = antes.replace('fila["estado"] in ("entregado", "cancelado")', "nuevo not in ESTADOS")
                self.assertEqual(len(self.con_freno(self.FILA + otro)), 1)

    def test_guarda_en_el_else_del_aviso(self):
        aviso = self.FILA + '    error = None\n' + self.CERRADO + '        error = "cerrado"\n    if error:\n        flash(error)\n'
        venta = '    if nuevo == "entregado":\n        db.execute("UPDATE productos SET stock = stock - 1 WHERE id = ?", (pid,))\n'
        for resto in (self.GUARDA, self.GUARDA + venta):
            en_else = "    else:\n" + "".join("    " + x for x in resto.splitlines(True))
            with self.subTest(resto=resto):
                self.assertEqual([x for x in self.con(self.ESTADOS.replace(self.GUARDA, aviso + en_else)) if "cambiar_estado()" in x], [])
                # avisa y guarda igual
                self.assertEqual(len([x for x in self.con(self.ESTADOS.replace(self.GUARDA, aviso + resto)) if "cambiar_estado()" in x]), 1)

    def test_funcion_de_la_casa_que_contesta_segun_el_estado(self):
        for funcion, antes in (
            ('def esta_cerrado(p):\n    return p["estado"] in ("entregado", "cancelado")\n\n\n', self.FILA + '    if esta_cerrado(fila):\n        abort(409)\n'),
            (self.OBTENER + 'def pedido_cerrado(pid):\n    return obtener_estado(pid) in ("entregado", "cancelado")\n\n\n', '    if pedido_cerrado(pid):\n        abort(409)\n'),
            ('def estados_permitidos(p):\n    return SALTOS.get(p["estado"], [])\n\n\n', self.FILA + '    if nuevo not in estados_permitidos(fila):\n        abort(409)\n'),
            (self.OBTENER, '    actual = obtener_estado(pid)\n    if actual in ("entregado", "cancelado"):\n        abort(409)\n'),
            (self.OBTENER, '    if nuevo not in SALTOS.get(obtener_estado(pid), []):\n        abort(409)\n'),
        ):
            with self.subTest(antes=antes):
                self.assertEqual(self.con_ayudante(funcion, antes), [])

    def test_funcion_de_la_casa_que_no_frena(self):
        ficha = ('def ficha(pid):\n    fila = db.execute("SELECT * FROM pedidos WHERE id = ?", (pid,)).fetchone()\n'
                 '    return {"estado": fila["estado"]}\n\n\n')
        valida = 'def validar(datos):\n    return datos.get("estado") in ESTADOS\n\n\n'
        existe = self.OBTENER + 'def existe(pid):\n    return obtener_estado(pid) is not None\n\n\n'
        for funcion, antes in (
            (self.OBTENER, '    if not obtener_estado(pid):\n        abort(404)\n'),
            (self.OBTENER, '    if obtener_estado(pid) is None:\n        abort(404)\n'),
            (self.OBTENER, '    actual = obtener_estado(pid)\n    if nuevo == actual:\n        return "igual"\n'),
            (existe, '    if not existe(pid):\n        abort(404)\n'),
            (ficha, '    if not ficha(pid):\n        abort(404)\n'),
            (valida, '    if not validar(request.form):\n        abort(400)\n'),
        ):
            with self.subTest(antes=antes):
                self.assertEqual(len(self.con_ayudante(funcion, antes)), 1)

    def test_el_modelo_dice_los_saltos_permitidos(self):
        modelo = ('class Pedido:\n    def estados_permitidos(self):\n        return SALTOS.get(self.estado, [])\n\n'
                  '    def resumen(self):\n        return f"{self.id}: {self.estado}"\n')
        c = CABECERA + '''from models import Pedido
ESTADOS = ["pendiente", "listo", "entregado", "cancelado"]

@app.route("/pedidos/<int:pid>/estado", methods=["POST"])
def cambiar_estado(pid):
    pedido = Pedido.query.get_or_404(pid)
    nuevo = request.form["estado"]
    if nuevo not in pedido.estados_permitidos():
        abort(409)
    pedido.estado = nuevo
    return "ok"
'''
        def con(codigo):
            return [x for x in mira(pedidos_mal, codigo, "rs", sql=self.TABLAS, extra={"models.py": modelo}) if "sin mirar el que ya tiene" in x]
        self.assertEqual(con(c), [])
        self.assertEqual(len(con(c.replace("pedido.estados_permitidos()", "pedido.resumen()"))), 1)

    def test_columna_del_estado_pasada_a_una_variable(self):
        dos = '    fila = db.execute("SELECT estado, total FROM pedidos WHERE id = ?", (pid,)).fetchone()\n    actual, total = fila\n'
        for antes in (
            self.FILA + '    actual = fila[1]\n    if actual in ("entregado", "cancelado"):\n        abort(409)\n',
            self.FILA + '    actual = fila[1]\n    if nuevo not in SALTOS[actual]:\n        abort(409)\n',
            dos + '    if actual == "cancelado":\n        abort(409)\n',
        ):
            with self.subTest(antes=antes):
                self.assertEqual(self.con_freno(antes), [])
        for antes in (
            self.FILA + '    total = fila[2]\n    if total > 100:\n        abort(409)\n',
            self.FILA + '    actual = fila[1]\n    print(actual)\n',
            dos + '    if total > 0:\n        abort(409)\n',
        ):
            with self.subTest(antes=antes):
                self.assertEqual(len(self.con_freno(antes)), 1)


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

    def test_telefono_dentro_de_una_ayudante(self):
        ayudante = 'def fono(v):\n    if v and len(re.sub(r"\\D", "", v)) < 7:\n        raise ValueError("telefono")\n    return v\n\n\n'
        c = self.PEDIDO.replace('telefono = request.form["cliente_telefono"]', 'datos = {"telefono": fono(request.form.get("cliente_telefono"))}')
        c = c.replace("(telefono, cantidad))", '(datos["telefono"], cantidad))').replace('@app.route("/pedidos"', ayudante + '@app.route("/pedidos"')
        self.assertEqual([x for x in self.con(c) if "teléfono del pedido" in x], [])
        sin = c.replace('    if v and len(re.sub(r"\\D", "", v)) < 7:\n        raise ValueError("telefono")\n', "")
        self.assertEqual(len([x for x in self.con(sin) if "teléfono del pedido" in x]), 1)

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
