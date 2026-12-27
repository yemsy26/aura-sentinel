"""m4332: «Cancelar» (jefe) anulaba la cuenta y la devolvía; el desplegable de estados escribía «cancelado» solo en la
columna, y lo cancelado seguía cobrado."""
import ast
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.pedidos_mal import pedidos_mal


def mira(codigo: str, sql: list[str] | None = None, donde: str = "errores", busca: str = "cambiando solo la columna") -> list[str]:
    with tempfile.TemporaryDirectory() as d:
        raiz = Path(d).resolve()
        p = raiz / "app.py"
        p.write_text(codigo, encoding="utf-8")
        inf = SimpleNamespace(errores=[], avisos=[])
        inf.aviso_arriba = inf.avisos.append
        pedidos_mal(raiz, {p: ast.parse(codigo)}, sql or [], inf)
        return [e for e in getattr(inf, donde) if busca in e]


CABECERA = '''from functools import wraps
from flask import Flask, request, session, abort, redirect
app = Flask(__name__)
ESTADOS = ("pendiente", "listo", "cancelado")


def exige(*roles):
    def decorador(f):
        @wraps(f)
        def dentro(*a, **k):
            if session["rol"] not in roles:
                abort(403)
            return f(*a, **k)
        return dentro
    return decorador


def opcion(valor, campo, opciones):
    if valor not in opciones:
        raise ValueError(campo)
    return valor
'''

CAMBIA = '''

@app.route("/p/<int:i>/estado", methods=["POST"])
@exige("gerente", "operario")
def cambiar_estado(i):
    nuevo = opcion(request.form.get("estado"), "Estado", ESTADOS)
    db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (nuevo, i))
    return "ok"
'''

CANCELA = '''

@app.route("/p/<int:i>/cancelar", methods=["POST"])
@exige("gerente")
def cancelar_pedido(i):
    p = db.execute("SELECT * FROM pedidos WHERE id = ?", (i,)).fetchone()
    if p["cuenta_id"]:
        cuentas.anular(p["cuenta_id"])
    db.execute("UPDATE pedidos SET estado = 'cancelado' WHERE id = ?", (i,))
    return "ok"
'''

NUEVO = '''

@app.route("/p", methods=["POST"])
def nuevo_pedido():
    c = cuentas.abrir()
    db.execute("UPDATE pedidos SET cuenta_id = ? WHERE id = 1", (c,))
    return "ok"
'''


def con(cambia: str = CAMBIA, cancela: str = CANCELA, nuevo: str = NUEVO) -> str:
    return CABECERA + cambia + cancela + nuevo


SIN_OPCION = 'nuevo = opcion(request.form.get("estado"), "Estado", ESTADOS)\n'


