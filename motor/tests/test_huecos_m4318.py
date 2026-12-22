"""Lo que la panadería de la m4318 entregó mal y el motor no vio: cuentas inventadas, encargos mal guardados, páginas que faltan y letra invisible."""
import ast
import tempfile
import time
import unittest
from http.cookiejar import CookieJar
from pathlib import Path
from types import SimpleNamespace

from agente import mal_pintado
from agente.acabado import acabado
from agente.cuentas_inventadas import cuentas_inventadas
from agente.mal_pintado import contar, importe_sin_redondear
from agente.pedidos_mal import pedidos_mal
from agente.plantilla_y_receta import plantilla_y_receta

APP = '''
import json, sqlite3
from datetime import date
from flask import Flask, flash, redirect, render_template, request, session
app = Flask(__name__)
@app.route("/caja/cerrar", methods=["POST"])
def cerrar_caja():
    conn = get_conn()
    caja = conn.execute("SELECT * FROM cierres_caja WHERE estado = 'abierta'").fetchone()
    ventas = conn.execute("SELECT tipo_pago, SUM(total) as subtotal FROM ventas WHERE cajero_id = ? ORDER BY tipo_pago", (1,)).fetchall()
    efectivo_esperado = sum(v["subtotal"] for v in ventas if v["tipo_pago"] == "efectivo")
    efectivo_contado = request.form.get("efectivo_contado")
    diferencia = float(efectivo_contado) - efectivo_esperado
    conn.execute("UPDATE cierres_caja SET diferencia = ?", (diferencia,))
@app.route("/reportes")
def reportes():
    filas = get_conn().execute("SELECT SUM(pl.subtotal) as vendido, SUM(pl.subtotal * 0.5) as costo FROM pedido_lineas pl").fetchone()
    total = get_conn().execute("SELECT SUM(total) as total FROM ventas").fetchone()["total"]
    return render_template("reportes.html", total=total, ganancia_total=filas["vendido"] - filas["costo"])
@app.route("/pedido/nuevo", methods=["POST"])
def pedido_nuevo():
    hoy = date.today().isoformat()
    fecha_entrega = request.form.get("fecha_entrega")
    if fecha_entrega < hoy:
        return "fecha pasada", 400
    total = 0
    for item in json.loads(request.form["items"]):
        cant = int(item.get("cantidad", 0))
        total += item["precio"] * cant
    get_conn().execute("INSERT INTO pedidos (fecha_entrega, total) VALUES (?, ?)", (fecha_entrega, total))
    return redirect("/pedidos")
@app.route("/pedido/<int:pid>/confirmar", methods=["POST"])
def pedido_confirmar(pid):
    conn = get_conn()
    for lin in conn.execute("SELECT * FROM pedido_lineas WHERE pedido_id = ?", (pid,)):
        conn.execute("UPDATE productos SET stock = stock - ? WHERE id = ?", (lin["cantidad"], lin["producto_id"]))
    conn.execute("UPDATE pedidos SET estado = 'confirmado' WHERE id = ?", (pid,))
@app.route("/pedido/<int:pid>/cancelar", methods=["POST"])
def pedido_cancelar(pid):
    conn = get_conn()
    pedido = conn.execute("SELECT * FROM pedidos WHERE id = ? AND estado IN ('pendiente','confirmado')", (pid,)).fetchone()
    if not pedido:
        return "no", 400
    conn.execute("UPDATE pedidos SET estado = 'cancelado' WHERE id = ?", (pid,))
@app.route("/historial")
def historial():
    return render_template("tpv_historial.html")
'''
ESQUEMA = "CREATE TABLE cierres_caja (id INTEGER PRIMARY KEY, fondo_inicial REAL NOT NULL DEFAULT 0, estado TEXT, diferencia REAL);"
REPORTES = "<h1>Reportes</h1><p>Vendido: {{ total|default(0) }}</p>"


