"""web_leer abre con el navegador instalado las páginas que se escriben con JavaScript (la descarga simple llega vacía),
sin dejar que la página llegue a este equipo ni a la red de casa."""
import http.server
import socket
import socketserver
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import web_js
from agente.herramientas import Herramientas

CASCARA = '<html><head><title>App</title></head><body><div id="r"></div><script src="/app.js"></script></body></html>'
PINTADA = ("<html><body><h1>Precios</h1><p>" + "lista de precios " * 30 + '</p><a href="/detalle">ver</a></body></html>')


class WebLeerPinta(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.h = Herramientas(self.t.name)
        self.pagina = CASCARA
        self.h._descargar = lambda url, datos=None, **kw: (self.pagina, "text/html")

    def tearDown(self):
        self.t.cleanup()

    def leer(self, url="https://a.org/", pintada=PINTADA):
        with mock.patch.object(web_js, "abrir", return_value=pintada) as abrir:
            return self.h.web_leer(url), abrir

    def test_la_vacia_se_pinta(self):
        r, abrir = self.leer()
        abrir.assert_called_once_with("https://a.org/")
        self.assertIn("lista de precios", r)
        self.assertNotIn(web_js.SIN_PINTAR, r)
        self.assertIn("https://a.org/detalle", self.h.enlaces_web)

    def test_si_no_se_puede_pintar_lo_dice(self):
        r, _ = self.leer(pintada="")
        self.assertIn("App", r)
        self.assertIn(web_js.SIN_PINTAR, r)

    def test_si_pintada_no_trae_mas_queda_la_descargada(self):
        r, _ = self.leer(pintada="<html><body></body></html>")
        self.assertIn("App", r)
        self.assertNotIn(web_js.SIN_PINTAR, r)

    def test_con_texto_o_sin_script_no_abre(self):
        for pagina in (PINTADA + "<script></script>", "<html><body><p>hola</p></body></html>"):
            self.pagina = pagina
            self.leer()[1].assert_not_called()

    def test_la_propia_no_se_abre(self):
        self.leer("http://localhost:5000/")[1].assert_not_called()


class SoloInternet(unittest.TestCase):
    def test_direcciones(self):
        for ip in ("127.0.0.1", "::1", "0.0.0.0", "10.0.0.1", "192.168.1.1", "172.16.0.1", "169.254.169.254",
                   "100.64.0.1", "::ffff:127.0.0.1", "fe80::1%3", "fd00::1", "224.0.0.1"):
            self.assertFalse(web_js.permitida(ip), ip)
        for ip in ("93.184.215.14", "2606:4700:4700::1111"):
            self.assertTrue(web_js.permitida(ip), ip)


JS = """const r = document.getElementById('r');
r.innerText = 'pintado por javascript '.repeat(30);
const B = 'http://127.0.0.1:%d';
fetch(B + '/fetch', {mode: 'no-cors', method: 'POST', body: 'x'}).catch(() => {});
fetch('/salto').catch(() => {});
new Image().src = B + '/img';
new Image().src = 'http://localhost:%d/nombre';
new WebSocket('ws://127.0.0.1:%d/ws');
"""


class ConNavegador(unittest.TestCase):
    """Un sitio en el puerto A, que el filtro deja pasar solo aquí, y un programa local en el puerto B que nadie debe tocar."""

    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright

            from agente.verificacion import canal_navegador
            with sync_playwright() as p:
                nav = canal_navegador(p, chromium_sandbox=True)
                if nav is None:
                    raise unittest.SkipTest("sin navegador instalado")
                nav.close()
        except ImportError as e:
            raise unittest.SkipTest(f"sin Playwright: {e}")

        tocado = cls.tocado = []

        class Privado(socketserver.BaseRequestHandler):
            def handle(self):
                tocado.append(self.request.recv(200))
                self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")

        cls.b = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Privado)
        puerto_b = cls.b.server_address[1]

        class Sitio(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path in ("/salto", "/redirige"):
                    self.send_response(302)
                    self.send_header("Location", f"http://127.0.0.1:{puerto_b}{self.path}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.path == "/app.js":
                    tipo, cuerpo = "text/javascript", JS % (puerto_b, puerto_b, puerto_b)
                elif self.path == "/colgada":
                    tipo, cuerpo = "text/html", "<p>hola</p><script>setTimeout(() => { for (;;) {} }, 50)</script>"
                else:
                    tipo, cuerpo = "text/html", CASCARA
                datos = cuerpo.encode()
                self.send_response(200)
                self.send_header("Content-Type", tipo)
                self.send_header("Content-Length", str(len(datos)))
                self.end_headers()
                self.wfile.write(datos)

            def log_message(self, *a):
                pass

        cls.a = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Sitio)
        cls.sitio = f"http://127.0.0.1:{cls.a.server_address[1]}"
        for s in (cls.a, cls.b):
            s.daemon_threads = True
            threading.Thread(target=s.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.a, cls.b):
            s.shutdown()
            s.server_close()

    def setUp(self):
        self.tocado.clear()

    def abrir(self, ruta, todo=False):
        real, puerto_a = web_js._conectar, self.a.server_address[1]

        def conectar(host, puerto):
            if todo or puerto == puerto_a:
                return socket.create_connection((host, puerto), timeout=10)
            return real(host, puerto)

        with mock.patch.object(web_js, "_conectar", conectar):
            return web_js.abrir(self.sitio + ruta)

    def test_pinta_sin_tocar_el_equipo(self):
        self.assertIn("pintado por javascript", self.abrir("/"))
        self.assertEqual([], self.tocado)

    def test_control_sin_filtro_si_llegaria(self):
        self.abrir("/", todo=True)
        self.assertGreaterEqual(len(self.tocado), 4, self.tocado)

    def test_la_pagina_entera_redirigida_al_equipo_no_pasa(self):
        self.assertEqual("", self.abrir("/redirige"))
        self.assertEqual([], self.tocado)

    def test_una_pagina_colgada_no_detiene_el_motor(self):
        inicio = time.monotonic()
        self.abrir("/colgada")
        self.assertLess(time.monotonic() - inicio, 40)


if __name__ == "__main__":
    unittest.main()
