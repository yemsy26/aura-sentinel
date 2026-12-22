"""Los formularios que funcionan con datos buenos, con datos flojos (m4312): un encargo sin productos o con letras en la cantidad
daba error 500, y el cierre de caja fallaba justo cuando cuadraba. La web de estas pruebas es de http.server."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente.recorrido_web import recorrer

WEB = r'''import re
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

MODO = Path(__file__).with_name("modo.txt").read_text()
ENVIOS = Path(__file__).with_name("envios.txt")
BLOQUEO = []
PAGINAS = {
    "/": '<a href="/pedidos">Pedidos</a> <a href="/cierres">Cierres</a> <a href="/notas">Notas</a> <a href="/citas">Citas</a>',
    "/pedidos": '<form method="post" action="/pedidos"><input name="cliente" required><input name="cantidad" required>'
                '<input name="nota"><button>Guardar</button></form>',
    "/cierres": '<form method="post" action="/cierres"><input type="number" name="efectivo" required value="10" step="0.01">'
                '<input type="number" name="tarjeta" required value="6.65" step="0.01"><input type="number" name="contado_en_caja" required step="0.01">'
                '<button>Cerrar</button></form>',
    "/citas": '<form method="post" action="/citas"><select name="cliente"' + (" required" if "obligatorio" in MODO else "") + '>'
              '<option value="">-- Selecciona --</option><option value="3">Ana</option></select>'
              '<select name="tipo"><option value="corte">Corte</option></select><button>Reservar</button></form>',
    "/notas": '<form method="post" action="/notas"><input name="texto" required><button>Anotar</button></form>',
}


def pedidos(d):
    if "letras" in MODO:
        int(d["cantidad"])
    elif not d["cantidad"].isdigit():
        return "<p>La cantidad va en cifras</p>"
    if "vacio" in MODO and not d.get("nota"):
        raise ValueError("nota vacía")
    return "<p>Pedido guardado</p>"


def cierres(d):
    esperado = float(d["efectivo"] or 0) + float(d["tarjeta"] or 0)
    if abs(float(d["contado_en_caja"] or 0) - esperado) > 0.01:
        return f"<p>No cuadra: se esperaba {esperado:.2f}</p>"
    if "cierre" in MODO:
        if "bloquea" in MODO:
            BLOQUEO.append(1)
        raise TypeError("el cierre que cuadra")
    return "<p>Caja cerrada</p>"


def citas(d):
    if not d["cliente"] and "elegir" not in MODO:
        return "<p>Falta el cliente</p>"
    int(d["cliente"])
    return "<p>Cita guardada</p>"


def notas(d):
    return "<p>Nota guardada</p>" + ('<p>Selecciona una sucursal para continuar</p>' if "sucursal" in MODO else "")


class Web(BaseHTTPRequestHandler):
    def responder(self, estado, cuerpo):
        self.send_response(estado)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(cuerpo.encode())

    def do_GET(self):
        self.responder(200 if self.path in PAGINAS else 404, PAGINAS.get(self.path, "no"))

    def do_POST(self):
        cuerpo = self.rfile.read(int(self.headers["Content-Length"])).decode()
        with open(ENVIOS, "a", encoding="utf-8") as f:
            f.write(self.path + "?" + cuerpo + "\n")
        try:
            if BLOQUEO:
                raise RuntimeError("sqlite3.OperationalError: database is locked")
            d = dict(urllib.parse.parse_qsl(cuerpo, keep_blank_values=True))
            self.responder(200, {"/pedidos": pedidos, "/cierres": cierres, "/notas": notas, "/citas": citas}[self.path](d))
        except Exception:
            traceback.print_exc()
            self.responder(500, "error")


HTTPServer(("127.0.0.1", 5000), Web).serve_forever()
'''


class TestDatosMalos(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp(prefix="test_malos_"))
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)
        (self.raiz / "app.py").write_text(WEB, encoding="utf-8")

    def recorre(self, modo: str = "") -> dict:
        (self.raiz / "modo.txt").write_text(modo)
        return recorrer(self.raiz / "app.py", sys.executable, [])

    def envios(self) -> str:
        return (self.raiz / "envios.txt").read_text(encoding="utf-8")

    def test_una_web_que_aguanta_no_tiene_errores(self):
        r = self.recorre()
        self.assertEqual((r["errores"], r["malos"], r["imposibles"]), ([], [], []))
        self.assertIn("cantidad=abc", self.envios())  # se ha probado de verdad
        self.assertIn("/citas?cliente=&tipo=corte", self.envios())
        self.assertNotIn("tipo=\n", self.envios())  # ese desplegable no deja no elegir nada

    def test_letras_donde_va_un_numero(self):
        r = self.recorre("letras")
        self.assertEqual(r["errores"], [])
        (malo,) = r["malos"]
        self.assertIn("con letras en cantidad", malo["que"])
        self.assertIn("ValueError", malo["traza"])
        self.assertFalse(malo["bloquea"])

    def test_lo_que_no_es_obligatorio_vacio(self):
        (malo,) = self.recorre("vacio")["malos"]
        self.assertIn("rellenando solo lo obligatorio", malo["que"])
        self.assertEqual(malo["estado"], 500)

    def test_una_lista_sin_elegir(self):
        (malo,) = self.recorre("elegir")["malos"]
        self.assertIn("formulario de /citas", malo["que"])
        self.assertIn("sin elegir nada en cliente", malo["que"])
        self.assertIn("invalid literal for int()", malo["traza"])
        self.assertFalse(malo["forzado"])

    def test_si_es_obligatoria_se_distingue_porque_la_pantalla_lo_impide(self):
        (malo,) = self.recorre("elegir obligatorio")["malos"]
        self.assertIn("sin elegir nada en cliente", malo["que"])
        self.assertTrue(malo["forzado"])

    def test_el_cierre_que_cuadra(self):
        (malo,) = self.recorre("cierre")["malos"]
        self.assertIn("con el total que cuadra (contado_en_caja=16.65)", malo["que"])
        self.assertIn("el cierre que cuadra", malo["traza"])

    def test_el_error_deja_la_base_bloqueada(self):
        (malo,) = self.recorre("cierre bloquea")["malos"]
        self.assertIn("el cierre que cuadra", malo["traza"])
        self.assertTrue(malo["bloquea"])

    def test_pide_elegir_algo_que_la_pantalla_no_ofrece(self):
        (falta,) = self.recorre("sucursal")["imposibles"]
        self.assertEqual(falta["ruta"], "/notas")
        self.assertIn("Selecciona una sucursal", falta["pide"])


if __name__ == "__main__":
    unittest.main()
