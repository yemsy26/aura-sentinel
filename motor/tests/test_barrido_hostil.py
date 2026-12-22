"""El barrido de valores raros (m4321): con datos buenos cada ruta funciona, y el recorrido de siempre no probaba más. Hypothesis
encontró 47 rutas con error 500 en 13 webs generadas, con valores sencillos («abc», «-1», una cifra gigante). Aquí la web es de
http.server, en un hilo, y la lista de rutas se escribe a mano: el motor .venv no trae Flask. La prueba con Flask de verdad se
salta si el intérprete no lo tiene (AURA_PYTHON_CON_FLASK apunta a uno que sí)."""
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import barrido_hostil, recorrido_web
from agente.recorrido_web import recorrer

TRAZA = "Traceback (most recent call last):\n  File \"app.py\", line 9, in vista\nValueError: invalid literal for int()"


def traza_de(texto: str) -> str:
    return next((linea for linea in texto.splitlines() if linea.startswith("ValueError")), "")


def crear_web(log: Path, db: Path):
    estado = {"bloqueada": False, "vistos": []}  # lo que la web recuerda entre peticiones (m4323)

    class Web(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def dar(self, estado, texto="ok"):
            self.send_response(estado)
            self.end_headers()
            self.wfile.write(texto.encode())

        def caer(self):
            with open(log, "a", encoding="utf-8") as f:
                f.write(TRAZA + "\n")
            self.dar(500, "Internal Server Error")

        def guardar(self, tabla, valor):
            con = sqlite3.connect(db)
            con.execute(f"insert into {tabla}(cantidad) values (?)", (valor,))
            con.commit()
            con.close()

        def do_GET(self):
            ruta = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
            if ruta.startswith("/protegida/"):  # sin la sesión buena manda al login, como Flask-Login
                if self.headers.get("X-Rol") != "admin":
                    self.send_response(302)
                    self.send_header("Location", "/login")
                    return self.end_headers()
                return self.dar(200)
            if ruta.startswith("/solo-admin/"):  # la cuenta sin el encabezado recibe 403
                if self.headers.get("X-Rol") != "admin":
                    return self.dar(403, "Sin permiso")
                return self.caer() if not ruta[12:].isdigit() else self.dar(200)
            if ruta == "/lista":  # bien con la base vacía, cae en cuanto el recorrido dejó algo guardado
                con = sqlite3.connect(db)
                hay = con.execute("select count(*) from productos").fetchone()[0]
                con.close()
                return self.caer() if hay else self.dar(200)
            if ruta.startswith("/item/"):  # sin validar: int("abc") revienta
                try:
                    int(ruta[6:])
                except ValueError:
                    return self.caer()
                return self.dar(200)
            if ruta.startswith("/seguro/"):
                return self.dar(200) if ruta[8:].isdigit() else self.dar(404, "No existe")
            if ruta.startswith("/roto/"):  # ni con datos buenos funciona: no se sabe armar una petición
                return self.caer()
            self.dar(200)

        def vender(self, cuerpo):
            """JSON con una lista de líneas: cada una se mira sola, nadie suma las repetidas contra el stock."""
            try:
                lineas = json.loads(cuerpo)
                total = sum(float(linea.get("cantidad")) for linea in lineas)  # [1] revienta: un número no tiene .get
            except (ValueError, TypeError, AttributeError):
                return self.caer()
            con = sqlite3.connect(db)
            con.execute("update inventario set stock = stock - ?", (total,))
            con.commit()
            con.close()
            self.dar(200)

        def do_POST(self):
            largo = int(self.headers.get("Content-Length") or 0)
            crudo = self.rfile.read(largo).decode()
            estado["vistos"].append(self.path)
            if self.path == "/abre":  # cae y deja la transacción abierta: lo que venga después no puede escribir
                estado["bloqueada"] = True
                return self.caer()
            if estado["bloqueada"]:
                return self.dar(500, "sqlite3.OperationalError: database is locked")
            if self.path == "/ventas":
                return self.vender(crudo)
            campos = urllib.parse.parse_qs(crudo)
            cantidad = (campos.get("cantidad") or [""])[0]
            try:
                n = float(cantidad)
            except ValueError:
                return self.dar(400, "La cantidad tiene que ser un número")
            if self.path == "/stock":  # acepta cualquier número: -5 y 1e20 también
                self.guardar("productos", n)
            elif self.path == "/stock-ok":
                if not 0 <= n <= 1_000_000:
                    return self.dar(400, "La cantidad no es válida")
                self.guardar("existencias", n)
            elif self.path == "/stock-finito":  # rechaza texto, nan, infinito y negativos; no pone máximo
                if not 0 <= n < float("inf"):
                    return self.dar(400, "La cantidad no es válida")
                self.guardar("existencias", n)
            self.dar(200)

    Web.estado = estado
    return Web


class Servidor:
    """La web, un registro de errores y una base con las tablas vacías."""

    def __enter__(self):
        self.raiz = Path(tempfile.mkdtemp(prefix="hostil_"))
        self.log = self.raiz / "web.log"
        self.log.write_text("")
        db = self.raiz / "datos.db"
        con = sqlite3.connect(db)
        con.execute("create table productos(cantidad real)")
        con.execute("create table existencias(cantidad real)")
        con.execute("create table inventario(stock real)")
        con.execute("insert into inventario values (8.5)")
        con.commit()
        con.close()
        self.web = crear_web(self.log, db)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), self.web)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.db = db
        self.r = self.cuenta()
        return self

    def cuenta(self, rol=None):
        """Una sesión del recorrido: con rol «admin» manda el encabezado que la web de prueba pide."""
        abridor = urllib.request.build_opener()
        if rol:
            abridor.addheaders = [("X-Rol", rol)]
        return SimpleNamespace(abridor=abridor, log=self.log, errores=[], base=f"http://127.0.0.1:{self.http.server_address[1]}/")

    def __exit__(self, *a):
        self.http.shutdown()
        self.http.server_close()
        shutil.rmtree(self.raiz, ignore_errors=True)

    def barrer(self, rutas, sesiones=None):
        return barrido_hostil.probar(sesiones or self.r, rutas, self.raiz, traza_de, time.time() + 30)

    def guardar_algo(self):
        con = sqlite3.connect(self.db)
        con.execute("insert into productos values (3)")
        con.commit()
        con.close()


