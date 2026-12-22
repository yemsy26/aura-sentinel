"""El cierre de caja que acepta dinero contado en negativo (m4315)."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from agente.cierre_negativo import cierre_negativo

RAIZ = Path("/p")
FORMULARIO = '''
@app.route("/cierre", methods=["GET", "POST"])
def cierre_caja():
    total_ventas = db.execute("SELECT SUM(total) FROM ventas").fetchone()[0]
    try:
        efectivo_contado = float(request.form.get("efectivo_contado", 0))
        tarjeta = float(request.form.get("tarjeta_confirmada", 0))
    except (ValueError, TypeError):
        flash("Pon números")
        return redirect("/cierre")
    {guarda}
    diferencia = (efectivo_contado + tarjeta) - total_ventas
    estado = "cerrado" if abs(diferencia) < 0.01 else "con_diferencia"
    db.execute("INSERT INTO cierres (efectivo, tarjeta, diferencia, estado) VALUES (?, ?, ?, ?)", (efectivo_contado, tarjeta, diferencia, estado))
'''
JSON = '''
@bp.route("/api/cierre-caja", methods=["POST"])
def api_cierre():
    data = request.get_json()
    total_efectivo = data.get("total_efectivo", 0)
    total_tarjeta = data.get("total_tarjeta", 0)
    return jsonify(cerrar_caja(total_efectivo=total_efectivo, total_tarjeta=total_tarjeta, notas=data.get("notas")))


def cerrar_caja(total_efectivo, total_tarjeta, notas):
    {guarda}
    diferencia = total_efectivo + total_tarjeta - esperado()
    db.execute("INSERT INTO cierres_caja (efectivo, tarjeta, diferencia) VALUES (?, ?, ?)", (total_efectivo, total_tarjeta, diferencia))
'''


def mirar(codigo: str, sql: str = "") -> list[str]:
    inf = SimpleNamespace(errores=[], avisos=[])
    cierre_negativo(RAIZ, {RAIZ / "app.py": ast.parse(codigo)}, [sql], inf)
    return inf.errores


class Cierre(unittest.TestCase):
    def test_el_formulario_que_no_mira_lo_contado(self):
        e = mirar(FORMULARIO.format(guarda="pass"))
        self.assertEqual(len(e), 1)
        self.assertIn("«efectivo_contado», «tarjeta_confirmada»", e[0])
        self.assertNotIn("error 500", e[0])  # ahí sí lo convierte

    def test_el_json_que_llega_tal_cual_a_la_funcion_que_guarda(self):
        e = mirar(JSON.format(guarda="pass"))
        self.assertEqual(len(e), 1)
        self.assertIn("api_cierre() no mira «total_efectivo», «total_tarjeta»", e[0])
        self.assertIn("error 500", e[0])

    def test_mirar_el_descuadre_no_es_mirar_lo_contado(self):
        self.assertEqual(len(mirar(FORMULARIO.format(guarda="if diferencia < 0: flash('falta')"))), 1)

    def test_si_lo_mira_no_dice_nada(self):
        self.assertEqual(mirar(FORMULARIO.format(guarda="if efectivo_contado < 0 or tarjeta < 0: return redirect('/cierre')")), [])
        self.assertEqual(mirar(FORMULARIO.format(guarda="if min(efectivo_contado, tarjeta) < 0: return redirect('/cierre')")), [])

    def test_si_lo_mira_la_funcion_que_guarda_tampoco(self):
        self.assertEqual(mirar(JSON.format(guarda="if total_efectivo < 0 or total_tarjeta < 0: raise ValueError('negativo')")), [])

    def test_si_falta_mirar_uno_solo_dice_ese(self):
        e = mirar(FORMULARIO.format(guarda="if efectivo_contado < 0: return redirect('/cierre')"))
        self.assertIn("no mira «tarjeta_confirmada»", e[0])

    def test_si_lo_mira_la_base_no_dice_nada(self):
        self.assertEqual(mirar(FORMULARIO.format(guarda="pass"), "CREATE TABLE cierres (id INTEGER, efectivo REAL CHECK (efectivo >= 0), tarjeta REAL)"), [])
        # el CHECK de otra tabla no protege la caja
        self.assertEqual(len(mirar(FORMULARIO.format(guarda="pass"), "CREATE TABLE productos (precio REAL CHECK (precio > 0))")), 1)

    def test_si_no_cierra_cuando_no_cuadra_el_negativo_no_pasa(self):
        self.assertEqual(mirar(FORMULARIO.format(guarda="pass").replace('    estado = "cerrado"', "    if abs(diferencia) > 0.01:\n        return redirect('/cierre')\n    estado = \"cerrado\"")), [])

    def test_si_lo_esperado_tambien_viene_del_pedido_si_pasa(self):
        e = mirar('''
@app.route("/cierre/nuevo", methods=["POST"])
def crear_cierre():
    ventas_efectivo = float(request.form.get("ventas_efectivo", 0))
    total_contado = float(request.form.get("total_contado", 0))
    diferencia = total_contado - ventas_efectivo
    if abs(diferencia) > 0.01:
        return redirect("/cierre")
    db.execute("INSERT INTO cierres (contado) VALUES (?)", (total_contado,))
''')
        self.assertEqual(len(e), 1)

    def test_un_validador_aparte_se_respeta(self):
        self.assertEqual(mirar(FORMULARIO.format(guarda="error = validar_cierre(request.form)")), [])

    def test_otras_rutas_no(self):
        self.assertEqual(mirar(FORMULARIO.format(guarda="pass").replace("/cierre", "/gastos").replace("cierre_caja", "gasto")), [])


if __name__ == "__main__":
    unittest.main()
