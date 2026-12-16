"""Una web que, tras el primer acceso, obliga a cambiar la contraseña (3 campos de contraseña y el menú de la app) NO tiene la pantalla de
entrar a la vista: m4302 dio «después de entrar como admin, la pantalla de entrar sigue a la vista» en una web correcta y el modelo
gastó media hora en arreglar nada. La prueba no cambia la contraseña, así que lo de dentro queda sin recorrer: se dice NO CONCLUYENTE."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_recorrido_sin_autorizacion import Base

WEB = r'''from http.server import BaseHTTPRequestHandler, HTTPServer

DESPUES = "__DESPUES__"  # "cambio": pide cambiar la contraseña · "login": deja el login a la vista con la app debajo
MENU = '<nav><a href="/a">Clientes</a><a href="/b">Ordenes</a><a href="/c">Reportes</a></nav>'
LOGIN = ('<input id="u" type="text"><input id="p" type="password"><button onclick="entrar()">Entrar</button>'
         '<script>function entrar(){fetch("/login",{method:"POST",body:"u="+u.value+"&p="+p.value}).then(r=>r.text())'
         '.then(t=>{document.body.innerHTML=t})}</script>')
CAMBIO = ('<form method="post" action="/cambiar"><input type="password" name="actual"><input type="password" name="nueva">'
          '<input type="password" name="otra"><button>Cambiar</button></form>')


class Web(BaseHTTPRequestHandler):
    def responder(self, cuerpo):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(("<html><body>" + cuerpo + "</body></html>").encode())

    def do_GET(self):
        self.responder(LOGIN if self.path in ("/", "/login") else "<h1>Pagina</h1>" + MENU)

    def do_POST(self):
        largo = int(self.headers.get("Content-Length") or 0)
        datos = self.rfile.read(largo).decode()
        if self.path == "/login" and "p=pan123" in datos:
            return self.responder(MENU + (CAMBIO if DESPUES == "cambio" else LOGIN))
        self.responder(LOGIN)


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 5000), Web).serve_forever()
'''


class CambioDeClave(Base):
    def recorrer(self, despues: str) -> dict:
        return self.navegador(WEB, DESPUES=despues, accesos=(("admin", "pan123"),))

    def test_la_pantalla_de_cambiar_contrasena_no_es_la_de_entrar(self):
        nav = self.recorrer("cambio")
        self.assertEqual(nav["usuario"], "admin")
        self.assertFalse(nav["clave_a_la_vista"])
        self.assertTrue(nav["cambio_clave"])

    def test_el_login_a_la_vista_con_la_app_debajo_sigue_dando_el_error(self):
        nav = self.recorrer("login")
        self.assertTrue(nav["clave_a_la_vista"])
        self.assertFalse(nav["cambio_clave"])


if __name__ == "__main__":
    unittest.main()