def ruta(regla, metodos=("GET",), claves=()):
    return {"regla": regla, "metodos": list(metodos), "claves": list(claves), "json": False}


def ruta_json(regla, claves, lista=True):
    return {"regla": regla, "metodos": ["POST"], "claves": list(claves), "json": True, "lista": lista}


class BarridoHostil(unittest.TestCase):
    def test_ruta_que_revienta_con_letras(self):
        with Servidor() as s:
            h = s.barrer([ruta("/item/<n>")])
        self.assertEqual(h["rutas"], 1)
        self.assertEqual(len(h["fallos"]), 1, h)
        self.assertEqual(h["fallos"][0]["estado"], 500)
        self.assertIn("ValueError", h["fallos"][0]["traza"])
        self.assertIn("GET /item/abc", h["fallos"][0]["ejemplo"])

    def test_ruta_que_avisa_con_un_404_no_es_fallo(self):
        with Servidor() as s:
            h = s.barrer([ruta("/seguro/<n>")])
        self.assertEqual(h["rutas"], 1)
        self.assertEqual(h["fallos"], [])

    def test_ruta_que_ya_falla_con_datos_buenos_es_un_fallo_y_no_se_sigue(self):
        with Servidor() as s:
            h = s.barrer([ruta("/roto/<n>")])
        self.assertEqual((h["rutas"], len(h["fallos"])), (0, 1))
        self.assertIn("GET /roto/1 con valores corrientes", h["fallos"][0]["ejemplo"])  # la ruta con el valor puesto, no la regla
        self.assertEqual(h["fallos"][0]["estado"], 500)

    def test_lo_que_el_recorrido_ya_conto_no_se_repite(self):
        with Servidor() as s:
            s.r.errores = [{"traza": "ValueError: invalid literal for int()"}]
            h = s.barrer([ruta("/item/<n>")])
        self.assertEqual(h["fallos"], [])

    def test_cantidad_negativa_o_enorme_guardada(self):
        with Servidor() as s:
            h = s.barrer([ruta("/stock", ("POST",), ("cantidad",)), ruta("/stock-ok", ("POST",), ("cantidad",))])
        columnas = {i["columna"] for i in h["invariantes"]}
        self.assertEqual(columnas, {"productos.cantidad|negativo", "productos.cantidad|enorme"}, h["invariantes"])
        self.assertEqual(h["fallos"], [])  # «abc» recibe un 400 con mensaje: eso es lo correcto

    def test_ruta_sin_nada_que_cambiar_se_salta(self):
        with Servidor() as s:
            h = s.barrer([ruta("/inicio")])
        self.assertEqual((h["rutas"], h["candidatas"], h["fallos"]), (0, 0, []))
        self.assertEqual(h["peticiones"], 1)  # solo volver a abrir la página con lo que dejó el recorrido

    def test_la_traza_del_servidor_no_se_confunde_con_la_de_otra_peticion(self):
        with Servidor() as s:
            s.log.write_text(TRAZA + "\n")  # una caída anterior, que nadie pidió ahora
            h = s.barrer([ruta("/seguro/<n>")])
        self.assertEqual(h["fallos"], [])


