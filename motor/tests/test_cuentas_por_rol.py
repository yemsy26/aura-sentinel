"""La web se prueba con una cuenta de cada rol, y lo que no se pudo probar se dice (m4311): una panadería se entregó como terminada con los
informes del encargado en error 500 y sin ninguna forma de vender, y verificar no decía ni una cosa ni la otra."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import recorrido_web, verificacion
from agente.cuentas_web import con_que_entrar, cuentas_de_la_base
from agente.proyecto import Informe

WEB = r'''import sys, urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
# __EXTRA__
VARIANTE = "__VARIANTE__"
FORM = ('<form method="post" action="/entrar"><input name="username"><input type="password" name="password">'
        '<button>Entrar</button></form>')
USERS = {"admin": ("admin123", "admin"), "encargado1": ("encargado123", "encargado"), "cajero1": ("cajero123", "cajero")}


class Web(BaseHTTPRequestHandler):
    def responder(self, estado, cuerpo, cabeceras=()):
        self.send_response(estado)
        for k, v in cabeceras:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(cuerpo.encode())

    def quien(self):
        for trozo in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = trozo.strip().partition("=")
            if k == "sesion" and v in USERS:
                return v
        return None

    def do_GET(self):
        if self.path == "/entrar":
            return self.responder(200, FORM)
        u = self.quien()
        if u is None:
            return self.responder(302, "", [("Location", "/entrar")])
        if self.path == "/clave/cambiar":
            return self.responder(200, "<h1>Cambia la clave</h1>")
        if self.path == "/reportes" and (VARIANTE == "todos" or VARIANTE == "encargado" and USERS[u][1] == "encargado"):
            return self.responder(500, "Traceback (most recent call last):\nNameError: name 'Venta' is not defined")
        self.responder(200, f'<p>Hola {u}</p><nav><a href="/reportes">Informes</a></nav>')

    def do_POST(self):
        datos = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        u = datos.get("username")
        if u in USERS and USERS[u][0] == datos.get("password"):
            destino = "/clave/cambiar" if VARIANTE == "cambiar" and u != "admin" else "/"
            return self.responder(302, "", [("Location", destino), ("Set-Cookie", f"sesion={u}; Path=/")])
        self.responder(200, "<p>Usuario o clave incorrectos</p>" + FORM)

    def log_message(self, *a):
        pass


HTTPServer(("127.0.0.1", 5000), Web).serve_forever()
'''
ACCESOS = [("admin", "admin123"), ("encargado1", "encargado123"), ("cajero1", "cajero123")]


def base(carpeta: Path, filas, columnas="id INTEGER PRIMARY KEY, username TEXT, password_hash TEXT, rol TEXT, activo INTEGER"):
    con = sqlite3.connect(carpeta / "datos.db")
    con.execute(f"CREATE TABLE usuarios ({columnas})")
    con.executemany(f"INSERT INTO usuarios VALUES ({','.join('?' * len(filas[0]))})", filas)
    con.commit()
    con.close()


FILAS = [(1, "admin", "x", "admin", 1), (2, "encargado1", "x", "encargado", 1), (3, "cajero1", "x", "cajero", 1)]


class Temporal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.raiz = Path(tmp.name)


class Cuentas(Temporal):
    def test_rol_en_la_tabla_y_cuentas_apagadas(self):
        base(self.raiz, [*FILAS, (4, "viejo", "x", "cajero", 0)])
        self.assertEqual({(c["usuario"], c["rol"]) for c in cuentas_de_la_base(self.raiz)},
                         {("admin", "admin"), ("encargado1", "encargado"), ("cajero1", "cajero")})

    def test_rol_por_numero(self):
        base(self.raiz, [(1, "ana", "x", 2)], "id INTEGER, username TEXT, clave TEXT, rol_id INTEGER")
        con = sqlite3.connect(self.raiz / "datos.db")
        con.execute("CREATE TABLE roles (id INTEGER, nombre TEXT)")
        con.execute("INSERT INTO roles VALUES (2, 'cajero')")
        con.commit()
        con.close()
        self.assertEqual([(c["usuario"], c["rol"]) for c in cuentas_de_la_base(self.raiz)], [("ana", "cajero")])

    def test_una_base_que_no_lo_es_no_estorba(self):
        (self.raiz / "datos.db").write_bytes(b"no soy una base")
        self.assertEqual(cuentas_de_la_base(self.raiz), [])

    def test_solo_las_que_nombra_el_proyecto_y_no_las_ya_vistas(self):
        base(self.raiz, FILAS)
        con_que = con_que_entrar(cuentas_de_la_base(self.raiz), ACCESOS[:2], {"admin"})
        self.assertEqual(list(con_que), ["encargado"])
        self.assertEqual(con_que["encargado"][0]["pares"][0], ("encargado1", "encargado123"))


class Recorrido(Temporal):
    def correr(self, variante="", accesos=None, extra=""):
        (self.raiz / "app.py").write_text(WEB.replace("__VARIANTE__", variante).replace("__EXTRA__", extra), encoding="utf-8")
        base(self.raiz, FILAS)
        r = recorrido_web.recorrer(self.raiz / "app.py", sys.executable, accesos or ACCESOS)
        self.assertEqual(r["usuario"], "admin")
        return r

    def test_la_pagina_que_solo_falla_al_encargado(self):
        r = self.correr("encargado")
        [e] = r["errores"]
        self.assertEqual((e["que"], e["estado"]), ("abrir /reportes como encargado1 (rol encargado)", 500))
        self.assertEqual(r["cuentas"]["entraron"], [("encargado1", "encargado"), ("cajero1", "cajero")])

    def test_la_que_falla_a_todos_se_cuenta_una_vez(self):
        self.assertEqual(len(self.correr("todos")["errores"]), 1)

    def test_una_web_sana_no_da_nada(self):
        r = self.correr()
        self.assertEqual((r["errores"], r["cuentas"]["sin_entrar"], r["venta_motivo"]), ([], [], ""))

    def test_si_la_clave_del_proyecto_no_entra_se_dice(self):
        r = self.correr(accesos=[("admin", "admin123"), ("encargado1", "test123"), ("cajero1", "cajero123")])
        [m] = r["cuentas"]["sin_entrar"]
        self.assertIn("el rol «encargado» (usuario encargado1): no entra", m)
        self.assertEqual(r["cuentas"]["entraron"], [("cajero1", "cajero")])

    def test_si_pide_cambiar_la_clave_se_dice(self):
        r = self.correr("cambiar")
        self.assertEqual(r["cuentas"]["entraron"], [])
        self.assertEqual(len(r["cuentas"]["sin_entrar"]), 2)
        self.assertIn("cambiar la contraseña", r["cuentas"]["sin_entrar"][0])

    def test_con_limite_de_intentos_no_se_toca(self):
        self.assertEqual(self.correr("encargado", extra="from flask_limiter import Limiter")["cuentas"],
                         {"entraron": [], "sin_entrar": [], "errores": []})


def venta(estado="", **k):
    return {"errores": [], "servidor": [], "probadas": 0, "guardadas": 0, "sin_desplegable": 0, "defecto": [],
            "estados": [("/ventas/nueva", estado)] if estado else [], **k}


class Venta(unittest.TestCase):
    def test_lo_que_dice_algo_no_es_sin_probar(self):
        for v in (venta(guardadas=1), venta(errores=[{"mensaje": "x"}]), venta(servidor=[{}])):
            self.assertEqual(recorrido_web._motivo_venta(v, True), "")

    def test_sin_productos(self):
        self.assertIn("no hay productos", recorrido_web._motivo_venta(venta("sin_desplegable"), False))

    def test_sin_existencias_no_es_sin_productos(self):
        for hay in (True, False):
            motivo = recorrido_web._motivo_venta(venta("agotados"), hay)
            self.assertIn("sin existencias", motivo)
            self.assertNotIn("no hay productos", motivo)

    def test_sin_navegador_y_sin_formulario(self):
        self.assertIn("navegador", recorrido_web._motivo_venta(None, True))
        self.assertIn("no se encontró el formulario", recorrido_web._motivo_venta(venta(), True))

    def con_otras(self, *resultados):
        sesiones = [mock.Mock(usuario=f"u{i}") for i in range(len(resultados))]
        with mock.patch.object(recorrido_web, "_probar_venta", side_effect=resultados):
            return recorrido_web._venta_de_otra_cuenta(venta("fuera"), "el administrador no", sesiones, "edge")

    def test_el_cajero_si_puede(self):
        v, motivo = self.con_otras((None, ""), (venta("fuera"), "fuera"), (venta(guardadas=1), ""))
        self.assertEqual((v["guardadas"], motivo), (1, ""))

    def test_lo_que_le_dicen_al_cajero_no_es_un_error(self):
        v, motivo = self.con_otras((venta("sin_guardar", errores=[{"mensaje": "Abre la caja"}]), ""))
        self.assertEqual(v["errores"], [])
        self.assertEqual(motivo, "el administrador no; como u0, la web responde «Abre la caja»")

    def sin_derecho(self, usuario):
        return venta("sin_guardar", errores=[{"tipo": "sin_derecho", "usuario": usuario, "mensaje": "Sin permiso"}])

    def test_a_quien_no_dejan_vender_se_le_anota_y_se_sigue_con_el_siguiente(self):
        """Panadería de m4315: el repartidor y la dueña veían «Cobrar» y no podían; la cajera sí."""
        v, motivo = self.con_otras((self.sin_derecho("u0"), ""), (self.sin_derecho("u1"), ""), (venta(guardadas=1), ""))
        self.assertEqual((v["guardadas"], [e["usuario"] for e in v["errores"]], motivo), (1, ["u0", "u1"], ""))

    def test_si_no_dejan_a_nadie_quedan_todos_anotados(self):
        v, _ = self.con_otras((self.sin_derecho("u0"), ""), (self.sin_derecho("u1"), ""))
        self.assertEqual((v["guardadas"], [e["usuario"] for e in v["errores"]]), (0, ["u0", "u1"]))


class Mensajes(Temporal):
    def test_verificar_lo_dice_arriba_y_lo_apunta(self):
        (self.raiz / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\napp.run()\n", encoding="utf-8")
        r = {"errores": [], "rotos": [], "paginas": 3, "formularios": 1, "usuario": "admin", "sin_entrar": False, "entrar_js": False, "navegador": None, "plantillas": [],
             "venta_motivo": "la pantalla /ventas/nueva: no ofrece ningún producto que elegir",
             "cuentas": {"entraron": [("cajero1", "cajero")], "sin_entrar": ["el rol «encargado» (usuario e): no entra"], "errores": []}}
        inf = Informe()
        inf.avisos.append("otro aviso")
        with mock.patch.object(verificacion, "recorrer", return_value=r), \
                mock.patch.object(verificacion, "recorrer_con_navegador", return_value=None, create=True):
            verificacion.probar_web(self.raiz, self.raiz / "app.py", sys.executable, inf)
        sin = [a for a in inf.avisos if "SIN PROBAR" in a]
        self.assertEqual(len(sin), 2)
        self.assertEqual(sum("SIN PROBAR la venta: la pantalla /ventas/nueva" in a for a in sin), 1)
        self.assertTrue(set(sin) <= inf.arriba)  # no quedan enterrados entre los demás avisos
        self.assertTrue(all("no metas datos" in a for a in sin))  # r12: «arréglalo» llevó a cambiar la siembra
        self.assertEqual(len(inf.hechos["sin_probar"]), 2)

    def test_el_navegador_que_se_corta_se_dice(self):
        (self.raiz / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\napp.run()\n", encoding="utf-8")
        nav = {"errores": [], "avisos_js": [], "usuario": "admin", "sin_entrar": False, "secciones": 2, "formularios": 0, "menu_quieto": [],
               "nuevo_sin_campos": [], "registro": False, "otro_puerto": None, "clave_a_la_vista": False, "cambio_clave": False,
               "login_invisible": None, "sin_autorizacion": [], "cortado": "Error"}
        r = {"errores": [], "rotos": [], "paginas": 3, "formularios": 1, "usuario": "admin", "sin_entrar": False, "entrar_js": True,
             "navegador": nav, "plantillas": []}
        inf = Informe()
        with mock.patch.object(verificacion, "recorrer", return_value=r):
            verificacion.probar_web(self.raiz, self.raiz / "app.py", sys.executable, inf)
        self.assertEqual(sum("SIN PROBAR todas las secciones de la web" in a for a in inf.avisos), 1)
        self.assertEqual(len(inf.hechos["sin_probar"]), 1)


class PaginaQueCambia(unittest.TestCase):
    def test_listar_lo_intenta_otra_vez_si_la_pagina_navego(self):
        pag = mock.Mock()
        pag.evaluate.side_effect = [RuntimeError("Execution context was destroyed"), [{"texto": "Ventas"}]]
        self.assertEqual(recorrido_web._listar(pag, "menu"), [{"texto": "Ventas"}])
        pag.wait_for_load_state.assert_called_once()


if __name__ == "__main__":
    unittest.main()
