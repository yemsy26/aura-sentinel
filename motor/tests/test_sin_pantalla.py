"""Rutas que guardan o cambian algo y que ninguna pantalla usa (m4313): recetas, clientes y aprobar la caja sin botón."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.acabado import acabado
from agente.proyecto import Informe

APP = '''import secrets
from flask import Flask, request, jsonify, render_template, url_for, redirect
app = Flask(__name__)
app.secret_key = secrets.token_hex(32)
ESQUEMA = """
CREATE TABLE IF NOT EXISTS recetas (id INTEGER PRIMARY KEY, nombre TEXT);
CREATE TABLE IF NOT EXISTS ventas (id INTEGER PRIMARY KEY, total REAL);
CREATE TABLE IF NOT EXISTS cierres (id INTEGER PRIMARY KEY, estado TEXT DEFAULT 'pendiente');
"""

@app.route("/")
def inicio():
    db.execute("SELECT * FROM recetas"); db.execute("SELECT * FROM cierres"); db.execute("SELECT * FROM ventas")
    return render_template("p.html")

@app.route("/api/ventas", methods=["POST"])
def vender():
    db.execute("INSERT INTO ventas (total) VALUES (1)")
    return jsonify(ok=True)

@app.route("/api/cierres", methods=["POST"])
def cerrar():
    db.execute("INSERT INTO cierres (id) VALUES (NULL)")
    return jsonify(ok=True)
'''
RECETA = '''
@app.route("/api/recetas", methods=["POST"])
def crear_receta():
    db.execute("INSERT INTO recetas (nombre) VALUES (?)", (request.get_json()["nombre"],))
    return jsonify(ok=True)
'''
APROBAR = '''
@app.route("/api/cierres/<int:cid>/aprobar", methods=["POST"])
def aprobar(cid):
    db.execute("UPDATE cierres SET estado = 'aprobado' WHERE id = ?", (cid,))
    return jsonify(ok=True)
'''
BORRAR = '''
@app.route("/ventas/<int:vid>/borrar", methods=["POST"])
def borrar_venta(vid):
    db.execute("DELETE FROM ventas WHERE id = ?", (vid,))
    return redirect("/")
'''
PAGINA = "<script>fetch('/api/ventas', {method: 'POST'}); fetch('/api/cierres', {method: 'POST'});</script>"


class TestSinPantalla(unittest.TestCase):
    def mira(self, codigo: str, pagina: str = PAGINA, **mas) -> Informe:
        with tempfile.TemporaryDirectory() as t:
            raiz = Path(t)
            (raiz / "templates").mkdir()
            (raiz / "app.py").write_text(codigo, encoding="utf-8")
            if pagina:
                (raiz / "templates" / "p.html").write_text(pagina, encoding="utf-8")
            for nombre, texto in mas.items():
                (raiz / f"{nombre}.py").write_text(texto, encoding="utf-8")
            inf = Informe()
            acabado(raiz, raiz, inf)
            inf.errores = [e for e in inf.errores if "desde la pantalla" in e]
            inf.avisos = [a for a in inf.avisos if "desde la pantalla" in a]
            return inf

    def calla(self, codigo: str, pagina: str = PAGINA, **mas) -> None:
        inf = self.mira(codigo, pagina, **mas)
        self.assertEqual((inf.errores, inf.avisos), ([], []))

    def test_dar_de_alta_sin_boton(self):
        inf = self.mira(APP + RECETA, test_app='def test(c):\n    c.post("/api/recetas", json={"nombre": "x"})\n')
        self.assertEqual(len(inf.errores), 1)
        self.assertIn("(/api/recetas): nadie puede añadir nada a «recetas»", inf.errores[0])
        self.assertNotIn("/api/ventas", inf.errores[0])
        self.assertEqual(inf.avisos, [])

    def test_aprobar_sin_boton(self):
        """La pantalla llama a /api/cierres: no vale por /api/cierres/<id>/aprobar."""
        inf = self.mira(APP + APROBAR)
        self.assertEqual(len(inf.errores), 1)
        self.assertIn("«estado» de «cierres» se queda para siempre como nació", inf.errores[0])
        self.assertNotIn("(/api/cierres)", inf.errores[0])

    def test_la_de_aprobar_no_vale_por_la_de_crear(self):
        pagina = "<script>fetch('/api/ventas', {method: 'POST'}); fetch('/api/cierres/' + id + '/aprobar', {method: 'POST'});</script>"
        self.assertIn("(/api/cierres): nadie puede añadir nada a «cierres»", self.mira(APP + APROBAR, pagina).errores[0])

    def test_borrar_sin_boton_solo_avisa(self):
        inf = self.mira(APP + BORRAR)
        self.assertEqual(inf.errores, [])
        self.assertIn("(/ventas/<int:vid>/borrar)", inf.avisos[0])

    def test_hay_otra_manera_de_darlo_de_alta(self):
        otra = RECETA.replace("/api/recetas", "/recetas/nueva").replace("crear_receta", "nueva_receta")
        inf = self.mira(APP + RECETA + otra, PAGINA + '<form method="post" action="/recetas/nueva"></form>')
        self.assertEqual(inf.errores, [])
        self.assertIn("(/api/recetas)", inf.avisos[0])

    def test_guarda_una_funcion_aparte(self):
        codigo = APP + '''
def guardar_receta(nombre):
    db.execute("INSERT INTO recetas (nombre) VALUES (?)", (nombre,))

@app.route("/api/recetas", methods=["POST"])
def crear_receta():
    guardar_receta(request.get_json()["nombre"])
    return jsonify(ok=True)
'''
        self.assertIn("/api/recetas", "".join(self.mira(codigo).errores + self.mira(codigo).avisos))

    def test_blueprint_con_prefijo(self):
        codigo = '''from flask import Blueprint
bp = Blueprint("recetas", __name__, url_prefix="/recetas")

@bp.route("/nueva", methods=["POST"])
def nueva():
    db.execute("INSERT INTO recetas (nombre) VALUES (1)")
    return "ok"
'''
        self.assertIn("(/recetas/nueva)", self.mira(APP, recetas=codigo).errores[0])
        for boton in ("""<form action="{{ url_for('recetas.nueva') }}" method="post"></form>""", '<form action="/recetas/nueva" method="post"></form>'):
            self.calla(APP, PAGINA + boton, recetas=codigo)

    def test_la_pantalla_la_usa(self):
        for boton in ('<form method="post" action="/api/recetas"></form>', "<script>fetch(`/api/recetas`)</script>",
                      "<script>const API = '/api/recetas'; fetch(API, {method: 'POST'})</script>",
                      "<script>const api = axios.create({baseURL: '/api'}); api.post('/recetas', d)</script>",
                      "<script>const BASE = '/api'; fetch(BASE + '/recetas')</script>", "<script>const A = '/api'; fetch(`${A}/recetas`)</script>",
                      "<script>fetch('http://localhost:5000/api/recetas')</script>", """<form action="{{ url_for('crear_receta') }}"></form>""",
                      "<script>for (const t of ['recetas']) fetch('/api/' + t)</script>", "<script>fetch(`/api/${tipo}`)</script>",
                      '<form method="post" action="{{ destino }}"></form>'):
            with self.subTest(boton):
                self.calla(APP + RECETA, PAGINA + boton)

    def test_con_un_dato_en_medio(self):
        for boton in ("fetch('/api/cierres/' + c.id + '/aprobar')", "fetch(`/api/cierres/${c.id}/aprobar`)",
                      "const C = '/api/cierres'; fetch(C + '/' + c.id + '/aprobar')", "const C = '/api/cierres'; fetch(`${C}/${c.id}/aprobar`)"):
            with self.subTest(boton):
                self.calla(APP + APROBAR, PAGINA + f"<script>{boton}</script>")
        self.calla(APP + APROBAR, PAGINA + '<form action="/api/cierres/{{ c.id }}/aprobar" method="post"></form>')

    def test_la_pagina_va_escrita_en_el_codigo(self):
        self.calla(APP + RECETA + '\nFORMULARIO = """<form method="post" action="/api/recetas"></form>"""\n')

    def test_no_son_para_la_pantalla(self):
        for nombre in ("/webhook/pago", "/login", "/api/sync", "/admin/seed", "/telemetria"):
            with self.subTest(nombre):
                self.calla(APP + RECETA.replace("/api/recetas", nombre))
        self.calla(APP + RECETA.replace("    db.execute", "    if request.headers.get('X-Api-Key') != CLAVE:\n        return '', 401\n    db.execute"))

    def test_una_api_para_otro_programa(self):
        codigo = APP.replace("/api/ventas", "/ventas").replace("/api/cierres", "/cierres")
        self.calla(codigo + RECETA, '<form action="/ventas"></form><form action="/cierres"></form>')

    def test_sin_pantallas(self):
        self.calla(APP + RECETA + APROBAR, "")

    def test_lo_que_no_guarda_nada(self):
        self.calla(APP + '\n@app.route("/api/calcular", methods=["POST"])\ndef calcular():\n    return jsonify(total=1)\n')


INFORMES = '''
@app.route("/api/reportes/rentabilidad")
def rentabilidad():
    filas = [dict(f) for f in db.execute("SELECT nombre, ingresos, costo FROM resumen")]
    for f in filas:
        f["margen"] = f["ingresos"] - f["costo"]
    return jsonify(filas)

@app.get("/api/reportes/sucursales")
def por_sucursal():
    return jsonify([dict(f) for f in db.execute("SELECT sucursal, total FROM resumen")])
'''


class TestInformesSinPantalla(unittest.TestCase):
    def mira(self, pagina: str, codigo: str = APP + INFORMES):
        with tempfile.TemporaryDirectory() as t:
            raiz = Path(t)
            (raiz / "templates").mkdir()
            (raiz / "app.py").write_text(codigo, encoding="utf-8")
            (raiz / "templates" / "p.html").write_text(pagina, encoding="utf-8")
            inf = Informe()
            acabado(raiz, raiz, inf)
            return [e for e in inf.errores if "nadie puede verla" in e], [a for a in inf.avisos if a.startswith("Informes que")]

    def test_la_ganancia_se_calcula_y_nadie_la_pide(self):
        """Panadería m4316: «Reportes de rentabilidad» en el menú, y en la página solo las ventas y los costes."""
        errores, avisos = self.mira(PAGINA + "<h1>Reportes de rentabilidad</h1><td>{{ ventas_hoy }}</td>")
        self.assertEqual(1, len(errores))
        self.assertIn("rentabilidad() (/api/reportes/rentabilidad)", errores[0])
        self.assertEqual(1, len(avisos))
        self.assertIn("/api/reportes/sucursales", avisos[0])
        self.assertNotIn("rentabilidad", avisos[0])

    def test_si_una_pantalla_los_pide_vale(self):
        self.assertEqual(([], []), self.mira(PAGINA + "<script>fetch('/api/reportes/rentabilidad'); fetch('/api/reportes/sucursales')</script>"))
        self.assertEqual(([], []), self.mira(PAGINA + "<script>fetch('/api/reportes/' + tipo)</script>"))
        self.assertEqual(([], []), self.mira(PAGINA + "<script>fetch(`/api/reportes/${tipo}`)</script>"))

    def test_la_ganancia_ya_sale_por_otro_lado(self):
        errores, avisos = self.mira(PAGINA + "<td>Ganancia: {{ g }}</td>")
        self.assertEqual([], errores)
        self.assertEqual(1, len(avisos))  # la ruta sobra, pero el dueño ve la cifra

    def test_una_api_para_otro_programa_no(self):
        self.assertEqual(([], []), self.mira("<form method='post' action='/ventas'></form>"))


if __name__ == "__main__":
    unittest.main()