class VariasCuentas(unittest.TestCase):
    def test_si_la_primera_cuenta_no_tiene_permiso_se_usa_la_siguiente(self):
        with Servidor() as s:
            h = s.barrer([ruta("/solo-admin/<n>")], [s.cuenta(), s.cuenta("admin")])
        self.assertEqual(h["rutas"], 1, h)
        self.assertTrue(h["fallos"][0]["ejemplo"].startswith("GET /solo-admin/"), h["fallos"])  # la de la cuenta que sí entra
        self.assertEqual(h["descartadas"], {})

    def test_si_ninguna_cuenta_tiene_permiso_se_anota_como_sin_probar(self):
        with Servidor() as s:
            h = s.barrer([ruta("/solo-admin/<n>")], [s.cuenta(), s.cuenta("empleado")])
        self.assertEqual((h["rutas"], h["fallos"], h["candidatas"]), (0, [], 1))
        self.assertEqual(h["descartadas"], {"sin permiso": ["GET /solo-admin/<n>"]})
        aviso = barrido_hostil.sin_probar(h)
        self.assertIn("0 de las 1 rutas", aviso)
        self.assertIn("/solo-admin/<n>", aviso)

    def test_una_sola_sesion_sigue_valiendo(self):
        with Servidor() as s:
            h = s.barrer([ruta("/item/<n>")], s.r)
        self.assertEqual(h["rutas"], 1)


class CuerposYPaginas(unittest.TestCase):
    def test_un_cuerpo_json_que_no_es_lo_esperado_revienta(self):
        with Servidor() as s:
            h = s.barrer([ruta_json("/ventas", ("producto_id", "cantidad"))])
        ejemplos = " | ".join(g["ejemplo"] for g in h["fallos"])
        self.assertIn("con el cuerpo [1]", ejemplos)
        self.assertEqual(h["fallos"][0]["estado"], 500)

    def test_la_misma_linea_muchas_veces_deja_el_stock_en_negativo(self):
        with Servidor() as s:
            h = s.barrer([ruta_json("/ventas", ("producto_id", "cantidad"))])
        self.assertIn("inventario.stock|negativo", {i["columna"] for i in h["invariantes"]}, h["invariantes"])
        self.assertIn("repetida", next(i["ejemplo"] for i in h["invariantes"] if i["columna"] == "inventario.stock|negativo"))

    def test_un_cuerpo_que_no_es_una_lista_no_se_repite(self):
        with Servidor() as s:
            h = s.barrer([ruta_json("/ventas", ("cantidad",), lista=False)])
        self.assertEqual(h["invariantes"], [])  # sin «lista» la línea repetida no tiene sentido

    def test_una_pagina_que_cae_con_los_datos_del_recorrido(self):
        with Servidor() as s:
            sin_datos = s.barrer([ruta("/lista")])
            s.guardar_algo()
            h = s.barrer([ruta("/lista")])
        self.assertEqual(sin_datos["fallos"], [])
        self.assertEqual(len(h["fallos"]), 1, h)
        self.assertIn("GET /lista con los datos que dejó el recorrido", h["fallos"][0]["ejemplo"])

    def test_si_el_recorrido_ya_vio_esa_caida_no_se_repite(self):
        with Servidor() as s:
            s.guardar_algo()
            s.r.errores = [{"traza": "ValueError: invalid literal for int()"}]
            h = s.barrer([ruta("/lista")])
        self.assertEqual(h["fallos"], [])

    def test_una_pagina_que_cae_con_lo_que_guardo_el_propio_barrido(self):
        with Servidor() as s:
            h = s.barrer([ruta("/lista"), ruta("/stock", ("POST",), ("cantidad",))])
        ejemplos = " | ".join(g["ejemplo"] for g in h["fallos"])
        self.assertIn("GET /lista con los datos que dejó el barrido", ejemplos)



