"""m4330: el formulario de «orden nueva» llena su lista de vehículos con JavaScript según el cliente elegido. El recorrido la veía
vacía, no enviaba el formulario, nunca creaba una orden y no veía que el panel caía (500) en cuanto había una."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agente import recorrido_web
from agente.recorrido_web import recorrer

WEB = r'''import json, urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

CLIENTES, VEHICULOS, ORDENES = ["Ana sin coche", "Luis"], [{"id": 7, "cliente": "2", "placa": "A123"}], []


class Web(BaseHTTPRequestHandler):
    def responder(self, estado, cuerpo, cabeceras=(), tipo="text/html"):
        self.send_response(estado)
        for nombre, valor in cabeceras:
            self.send_header(nombre, valor)
        self.send_header("Content-Type", tipo + "; charset=utf-8")
        self.end_headers()
        self.wfile.write(cuerpo.encode("utf-8"))

    def do_GET(self):
        ruta, _, consulta = self.path.partition("?")
        if ruta == "/":
            return self.responder(200, '<a href="/ordenes/nueva">Nueva orden</a> <a href="/clientes/nuevo">Cliente</a> <a href="/panel">Panel</a>')
        if ruta == "/clientes/nuevo":
            return self.responder(200, '<form method="post" action="/clientes"><input name="nombre" required><button>Crear</button></form>')
        if ruta == "/api/vehiculos":
            cliente = urllib.parse.parse_qs(consulta).get("cliente_id", [""])[0]
            return self.responder(200, json.dumps([v for v in VEHICULOS if v["cliente"] == cliente]), tipo="application/json")
        if ruta == "/panel":
            if ORDENES:
                return self.responder(500, "Traceback (most recent call last):\n  File \"app.py\", line 1, in panel\n"
                                           "TypeError: 'Row' object does not support item assignment\n")
            return self.responder(200, "<p>Sin ordenes</p>")
        if ruta == "/ordenes/nueva":
            clientes = "".join(f'<option value="{n}">{c}</option>' for n, c in enumerate(CLIENTES, 1))
            return self.responder(200, f"""<form method="post" action="/ordenes">