class CancelarPorElEstado(unittest.TestCase):
    def test_el_desplegable_cancela_sin_anular(self):
        e = mira(con())
        self.assertEqual(len(e), 1, e)
        self.assertIn("cambiar_estado() deja poner «cancelado»", e[0])
        self.assertIn("cancelar_pedido()", e[0])
        self.assertIn("«operario», que no puede entrar en cancelar_pedido()", e[0])

    def test_la_anulacion_vive_en_una_funcion_de_casa(self):
        cancela = '''

def cancelar(i):
    caja_anotar(1, "devolucion", -10)
    db.execute("UPDATE pedidos SET estado = 'cancelado' WHERE id = ?", (i,))


@app.route("/p/<int:i>/cancelar", methods=["POST"])
def anular_pedido(i):
    cancelar(i)
    return "ok"
'''
        e = mira(con(cancela=cancela))
        self.assertEqual(len(e), 1, e)
        self.assertIn("pero cancelar()", e[0])

    def test_quien_cancela_devuelve_existencias_con_sql(self):
        cancela = CANCELA.replace("cuentas.anular(p[\"cuenta_id\"])", 'db.execute("UPDATE productos SET stock = stock + ? WHERE id = ?", (1, 2))')
        self.assertEqual(len(mira(con(cancela=cancela))), 1)

    def test_el_mismo_camino_deshace(self):
        cambia = CAMBIA.replace('    return "ok"', '    if nuevo == "cancelado":\n        cuentas.anular(1)\n    return "ok"')
        self.assertEqual(mira(con(cambia=cambia)), [])

    def test_los_dos_llaman_a_la_misma_funcion(self):
        cambia = CAMBIA.replace('    db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (nuevo, i))', "    poner(i, nuevo)")
        cambia = '''

def poner(i, estado):
    if estado == "cancelado":
        cuentas.anular(1)
    db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (estado, i))
''' + cambia
        self.assertEqual(mira(con(cambia=cambia)), [])

    def test_la_lista_no_deja_cancelar(self):
        for lista in ('("pendiente", "listo")', '[e for e in ("pendiente", "listo")]'):
            cambia = CAMBIA.replace('"Estado", ESTADOS', f'"Estado", {lista}')
            self.assertEqual(mira(con(cambia=cambia)), [], lista)

    def test_la_ruta_aparta_cancelado(self):
        for guarda in ('if nuevo == "cancelado":\n        return redirect("/p")',
                       'if nuevo not in ("pendiente", "listo"):\n        abort(400)',
                       'if nuevo in ("cancelado",):\n        return "usa el botón", 400'):
            cambia = CAMBIA.replace('    db.execute(', f"    {guarda}\n    db.execute(")
            self.assertEqual(mira(con(cambia=cambia)), [], guarda)

    def test_los_saltos_no_llevan_a_cancelado(self):
        cambia = CAMBIA.replace('    db.execute(', '    if nuevo not in SALTOS.get(actual(i), ()):\n        return "no", 400\n    db.execute(')
        self.assertEqual(mira(con(cambia='\nSALTOS = {"pendiente": ("listo",), "listo": ()}\n' + cambia)), [])
        self.assertEqual(len(mira(con(cambia='\nSALTOS = {"pendiente": ("listo", "cancelado"), "listo": ()}\n' + cambia))), 1)

    def test_un_validador_de_casa_que_lo_rechaza(self):
        cambia = '''

def validar(v):
    if v == "cancelado":
        raise ValueError("usa Cancelar")
    return v
''' + CAMBIA.replace(SIN_OPCION, 'nuevo = validar(request.form.get("estado"))\n')
        self.assertEqual(mira(con(cambia=cambia)), [])
        self.assertEqual(len(mira(con(cambia=cambia.replace('raise ValueError("usa Cancelar")', "avisar(v)")
                                      .replace('v == "cancelado"', "not v")))), 1)

    def test_nadie_deshace_nada(self):
        cancela = CANCELA.replace("cuentas.anular(p[\"cuenta_id\"])", "avisar(p)")
        self.assertEqual(mira(con(cancela=cancela)), [])

    def test_la_anulacion_cuelga_de_una_columna_que_nadie_escribe(self):
        self.assertEqual(mira(con(nuevo="")), [])

    def test_borrar_los_cargos_tambien_es_deshacer(self):
        cambia = CAMBIA.replace('    return "ok"', '    if CIERRAN.get(nuevo):\n        quitar_cargos(i)\n    return "ok"') + '''

def quitar_cargos(i):
    db.execute("DELETE FROM cargos WHERE orden_id = ?", (i,))
    db.execute("DELETE FROM cuentas WHERE origen_id = ?", (i,))
'''
        self.assertEqual(mira(con(cambia=cambia)), [])
        self.assertEqual(mira(con(cambia=cambia), donde="avisos"), [])

    def test_la_ruta_no_cambia_el_estado_si_ya_hay_cuenta(self):
        cambia = CAMBIA.replace('    db.execute("UPDATE', '    if actual(i)["cuenta_id"]:\n        abort(400)\n    db.execute("UPDATE')
        self.assertEqual(mira(con(cambia=cambia)), [])
        sin_cuenta = cambia.replace('if actual(i)["cuenta_id"]:', 'if actual(i)["cuenta_id"] is None:')
        self.assertEqual(len(mira(con(cambia=sin_cuenta))), 1)

    def test_cuenta_que_se_abre_al_terminar_solo_avisa(self):
        nuevo = NUEVO.replace("SET cuenta_id = ?", "SET estado = 'listo', cuenta_id = ?")
        self.assertEqual(mira(con(nuevo=nuevo)), [])
        self.assertEqual(len(mira(con(nuevo=nuevo), donde="avisos")), 1)
        alta = nuevo.replace("c = cuentas.abrir()", 'c = cuentas.abrir()\n    db.execute("INSERT INTO pedidos (cuenta_id) VALUES (?)", (c,))')
        self.assertEqual(len(mira(con(nuevo=alta))), 1)

    def test_hay_un_disparador(self):
        sql = ["CREATE TRIGGER devuelve AFTER UPDATE OF estado ON pedidos BEGIN SELECT 1; END"]
        self.assertEqual(mira(con(), sql), [])