class HuecosM4323(unittest.TestCase):
    def test_el_mismo_error_con_otro_valor_es_un_solo_grupo(self):
        a = barrido_hostil._clave_grupo("ValueError: invalid literal for int() with base 10: 'abc'", 500, "POST /x")
        b = barrido_hostil._clave_grupo("ValueError: invalid literal for int() with base 10: 'nan'", 500, "POST /y")
        self.assertEqual(a, b)
        self.assertEqual(barrido_hostil._clave_grupo("", 500, "POST /x"), "500 POST /x")

    def test_rutas_que_cierran_cuentas_y_el_login(self):
        for regla in ("/usuarios/<n>/toggle", "/admin/users/<id>/deactivate", "/empleados/<n>/baja"):
            self.assertTrue(barrido_hostil.CERRAR_CUENTA.search(regla), regla)
            self.assertTrue(recorrido_web.CERRAR_MI_CUENTA.search(regla), regla)
        for regla in ("/productos/<n>/toggle", "/usuarios", "/ventas/<n>"):
            self.assertFalse(barrido_hostil.CERRAR_CUENTA.search(regla), regla)
        for destino in ("/login", "/auth/", "/iniciar-sesion"):
            self.assertTrue(barrido_hostil.LOGIN_URL.search(destino), destino)
        self.assertFalse(barrido_hostil.LOGIN_URL.search("/login/recuperar"))

    def test_el_texto_del_boton_cuenta_como_boton(self):
        pagina = recorrido_web._Pagina()
        pagina.feed('<form method="post" action="/x"><button type="submit">Eliminar</button></form>')
        campos = pagina.formularios[0]["campos"]
        botones = " ".join(c.get("value", "") + " " + c.get("name", "") + " " + c.get("texto", "") for c in campos if c["tipo"] in ("submit", "button", "image"))
        self.assertTrue(recorrido_web.NO_TOCAR.search(botones))

    def test_si_lo_mandan_al_login_prueba_con_la_otra_cuenta(self):
        with Servidor() as s:
            h = s.barrer([ruta("/protegida/<n>")], [s.cuenta(), s.cuenta("admin")])
        self.assertEqual((h["rutas"], h["fallos"], h["descartadas"]), (1, [], {}))

    def test_si_lo_mandan_al_login_con_todas_es_sin_permiso(self):
        with Servidor() as s:
            h = s.barrer([ruta("/protegida/<n>")], s.cuenta())
        self.assertEqual(h["descartadas"], {"sin permiso": ["GET /protegida/<n>"]})

    def test_cerrar_cuentas_se_prueba_al_final(self):
        with Servidor() as s:
            s.barrer([ruta("/usuarios/<n>/toggle", ("POST",)), ruta("/stock", ("POST",), ("cantidad",))])
            vistos = s.web.estado["vistos"]
        self.assertIn("/usuarios/1/toggle", vistos)
        self.assertLess(vistos.index("/stock"), vistos.index("/usuarios/1/toggle"))

    def test_base_bloqueada_tras_un_500_es_un_fallo_de_la_web(self):
        with Servidor() as s:
            h = s.barrer([ruta("/abre", ("POST",), ("cantidad",)), ruta("/guarda", ("POST",), ("cantidad",)), ruta("/otra", ("POST",), ("cantidad",))])
        bloqueo = [g for g in h["fallos"] if g.get("bloquea")]
        self.assertEqual(len(bloqueo), 1)
        self.assertIn("tras el error de POST /abre la base de datos se queda bloqueada", bloqueo[0]["ejemplo"])
        self.assertEqual(h["descartadas"]["base bloqueada"], ["POST /guarda", "POST /otra"])
        self.assertIn("se quedó bloqueada", barrido_hostil.sin_probar(h))