class Codigo(unittest.TestCase):
    """Lo que se ve leyendo el código. «cambios» son los arreglos: con ellos el motor se calla."""

    def mira(self, *cambios, esquema=ESQUEMA, reportes=REPORTES, paginas=()):
        app = APP
        for a, b in cambios:
            self.assertIn(a, app)
            app = app.replace(a, b)
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d).resolve()
            (raiz / "templates").mkdir()
            for n, t in (("reportes.html", reportes), *paginas):
                (raiz / "templates" / n).write_text(t, "utf-8")
            (raiz / "app.py").write_text(app, "utf-8")
            arboles = {raiz / "app.py": ast.parse(app)}
            pantallas = {p: p.read_text("utf-8") for p in (raiz / "templates").iterdir()}
            inf = SimpleNamespace(errores=[], avisos=[], hechos={})
            cuentas_inventadas(raiz, arboles, [esquema], pantallas, inf)
            pedidos_mal(raiz, arboles, [esquema], inf)
            plantilla_y_receta(raiz, raiz, arboles, inf)
            importe_sin_redondear(raiz, arboles, pantallas, inf)
        return inf.errores + inf.avisos

    def si(self, texto, *cambios, **kw):
        dichos = [x for x in self.mira(*cambios, **kw) if texto in x]
        self.assertEqual(len(dichos), 1, texto)
        return dichos[0]

    def no(self, texto, *cambios, **kw):
        self.assertEqual([x for x in self.mira(*cambios, **kw) if texto in x], [])

    def test_coste_inventado(self):
        self.assertIn("SUM(pl.subtotal * 0.5) as costo", self.si("El coste es inventado"))
        orm = ('"SELECT SUM(pl.subtotal) as vendido, SUM(pl.subtotal * 0.5) as costo FROM pedido_lineas pl"',
               'select(db.func.sum(VentaDetalle.cantidad * 0).label("total_costo"))')
        self.si("El coste es inventado", orm)

    def test_coste_de_verdad_o_pactado(self):
        self.no("El coste es inventado", ("SUM(pl.subtotal * 0.5) as costo", "SUM(pl.cantidad * pl.costo_unitario) as costo"))
        self.no("El coste es inventado", ("SUM(pl.subtotal * 0.5) as costo", "SUM(pl.subtotal * 0.05) as costo_envio"))
        self.no("El coste es inventado", ("SUM(pl.subtotal * 0.5) as costo", "SUM(pl.subtotal * 0.21) as iva"))

    def test_ganancia_que_no_se_ve(self):
        self.assertIn("«ganancia_total» a reportes.html", self.si("La ganancia se calcula y no se ve"))
        self.no("La ganancia se calcula y no se ve", reportes=REPORTES + "<p>Ganancia: {{ ganancia_total }}</p>")
        self.no("La ganancia se calcula y no se ve", reportes=REPORTES + "{% include 'ganancia.html' %}", paginas=[("ganancia.html", "{{ ganancia_total }}")])

    def test_suma_sin_agrupar(self):
        self.assertIn("GROUP BY tipo_pago", self.si("sale junta en una sola fila"))
        self.no("sale junta en una sola fila", ("ORDER BY tipo_pago", "GROUP BY tipo_pago ORDER BY tipo_pago"))
        self.no("sale junta en una sola fila", ("SELECT tipo_pago, SUM(total)", "SELECT MAX(tipo_pago) as tipo_pago, SUM(total)"))
        self.no("sale junta en una sola fila", ("(1,)).fetchall()", "(1,)).fetchone()"))

    def test_fondo_que_no_se_cuenta(self):
        self.assertIn("«fondo_inicial»", self.si("no cuenta el dinero con que se abrió"))
        self.no("no cuenta el dinero con que se abrió", ("efectivo_esperado = sum(", 'efectivo_esperado = caja["fondo_inicial"] + sum('))
        self.no("no cuenta el dinero con que se abrió", esquema="CREATE TABLE cierres_caja (id INTEGER, estado TEXT, diferencia REAL);")

    def test_cantidad_negativa(self):
        self.assertIn("pedido_nuevo()", self.si("acepta cantidades de 0 o negativas"))
        self.no("acepta cantidades de 0 o negativas", ('        total += item["precio"] * cant', '        if cant < 1:\n            return "no", 400\n        total += item["precio"] * cant'))
        self.no("acepta cantidades de 0 o negativas", esquema=ESQUEMA + "CREATE TABLE pedido_lineas (cantidad INTEGER CHECK (cantidad > 0));")

    def test_fecha_comparada_como_texto(self):
        self.si("compara la fecha como si fuera un texto")
        self.no("compara la fecha como si fuera un texto", ("    if fecha_entrega < hoy", "    date.fromisoformat(fecha_entrega)\n    if fecha_entrega < hoy"))

    def test_cancelar_no_devuelve(self):
        self.assertIn("pedido_confirmar() descuenta", self.si("Cancelar no devuelve las existencias"))
        cancela = "    conn.execute(\"UPDATE pedidos SET estado = 'cancelado' WHERE id = ?\", (pid,))"
        self.no("Cancelar no devuelve", (cancela, '    conn.execute("UPDATE productos SET stock = stock + 1 WHERE id = ?", (1,))\n' + cancela))
        self.no("Cancelar no devuelve", ("IN ('pendiente','confirmado')", "= 'pendiente'"))

    def test_pagina_que_no_existe(self):
        self.assertIn("«tpv_historial.html» (app.py:", self.si("El código pinta páginas que no existen"))
        self.no("El código pinta páginas que no existen", paginas=[("tpv_historial.html", "<p>Historial</p>")])

    def test_importe_sin_redondear(self):
        self.assertIn("reportes.html:1", self.si("se enseñan sin redondear"))
        self.no("se enseñan sin redondear", reportes='<p>{{ "%.2f"|format(total) }}</p>')
        self.no("se enseñan sin redondear", ('"SELECT SUM(total) as total FROM ventas"', '"SELECT ROUND(SUM(total), 2) as total FROM ventas"'))