class SoloElSaltoPermitido(unittest.TestCase):
    """m4333: comparar con `!=` contra el siguiente de la tabla y cortar no deja poner «cancelado»."""

    def test_no_dice_nada(self):
        siguiente = 'SIGUIENTE = {"recibido": "en proceso", "en proceso": "listo", "listo": "entregado"}\n'
        for filtro in ('    if SIGUIENTE.get(estado_de(i)) != nuevo:\n        abort(400)\n',
                       '    if nuevo != SIGUIENTE[estado_de(i)]:\n        abort(400)\n',
                       '    permitido = SIGUIENTE.get(estado_de(i))\n    if nuevo != permitido:\n        flash("No")\n        return redirect("/")\n'):
            with self.subTest(filtro):
                ruta = CAMBIA.replace('    nuevo = opcion(request.form.get("estado"), "Estado", ESTADOS)\n',
                                      '    nuevo = request.form["estado"]\n' + filtro)
                self.assertNotEqual(ruta, CAMBIA)
                self.assertEqual(mira(siguiente + con(cambia=ruta)), [])
                sin_cortar = ruta.replace("abort(400)", "avisar()").replace('        return redirect("/")\n', "")
                self.assertEqual(len(mira(siguiente + con(cambia=sin_cortar))), 1)


class TransicionesLeidasPorPosicion(unittest.TestCase):
    """m4333: `TRANS.get(p[1])` tras un SELECT * mira el estado del pedido: las claves de TRANS son estados."""

    TRANS = 'TRANS = {"pendiente": ["listo", "cancelado"], "listo": ["entregado"], "entregado": []}\n'
    RUTA = '''
@app.route("/p/<int:i>/estado", methods=["POST"])
def cambiar_estado(i):
    nuevo = request.form["estado"]
    if nuevo not in ESTADOS:
        abort(400)
    p = db.execute("SELECT * FROM pedidos WHERE id = ?", (i,)).fetchone()
    if nuevo not in TRANS.get(p[1], []):
        abort(400)
    db.execute("UPDATE pedidos SET estado = ? WHERE id = ?", (nuevo, i))
    if nuevo == "entregado":
        db.execute("INSERT INTO ventas (pedido_id) VALUES (?)", (i,))
    return "ok"
'''
    SQL = ["CREATE TABLE pedidos (id INTEGER PRIMARY KEY, estado TEXT)", "CREATE TABLE ventas (id INTEGER PRIMARY KEY, pedido_id INTEGER)"]

    def test_la_tabla_de_saltos_mira_el_estado(self):
        cabecera = CABECERA.replace('"listo", "cancelado")', '"listo", "entregado", "cancelado")')
        for busca in ("sin mirar el que ya tiene", "pone al pedido el estado"):
            self.assertEqual(mira(cabecera + self.TRANS + self.RUTA, self.SQL, busca=busca), [], busca)
        por_rol = 'TRANS = {"cliente": ["listo"], "gerente": ["listo", "cancelado"]}\n'
        errores = mira(cabecera + por_rol + self.RUTA, self.SQL, busca="estado que lleg")
        self.assertEqual(len(errores), 1, errores)


if __name__ == "__main__":
    unittest.main()