class AvisoSinProbar(unittest.TestCase):
    def test_sin_nada_descartado_no_hay_aviso(self):
        self.assertEqual(barrido_hostil.sin_probar({"rutas": 5, "candidatas": 6, "descartadas": {}}), "")
        self.assertEqual(barrido_hostil.sin_probar({}), "")

    def test_se_prueba_menos_de_la_mitad_hay_aviso(self):
        aviso = barrido_hostil.sin_probar({"rutas": 2, "candidatas": 9, "descartadas": {"no se pudo armar": ["POST /a", "POST /b"]}})
        self.assertIn("2 de las 9", aviso)

    def test_el_tiempo_acabado_con_varias_rutas_pendientes_avisa(self):
        aviso = barrido_hostil.sin_probar({"rutas": 8, "candidatas": 12, "descartadas": {"sin tiempo": ["a", "b", "c", "d"]}})
        self.assertIn("8 de las 12", aviso)


class FallosDeLaPropiaPrueba(unittest.TestCase):
    """m4325: un número finito descomunal no es un error, y un fallo de la prueba no se traga lo hallado."""

    def test_un_numero_descomunal_pero_finito_es_aviso_no_error(self):
        with Servidor() as s:
            h = s.barrer([ruta("/stock-finito", ("POST",), ("cantidad",))])
        self.assertEqual((h["fallos"], h["invariantes"]), ([], []), h)
        self.assertEqual([g["columna"] for g in h["gigantes"]], ["existencias.cantidad|gigante"])
        aviso = barrido_hostil.avisos(h)
        self.assertEqual(len(aviso), 1)
        self.assertIn("existencias.cantidad", aviso[0])
        self.assertIn("no es un error", aviso[0])
        self.assertEqual(barrido_hostil.avisos({}), [])
        varias = [{"columna": f"t.c{i}|gigante", "ejemplo": "POST /a con x=1"} for i in range(4)]
        aviso = barrido_hostil.avisos({"gigantes": varias})
        self.assertEqual(len(aviso), 1)
        self.assertIn("(lo mismo en t.c1, t.c2, t.c3)", aviso[0])

    def test_si_la_prueba_falla_en_una_ruta_siguen_las_demas_y_se_dice(self):
        original = barrido_hostil._Barrido.probar_ruta

        def probar_ruta(barrido, rt, metodo):
            if rt["regla"] == "/rara/<n>":
                raise KeyError("campo")
            return original(barrido, rt, metodo)

        with Servidor() as s, mock.patch.object(barrido_hostil._Barrido, "probar_ruta", probar_ruta):
            h = s.barrer([ruta("/rara/<n>"), ruta("/item/<n>")])
        self.assertEqual([g["rutas"] for g in h["fallos"]], [["GET /item/<n>"]], h)
        self.assertEqual(h["descartadas"]["falló la prueba"], ["GET /rara/<n>: KeyError"])
        aviso = barrido_hostil.sin_probar(h)
        self.assertIn("la propia prueba falló", aviso)
        self.assertIn("GET /rara/<n>: KeyError", aviso)

    def test_si_falla_el_barrido_entero_se_dice_con_que(self):
        aviso = barrido_hostil.sin_probar({"rutas": 0, "candidatas": 0, "descartadas": {}, "roto": "TypeError"})
        self.assertIn("la propia prueba falló (TypeError)", aviso)


def python_con_flask():
    if importlib.util.find_spec("flask"):
        return sys.executable
    otro = os.environ.get("AURA_PYTHON_CON_FLASK")
    return otro if otro and Path(otro).exists() else None