<select name="cliente_id" required><option value="">-- Cliente --</option>{clientes}</select>
<select name="vehiculo_id" required><option value="">-- Selecciona primero un cliente --</option></select>
<button>Guardar</button></form><script>
document.querySelector('select[name="cliente_id"]').addEventListener('change', function() {{
  const clienteId = this.value;
  const lista = document.querySelector('select[name="vehiculo_id"]');
  __PIDE__.then(r => r.json()).then(datos => datos.forEach(v => lista.add(new Option(v.placa, v.id))));
}});
</script>""")
        self.responder(404, "no")

    def do_POST(self):
        datos = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        if self.path == "/clientes":
            CLIENTES.extend(["Ana sin coche", "Luis"] if not CLIENTES else [datos["nombre"]])
            return self.responder(302, "", [("Location", "/")])
        if not any(str(v["id"]) == datos.get("vehiculo_id") and v["cliente"] == datos.get("cliente_id") for v in VEHICULOS):
            return self.responder(400, "Ese vehiculo no es de ese cliente")
        ORDENES.append(datos)
        self.responder(302, "", [("Location", "/")])

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 5000), Web).serve_forever()
'''


class ListaQueLlenaElJavaScript(unittest.TestCase):
    def recorrido(self, pide: str, web: str = WEB) -> dict:
        carpeta = Path(tempfile.mkdtemp(prefix="test_lista_js_"))
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        (carpeta / "app.py").write_text(web.replace("__PIDE__", pide.replace("{", "{{").replace("}", "}}")), encoding="utf-8")
        return recorrer(carpeta / "app.py", sys.executable, [])

    def test_pide_la_lista_como_la_pagina_y_ve_el_panel_caido(self):
        for pide in ("fetch('/api/vehiculos?cliente_id=' + clienteId)",
                     "fetch(`/api/vehiculos?cliente_id=${clienteId}`)",
                     "const url = '/api/vehiculos?cliente_id=' + encodeURIComponent(clienteId); fetch(url)"):
            with self.subTest(pide=pide):
                r = self.recorrido(pide)
                self.assertIn("POST /ordenes -> 200", r["enviados"])  # el cliente con coche es el segundo
                self.assertEqual([e["estado"] for e in r["errores"]], [500])
                self.assertEqual(r["cuentas"]["sin_entrar"], [])

    def test_el_formulario_que_esperaba_datos_tiene_sus_propios_envios(self):
        sin_clientes = WEB.replace('CLIENTES, VEHICULOS, ORDENES = ["Ana sin coche", "Luis"],', "CLIENTES, VEHICULOS, ORDENES = [],")
        self.assertNotEqual(sin_clientes, WEB)
        with mock.patch.object(recorrido_web, "MAX_FORMULARIOS", 1):  # el alta del cliente se come el tope
            r = self.recorrido("fetch('/api/vehiculos?cliente_id=' + clienteId)", sin_clientes)
        self.assertIn("POST /ordenes -> 200", r["enviados"])
        self.assertEqual([e["estado"] for e in r["errores"]], [500])

    def test_dos_listas_en_una_pagina_cada_una_recibe_lo_suyo(self):
        # La de servicios no depende del cliente: al llenarla no puede cambiar el cliente ya elegido
        web = WEB.replace('        if ruta == "/panel":', '        if ruta == "/api/servicios":\n'
                          '            return self.responder(200, \'[{"id": 5}]\', tipo="application/json")\n        if ruta == "/panel":')
        web = web.replace('<button>Guardar</button></form><script>', '<select name="servicio_id" required></select>\n'
                          '<button>Guardar</button></form><script>')
        web = web.replace('if not any(str(v["id"])', 'if datos.get("servicio_id") != "5" or not any(str(v["id"])')
        servicios = "fetch('/api/servicios').then(r => r.json()).then(l => llenar('servicio_id', l));\n"
        antes = web.replace("<script>\n", "<script>\n" + servicios)
        despues = web.replace("}});\n</script>", "}});\n" + servicios + "</script>")
        for nombre, pagina in (("servicios primero", antes), ("vehículos primero", despues)):
            with self.subTest(nombre):
                self.assertNotEqual(pagina, web)
                r = self.recorrido("fetch('/api/vehiculos?cliente_id=' + clienteId)", pagina)
                self.assertIn("POST /ordenes -> 200", r["enviados"])
                self.assertEqual([e["estado"] for e in r["errores"]], [500])

    def test_con_varias_peticiones_cada_lista_solo_usa_la_suya(self):
        lista, otra = {"tipo": "select", "name": "vehiculo_id"}, {"tipo": "select", "name": "servicio_id"}

        def pide(codigo: str) -> list[str]:
            return [expresion for _, _, expresion in recorrido_web._peticiones_de(lista, [otra], [codigo])]

        self.assertEqual(pide("const a = document.getElementById('vehiculo_id'), b = document.getElementById('servicio_id');\n"
                              "fetch('/api/catalogo').then(r => r.json()).then(l => pintar(b, l));\n"
                              "fetch('/api/flota').then(r => r.json()).then(l => pintar(a, l));"), ["'/api/flota'"])
        self.assertEqual(pide("const r = await fetch('/api/clientes/' + id + '/vehiculos'); const s = await fetch('/api/catalogo');\n"
                              "llenar('vehiculo_id', await r.json()); llenar('servicio_id', await s.json());"),
                         ["'/api/clientes/' + id + '/vehiculos'"])
        sin_saber = "fetch('/api/uno').then(pintar); fetch('/api/dos').then(pintar2); // vehiculo_id, servicio_id"
        self.assertEqual(pide(sin_saber), [])
        self.assertEqual(pide("fetch('/api/uno').then(pintar); // vehiculo_id"), ["'/api/uno'"])  # la única: es la suya

    def test_si_no_sabe_que_pide_lo_dice_como_sin_probar(self):
        r = self.recorrido("pedirVehiculos(clienteId)")
        self.assertEqual(r["errores"], [])
        self.assertIn("vehiculo_id", " ".join(r["cuentas"]["sin_entrar"]))


if __name__ == "__main__":
    unittest.main()