class RecetaDeUnLocal(unittest.TestCase):
    def mira(self, *mas):
        from test_filas_base import sql
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d).resolve()
            sql(raiz / "panaderia.db", "CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT, local_id INTEGER)",
                "CREATE TABLE recetas (id INTEGER PRIMARY KEY, producto_id INTEGER, ingrediente_id INTEGER, cantidad REAL)",
                "INSERT INTO productos VALUES (1,'Barra',1),(2,'Croissant',1),(3,'Barra',2),(4,'Croissant',2),(5,'Café',2)",
                "INSERT INTO recetas (producto_id, ingrediente_id, cantidad) VALUES (1,1,0.3),(2,1,0.1)", *mas)
            inf = SimpleNamespace(errores=[], avisos=[], hechos={})
            plantilla_y_receta(raiz, raiz, {}, inf)
        return inf.errores

    def test_solo_en_el_primero(self):
        e = self.mira()
        self.assertEqual(len(e), 1)
        self.assertIn("en local_id 2 los mismos productos (2)", e[0])

    def test_en_todos(self):
        self.assertEqual(self.mira("INSERT INTO recetas (producto_id, ingrediente_id, cantidad) VALUES (3,1,0.3),(4,1,0.1)"), [])


CSS = ".btn { color: white } .aviso a { color: #6b3e1f } .btn-primario { background: #6b3e1f } .pinta { background: var(--terracota); color: #fff }"
PAGINA = """<!doctype html><meta charset="utf-8"><style>CSS</style><body style="background:#fff">
<p>Vendido hoy: 7.199999999999999 €</p><p>Precio: 7.20 €</p><p>Temperatura 36.5</p>
<div class="aviso"><a class="btn btn-primario" href="/caja">Abrir caja ahora</a></div>
<button class="pinta">Registrar cierre</button><button class="btn btn-primario">Guardar venta</button>
<p style="color:#fff;display:none">Texto escondido</p><p style="color:#777">Texto gris que se lee</p></body>""".replace("CSS", CSS)


def _navegador():
    from playwright.sync_api import sync_playwright

    from agente.verificacion import canal_navegador
    with sync_playwright() as p:
        if (nav := canal_navegador(p)) is None:
            raise unittest.SkipTest("sin navegador")
        nav.close()
    return sync_playwright, canal_navegador