APP_FLASK = '''import sqlite3
from flask import Flask, request

app = Flask(__name__)


@app.route("/")
def inicio():
    return '<a href="/item/1">Item</a>'


@app.route("/item/<n>")
def item(n):
    return str(int(n) * 2)


@app.route("/ajustar", methods=["GET", "POST"])
def ajustar():
    if request.method == "POST":
        return str(int(request.form["cantidad"]))
    return '<form method="post"><input name="cantidad"></form>'


@app.route("/salir")
def salir():
    return "adios"



if __name__ == "__main__":
    app.run()
'''


APP_LISTA = '''from flask import Flask, jsonify, request

app = Flask(__name__)


@app.route("/")
def inicio():
    return "<h1>Ventas</h1>"


@app.route("/ventas", methods=["POST"])
def vender():
    datos = request.get_json()
    total = 0
    for item in datos:
        total += item.get("producto_id") * item.get("cantidad")
    return jsonify(total=total)


if __name__ == "__main__":
    app.run()
'''


APP_OBJETO_CON_LINEAS = '''from flask import Flask, jsonify, request

app = Flask(__name__)


@app.route("/")
def inicio():
    return "<h1>Pedidos</h1>"


@app.route("/pedidos", methods=["POST"])
def pedir():
    if request.is_json:
        datos = request.get_json()
        cliente = datos.get("cliente_id")
        items = datos.get("items", [])
    else:
        cliente = request.form.get("cliente_id")
        items = request.get_json(silent=True) or []
    total = 0
    for item in items:
        total += item.get("cantidad", 0)
    return jsonify(cliente=cliente, total=total)


if __name__ == "__main__":
    app.run()
'''


@unittest.skipUnless(python_con_flask(), "sin Flask en este intérprete (ni AURA_PYTHON_CON_FLASK)")
class BarridoConFlask(unittest.TestCase):
    def test_la_web_avisa_de_sus_rutas_y_el_recorrido_las_barre(self):
        raiz = Path(tempfile.mkdtemp(prefix="hostil_flask_"))
        try:
            (raiz / "app.py").write_text(APP_FLASK, encoding="utf-8")
            r = recorrer(raiz / "app.py", python_con_flask(), [])
        finally:
            shutil.rmtree(raiz, ignore_errors=True)
        self.assertIsNotNone(r)
        hostiles = r["hostiles"]
        self.assertGreaterEqual(hostiles["rutas"], 2, hostiles)
        rutas = {x for g in hostiles["fallos"] for x in g["rutas"]}
        self.assertIn("GET /item/<n>", rutas)
        self.assertIn("POST /ajustar", rutas)
        self.assertFalse(any("salir" in x for x in rutas))  # lo que cierra la sesión no se barre

    def test_las_lineas_de_una_venta_se_leen_con_el_nombre_de_la_vuelta(self):
        raiz = Path(tempfile.mkdtemp(prefix="hostil_lista_"))
        try:
            (raiz / "app.py").write_text(APP_LISTA, encoding="utf-8")
            r = recorrer(raiz / "app.py", python_con_flask(), [])
        finally:
            shutil.rmtree(raiz, ignore_errors=True)
        self.assertIsNotNone(r)
        ejemplos = " | ".join(g["ejemplo"] for g in r["hostiles"]["fallos"])
        self.assertIn("POST /ventas con el cuerpo [1]", ejemplos, r["hostiles"])  # [1].get(...) revienta

    def test_un_objeto_con_lineas_dentro_no_se_manda_como_lista(self):
        raiz = Path(tempfile.mkdtemp(prefix="hostil_objeto_"))
        try:
            (raiz / "app.py").write_text(APP_OBJETO_CON_LINEAS, encoding="utf-8")
            r = recorrer(raiz / "app.py", python_con_flask(), [])
        finally:
            shutil.rmtree(raiz, ignore_errors=True)
        self.assertIsNotNone(r)
        ejemplos = " | ".join(g["ejemplo"] for g in r["hostiles"]["fallos"])
        self.assertNotIn("valores corrientes", ejemplos, r["hostiles"])  # el cuerpo bueno es un objeto: no cae
        self.assertIn("POST /pedidos con items=[1]", ejemplos, r["hostiles"])  # y la lista de dentro sí se prueba con valores raros


if __name__ == "__main__":
    unittest.main()
