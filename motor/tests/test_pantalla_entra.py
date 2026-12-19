"""ver_pantalla con una web que pide entrar: entra con la cuenta de ejemplo y enseña las pantallas de dentro."""

import http.cookies
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import pantalla
from agente.herramientas import Herramientas

CSS = "body{font-family:sans-serif;margin:20px;background:#fff;color:#222}"
ENTRAR = ('<form method="post" action="/login"><label>Usuario <input name="usuario"></label>'
          '<label>Clave <input type="password" name="clave"></label><button>Entrar</button></form>')
SIN_REGLAS = '<div class="rejilla"><div class="tarjeta">A</div><p class="cifra">1</p><p class="pie-tarjeta">b</p></div>'
CLAVES = {"admin": "admin123", "cajero": "cajero123"}


class App(BaseHTTPRequestHandler):
    """/: lleva al login o al panel. /ventas: los dos. /informes: solo admin (al cajero lo devuelve al panel)."""
    en_la_raiz = False  # el formulario de entrar sale en la propia /, sin cambiar de dirección
    intentos: ClassVar[list[tuple[str, str]]] = []

    def _html(self, cuerpo: str, estado: int = 200, cabeceras: tuple = ()) -> None:
        datos = f"<!doctype html><meta charset=utf-8><title>Tienda</title><style>{CSS}</style><h1>Tienda</h1>{cuerpo}".encode()
        self.send_response(estado)
        for k, v in (*cabeceras, ("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(datos)))):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(datos)

    def _ve_a(self, ruta: str, *cabeceras) -> None:
        self._html("", 302, (("Location", ruta), *cabeceras))

    def do_GET(self):
        ruta = urllib.parse.urlparse(self.path).path
        galleta = http.cookies.SimpleCookie(self.headers.get("Cookie", "")).get("quien")
        quien = galleta.value if galleta else ""
        if ruta == "/login":
            return self._html(ENTRAR)
        if ruta == "/registro":
            return self._html('<form><input name="nombre"><input name="correo"><input type="password"><button>Crear cuenta</button></form>')
        if not quien:
            return self._html(ENTRAR) if self.en_la_raiz else self._ve_a("/login")
        if ruta == "/" or (ruta == "/informes" and quien != "admin"):
            return self._ve_a("/panel")
        if ruta == "/roto":
            return self._html("<p>Error interno</p>", 500)
        paginas = {"/panel": f"<p>Panel de {quien}</p>", "/ventas": "<p>Nueva venta</p>", "/informes": "<p>Ganancias</p>", "/feo": SIN_REGLAS}
        return self._html(paginas.get(ruta, "<p>No está</p>"), 200 if ruta in paginas else 404)

    def do_POST(self):
        datos = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        usuario, clave = datos.get("usuario", [""])[0], datos.get("clave", [""])[0]
        self.intentos.append((usuario, clave))
        if CLAVES.get(usuario) == clave:
            return self._ve_a("/", ("Set-Cookie", f"quien={usuario}; Path=/"))
        return self._html("<p>Usuario o clave incorrectos</p>" + ENTRAR)

    def log_message(self, *a):
        pass


class VerPantallaEntra(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        App.en_la_raiz, App.intentos = False, []
        srv = ThreadingHTTPServer(("127.0.0.1", 0), App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.web = f"http://127.0.0.1:{srv.server_port}"
        self.h = Herramientas(self.dir, max_chars=6000, timeout=30)
        self.h.cfg_llm = {"servidor": "http://127.0.0.1:9", "modelo": "x"}
        self.addCleanup(self.h.detener_todos)

    def proyecto(self, readme: str, cuentas: tuple = ()) -> None:
        (self.dir / "README.md").write_text(readme, encoding="utf-8")
        if cuentas:
            con = sqlite3.connect(self.dir / "tienda.db")
            con.execute("create table usuarios (id integer primary key, usuario text, clave text, rol text)")
            con.executemany("insert into usuarios (usuario, clave, rol) values (?, ?, ?)", cuentas)
            con.commit()
            con.close()

    def ver(self, ruta: str) -> str:
        r = self.h.ver_pantalla(self.web + ruta)
        if "VISUAL:" not in r:
            self.skipTest(f"navegador no disponible: {r[:200]}")
        return r

    def test_pide_la_de_inicio_y_ve_el_panel(self):
        self.proyecto("Usuario: admin\nContraseña: admin123\n")
        r = self.ver("/")
        self.assertIn(f"VISUAL: OK en {self.web}/panel", r)
        self.assertIn("entré como «admin»", r)
        self.assertEqual(self.h.vistas, [f"{self.web}/panel (dentro, como «admin»)"])
        self.assertIn(f"VISUAL: OK en {self.web}/ventas", self.ver("/ventas"))  # la sesión sigue
        self.assertEqual(len(App.intentos), 1, App.intentos)

    def test_el_formulario_de_entrar_en_la_propia_pagina_de_inicio(self):
        App.en_la_raiz = True
        self.proyecto("Usuario: admin\nContraseña: admin123\n")
        r = self.ver("/")
        self.assertIn(f"VISUAL: OK en {self.web}/panel", r)
        self.assertIn("entré como «admin»", r)

    def test_sin_una_cuenta_que_entre_dice_que_no_ha_visto_nada(self):
        self.proyecto("Una tienda.\n")
        r = self.ver("/ventas")
        self.assertIn("pantalla de ENTRAR", r)
        self.assertIn("NINGUNA pantalla de dentro", r)
        self.assertNotIn("dentro, como", " ".join(self.h.vistas))

    def test_la_cuenta_del_readme_que_no_entra(self):
        self.proyecto("Usuario: admin\nContraseña: otra999\n")
        r = self.ver("/")
        self.assertIn("«admin»", r)
        self.assertIn("no entró: corrige", r)

    def test_una_pagina_de_otro_rol_se_mira_con_la_cuenta_de_ese_rol(self):
        self.proyecto("| cajero | cajero123 |\n| admin | admin123 |\n\nUsuario: cajero\nContraseña: cajero123\n\nUsuario: admin\n"
                      "Contraseña: admin123\n", (("cajero", "cajero123", "cajero"), ("admin", "admin123", "admin")))
        self.h.entro_web = ("cajero", "cajero")
        (self.dir / ".agente").mkdir(exist_ok=True)
        (self.dir / ".agente" / pantalla.SESION).write_text(
            '{"cookies": [{"name": "quien", "value": "cajero", "domain": "127.0.0.1", "path": "/", "expires": -1, "httpOnly": false, '
            '"secure": false, "sameSite": "Lax"}], "origins": []}', encoding="utf-8")
        r = self.ver("/informes")
        self.assertIn(f"VISUAL: OK en {self.web}/informes", r)
        self.assertIn("Con «cajero» no se abre: entré como «admin»", r)

    def test_si_no_se_abre_con_ninguna_lo_dice(self):
        self.proyecto("Usuario: cajero\nContraseña: cajero123\n", (("cajero", "cajero123", "cajero"),))
        self.ver("/")
        r = self.ver("/informes")
        self.assertIn(f"con «cajero» dentro, llevó a {self.web}/panel", r)
        self.assertIn("no la página pedida", r)

    def test_un_alta_con_contrasena_no_es_la_pantalla_de_entrar(self):
        self.proyecto("Usuario: admin\nContraseña: admin123\n")
        r = self.ver("/registro")
        self.assertIn(f"VISUAL: OK en {self.web}/registro", r)
        self.assertEqual(App.intentos, [])

    def test_sin_formato_rota_o_inexistente_no_es_ok(self):
        self.proyecto("Usuario: admin\nContraseña: admin123\n")
        for ruta, dice in (("/feo", "SIN FORMATO: 4 de sus 4 clases"), ("/roto", "error del servidor (500)"), ("/nada", "no existe en la web (404)")):
            with self.subTest(ruta):
                r = self.ver(ruta)
                self.assertIn(f"VISUAL: PROBLEMAS en {self.web}{ruta}", r)
                self.assertIn(dice, r)

    def test_una_tarea_nueva_olvida_con_quien_entro(self):
        self.proyecto("Usuario: admin\nContraseña: admin123\n")
        self.ver("/")
        self.assertEqual(self.h.entro_web[0], "admin")
        self.h.nueva_tarea()
        self.assertIsNone(self.h.entro_web)


if __name__ == "__main__":
    unittest.main()