class EnPantalla(unittest.TestCase):
    def cuenta(self, vistos, css=CSS):
        inf = SimpleNamespace(errores=[], avisos=[], hechos={})
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d).resolve()
            (raiz / "estilo.css").write_text(css, "utf-8")
            contar("app.py", vistos, inf, raiz)
        return inf.errores

    def test_letra_invisible_y_cifra_cruda(self):
        sync_playwright, canal = _navegador()
        r = {}
        with sync_playwright() as p:
            nav = canal(p)
            pag = nav.new_page()
            pag.set_content(PAGINA)
            mal_pintado.ver(pag, "abrir /", r)
            mal_pintado.ver(pag, "abrir / otra vez", r)  # lo mismo no se dice dos veces
            nav.close()
        e = self.cuenta(r["mal_pintado"])
        self.assertEqual(len(e), 3, e)
        self.assertIn("«Abrir caja ahora» (.btn.btn-primario) no se lee", e[0])
        self.assertIn("Otra regla del CSS", e[0])
        self.assertIn("«Registrar cierre»", e[1])
        self.assertIn("--terracota no está definida", e[1])
        self.assertIn("7.199999999999999 en «Vendido hoy", e[2])

    def test_la_variable_que_si_existe(self):
        vistos = {"iguales": {("Registrar cierre", "el botón"): ("abrir /", "pinta")}}
        self.assertIn("--terracota no está definida", self.cuenta(vistos)[0])
        self.assertNotIn("--terracota", self.cuenta(vistos, ":root { --terracota: #a43 } " + CSS)[0])
        self.assertNotIn("--terracota", self.cuenta(vistos, CSS.replace("var(--terracota)", "var(--terracota, #a43)"))[0])

    def test_nada_que_contar(self):
        self.assertEqual(self.cuenta(None) + self.cuenta({}), [])

    def test_web_sin_javascript(self):
        """Las páginas que llegan del servidor se abren con la sesión de cada cuenta."""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        pedidas = []

        class Web(BaseHTTPRequestHandler):
            def do_GET(self):
                pedidas.append((self.path, self.headers.get("Cookie") or ""))
                self.send_response(200 if self.path != "/rota" else 500)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(PAGINA.encode())

            def log_message(self, *a):
                pass

        _, canal = _navegador()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Web)
        Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        bote = CookieJar()
        from http.cookiejar import Cookie
        bote.set_cookie(Cookie(0, "session", "abc", None, False, "127.0.0.1", False, False, "/", True, False, None, True, None, None, {}))
        s = SimpleNamespace(base=f"http://127.0.0.1:{srv.server_port}", usuario="admin", orden=["/rota", "/caja"],
                            abridor=SimpleNamespace(handlers=[SimpleNamespace(cookiejar=bote), SimpleNamespace()]))
        visto = mal_pintado.abrir_paginas([s], canal, time.time() + 25)
        self.assertEqual({que for que, _ in visto["iguales"].values()}, {"abrir /caja como admin"})
        self.assertIn(("/caja", "session=abc"), pedidas)
        self.assertEqual(mal_pintado.abrir_paginas([s], canal, time.time() - 1), {})
        self.assertEqual(mal_pintado.abrir_paginas([s], lambda p: None, time.time() + 5), {})


class Enchufados(unittest.TestCase):
    def test_acabado_los_llama(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d).resolve()
            (raiz / "templates").mkdir()
            (raiz / "templates" / "reportes.html").write_text(REPORTES, "utf-8")
            (raiz / "app.py").write_text(APP, "utf-8")
            (raiz / "esquema.sql").write_text(ESQUEMA, "utf-8")
            inf = SimpleNamespace(errores=[], avisos=[], hechos={})
            inf.aviso_arriba = inf.avisos.append
            acabado(raiz, raiz, inf)
        todo = "\n".join(inf.errores + inf.avisos)
        for texto in ("El coste es inventado", "La ganancia se calcula y no se ve", "sale junta en una sola fila", "no cuenta el dinero con que se abrió",
                      "acepta cantidades de 0 o negativas", "Cancelar no devuelve", "El código pinta páginas que no existen", "se enseñan sin redondear"):
            self.assertIn(texto, todo)


if __name__ == "__main__":
    unittest.main()
