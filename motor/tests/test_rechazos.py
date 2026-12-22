"""Botones y formularios rechazados (agente/rechazos.py). m4325: «Ajustar» era un enlace a una ruta que solo acepta POST (405) y la caja, un
formulario normal contra una ruta que lee request.get_json() (415): verificar decía 0 errores porque eso quedaba en «raros»."""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import rechazos, recorrido_web

# Flask no está en el entorno del motor: las pruebas con una web de verdad usan un Python que lo tenga (si no hay, se saltan).
PY_FLASK = os.environ.get("AURA_PRUEBA_PY_FLASK") or (sys.executable if importlib.util.find_spec("flask") else None)
CONECTADO = hasattr(recorrido_web, "rechazos")

WERKZEUG = "<!doctype html>\n<title>400 Bad Request</title>\n<h1>Bad Request</h1>\n<p>%s</p>\n"
BOTON = {"tipo": "submit", "name": "", "value": ""}


def formulario(atributos=None, campos=()):
    return {"accion": "/x", "metodo": "post", "atributos": atributos or {}, "campos": [*campos, dict(BOTON)]}


class QuePaso(unittest.TestCase):
    def test_lo_que_sufre_el_usuario(self):
        self.assertEqual(rechazos.que_paso(415, "<h1>Unsupported Media Type</h1>"), "415")
        self.assertEqual(rechazos.que_paso(400, WERKZEUG % rechazos.POR_DEFECTO), "400")
        self.assertEqual(rechazos.que_paso(400, WERKZEUG % "The CSRF token is missing."), "400")
        self.assertEqual(rechazos.que_paso(200, '{"success": false, "message": "x"}'), "json")
        self.assertEqual(rechazos.que_paso(400, '{"error": "ID de local inválido"}'), "json")
        self.assertEqual(rechazos.que_paso(422, '{"detail": [{"type": "missing", "loc": ["body", "nombre"]}]}'), "json")

    def test_un_rechazo_de_validacion_o_de_permisos_no(self):
        for estado, texto in ((400, "<html><body><p class=error>El nombre ya existe</p><form></form></body></html>"),
                              (422, "<html><body>La cantidad no vale</body></html>"),
                              (400, WERKZEUG % "Falta el nombre"),  # abort(400, "Falta el nombre")
                              (401, '{"error": "no"}'), (403, '{"error": "sin permiso"}'), (404, '{"error": "no está"}'),
                              (405, ""), (500, '{"error": "x"}'), (200, "<p>guardado</p>"), (200, '{"ok": true, "id": 1}'),
                              (200, '[{"error": null}]'), (422, '{"detail": "Precio negativo"}'), (200, "{no es json")):
            self.assertIsNone(rechazos.que_paso(estado, texto), (estado, texto[:60]))


class JavaScript(unittest.TestCase):
    def dudoso(self, motivo, form, codigo="", texto="<form></form>", nombres=()):
        return rechazos.puede_ser_de_javascript(motivo, form, "http://127.0.0.1:1/x", texto, codigo, list(nombres))

    def test_formulario_corriente(self):
        self.assertFalse(self.dudoso("415", formulario()))
        self.assertFalse(self.dudoso("json", formulario({"id": "alta"}), codigo="document.getElementById('otro').focus()"))
        # un script que solo rellena un total no cambia la codificación: el 415 sigue siendo seguro
        self.assertFalse(self.dudoso("415", formulario({"id": "alta"}), codigo="document.getElementById('alta').reset()"))

    def test_lo_toma_el_javascript(self):
        enviar = "f.addEventListener('submit', e => { e.preventDefault(); fetch('/x', {method: 'POST'}) })"
        for form, codigo in ((formulario({"id": "alta"}), "const f = document.getElementById('alta');" + enviar),
                             (formulario({"class": "row ajax"}), "document.querySelectorAll('.ajax').forEach(f => {" + enviar + "})"),
                             (formulario(), "document.querySelectorAll('form').forEach(f => {" + enviar + "})"),
                             (formulario(), "document.addEventListener('submit', e => e.preventDefault())"),
                             (formulario({"id": "alta"}), "$('#alta').on('submit', function () { return false })"),
                             (formulario({"onsubmit": "return enviar(this)"}), ""),
                             (formulario({"@submit.prevent": "guardar"}), ""),
                             (formulario({"hx-post": "/x"}), ""),
                             (formulario({"target": "marco_oculto"}), ""),
                             (formulario({"data-remote": "true"}), "")):
            self.assertTrue(self.dudoso("415", form, codigo=codigo), (form, codigo))

    def test_lo_toma_un_boton_sin_nombrarlo(self):
        pulsar = ".addEventListener('click', e => { e.preventDefault(); fetch('/x', {method: 'POST'}) })"
        for codigo in ('document.querySelector(\'button[type="submit"]\')' + pulsar, "document.querySelector('#panel button')" + pulsar,
                       "document.querySelector('.caja [type=submit]')" + pulsar,
                       "$(document).on('click', 'button.guardar', function (e) { e.preventDefault(); $.post('/x') })"):
            self.assertTrue(self.dudoso("415", formulario(), codigo=codigo), codigo)
        # ni una clase «.button» ni un botón creado son seleccionar los botones de la página
        for codigo in ("document.querySelector('.button-bar')" + pulsar.replace("/x", "/otro"), "const b = document.createElement('button'); e.preventDefault()"):
            self.assertFalse(self.dudoso("415", formulario(), codigo=codigo), codigo)

    def test_no_se_sabe_como_se_envia(self):
        sin_boton = {"accion": "/x", "metodo": "post", "atributos": {}, "campos": []}
        self.assertTrue(self.dudoso("415", sin_boton))
        self.assertTrue(self.dudoso("415", formulario(), codigo=None))
        self.assertTrue(self.dudoso("415", formulario(), texto="<template><form></form></template>"))
        self.assertTrue(self.dudoso("415", formulario({"id": "a"}), texto='<form id="a"></form><button form="a">Ir</button>'))
        accion = formulario()
        accion["campos"][0]["name"] = "accion"  # request.form["accion"] falla solo porque el recorrido no manda el botón
        self.assertTrue(self.dudoso("400", accion))
        self.assertFalse(self.dudoso("400", accion, nombres=["accion"]))

    def test_campos_que_pone_un_script(self):
        codigo = "const i = document.createElement('input'); i.name = 'lineas'; caja.appendChild(i)"
        self.assertTrue(self.dudoso("400", formulario(), codigo=codigo))
        self.assertFalse(self.dudoso("415", formulario(), codigo=codigo))  # poner campos no cambia la codificación

    def test_codigo_de_la_pagina(self):
        base = "http://127.0.0.1:1/"
        html = ('<script src="https://cdn.example/jquery.js"></script><script src="/static/js/bootstrap.min.js"></script>'
                '<script src="/static/app.js"></script><script>var a = 1</script><script type="application/json">{"a":1}</script>')
        leidos = {base + "static/app.js": "var b = 2"}
        codigo = rechazos.codigo_de(html, base + "x", base, leidos)
        self.assertIn("var a = 1", codigo)
        self.assertIn("var b = 2", codigo)
        self.assertNotIn('{"a":1}', codigo)
        self.assertIsNone(rechazos.codigo_de(html, base + "x", base, {}))  # un script propio sin leer
        self.assertIsNone(rechazos.codigo_de('<script type="module">x()</script>', base, base, {}))
        self.assertIsNone(rechazos.codigo_de('<script>import x from "./y.js"</script>', base, base, {}))

    def test_enlace(self):
        anclas = [{"href": "/a", "class": "btn borrar"}]
        self.assertTrue(rechazos.enlace_suelto(anclas, "/a", "document.querySelector('.menu').classList.add('x')"))
        for codigo in ("document.querySelectorAll('.borrar').forEach(x => x.onclick = () => false)",
                       "document.addEventListener('click', e => e.target.closest('a'))", None):
            self.assertFalse(rechazos.enlace_suelto(anclas, "/a", codigo), codigo)
        for atributo in ("data-bs-toggle", "onclick", "hx-delete", "data-method"):
            self.assertFalse(rechazos.enlace_suelto([{"href": "/a", atributo: "x"}], "/a", ""), atributo)
        self.assertFalse(rechazos.enlace_suelto(anclas, "/que-solo-sale-en-el-js", ""))

    def test_lo_escucha_algo_que_lo_envuelve(self):
        pagina = '<div id="lista"><form method="post" class="f"><button>Ir</button></form></div><ul class="menu"><li><a href="/a">A</a></li></ul>'
        form = formulario({"method": "post", "class": "f"})
        enviar = "addEventListener('submit', e => { e.preventDefault(); fetch(e.target.action) })"
        for codigo in ("document.getElementById('lista')." + enviar, "document.querySelector('#lista').onsubmit = e => { e.preventDefault() }",
                       "$('#lista').submit(function () { return false })"):
            self.assertTrue(self.dudoso("415", form, codigo=codigo, texto=pagina), codigo)
        self.assertFalse(self.dudoso("415", form, codigo="document.getElementById('otro')." + enviar, texto=pagina))
        por_variable = "this.zona = document.getElementById('lista');\nthis.zona.onsubmit = e => { e.preventDefault() }"
        self.assertTrue(self.dudoso("415", form, codigo=por_variable, texto=pagina))
        solo_la_nombra = "document.querySelector('#lista').prepend(aviso); document.getElementById('otro')." + enviar
        self.assertFalse(self.dudoso("415", form, codigo=solo_la_nombra, texto=pagina))
        pulsar = "addEventListener('click', e => { e.preventDefault(); fetch(x) })"
        for codigo in ("document.querySelector('.menu')." + pulsar, "document.querySelector('ul')." + pulsar):
            self.assertFalse(rechazos.enlace_suelto([{"href": "/a"}], "/a", codigo, pagina), codigo)
        self.assertTrue(rechazos.enlace_suelto([{"href": "/a"}], "/a", "document.querySelector('.otra')." + pulsar, pagina))

    def test_enlaces_tratados_sin_nombrarlos(self):
        for codigo in ("document.addEventListener('click', e => { if (e.target.tagName.toLowerCase() !== 'a') return })",
                       "$(document).on('click', 'a', function () {})", "$.post($(this).attr('href'))", "fetch(e.target.pathname)"):
            self.assertFalse(rechazos.enlace_suelto([{"href": "/a"}], "/a", codigo), codigo)
        self.assertTrue(rechazos.enlace_suelto([{"href": "/a"}], "/a", "$('#otro').attr('href', '/b')"))

    def test_un_script_propio_no_es_libreria_por_su_nombre(self):
        base = "http://127.0.0.1:1/"
        propios = ["static/app.min.js", "static/momentos.js", "static/js/charts.js"]
        ajenos = ["static/js/bootstrap.bundle.min.js", "static/jquery-3.7.1.min.js", "static/chart.umd.min.js", "static/select2.min.js",
                  "static/vendor/x.js"]
        leidos = {base + r: f"var s{i}_ = 1" for i, r in enumerate(propios + ajenos)}
        codigo = rechazos.codigo_de("".join(f'<script src="/{r}"></script>' for r in propios + ajenos), base, base, leidos)
        self.assertEqual([i for i in range(len(leidos)) if f"s{i}_" in codigo], [0, 1, 2])

    def rechazo(self, campo, valor, estado=400, texto=WERKZEUG % rechazos.POR_DEFECTO):
        r = SimpleNamespace(salida="", base="http://127.0.0.1:1/", js_leidos={})
        return rechazos.de_formulario(r, "enviar", "/", r.base, r.base + "x", formulario(campos=[campo]), [(campo["name"], valor)],
                                      SimpleNamespace(texto="<form></form>"), estado, texto)

    def test_lo_que_el_navegador_no_dejaria_enviar(self):
        for extra, valor in (({"pattern": "[0-9]{10}"}, "600000000"), ({"minlength": "8"}, "Prueba"), ({"maxlength": "4"}, "Prueba"),
                             ({"tipo": "date", "max": "2000-01-01"}, "2026-01-01")):
            self.assertIsNone(self.rechazo({"tipo": "text", "name": "t", **extra}, valor), extra)
        self.assertIsNotNone(self.rechazo({"tipo": "tel", "name": "t", "pattern": "[0-9]{9}"}, "600000000"))

    def test_fastapi_que_espera_json_donde_llega_un_formulario(self):
        cuerpo = '{"detail":[{"type":"model_attributes_type","loc":["body"],"msg":"Input should be a valid dictionary","input":"a=1"}]}'
        self.assertEqual(rechazos.que_paso(422, cuerpo), "415")
        self.assertIsNone(rechazos.que_paso(422, '{"detail":[{"type":"float_parsing","loc":["body","precio"]}]}'))
        self.assertIn("Form(...)", self.rechazo({"tipo": "text", "name": "t"}, "Prueba", 422, cuerpo)["pista"])

    def test_el_mismo_boton_en_varias_filas_una_vez(self):
        errores = []
        for i in (1, 2):
            rechazos.apuntar_enlace(errores, "/ajustar?id", f"/ajustar?id={i}", "Ajustar", "/lista")
        self.assertEqual([e["estado"] for e in errores], [405])


MALA = r'''from flask import Flask, jsonify, render_template_string, request

app = Flask(__name__)
INICIO = """<a href="/ajustar?id=1">Ajustar</a> <a href="/ajustar?id=2">Ajustar</a>
<form method="post" action="/abrir"><input type="number" name="monto" required><button type="submit">Abrir caja</button></form>
<form method="post" action="/cerrar"><input type="number" name="contado" required><button type="submit">Cerrar caja</button></form>
<form method="post" action="/mermar"><input type="number" name="cantidad" required><button type="submit">Mermar</button></form>"""


@app.route("/")
def inicio():
    return render_template_string(INICIO)


@app.route("/ajustar", methods=["POST"])
def ajustar():
    return "ok"


@app.route("/abrir", methods=["POST"])
def abrir():
    return str(request.get_json()["monto"])


@app.route("/cerrar", methods=["POST"])
def cerrar():
    return jsonify({"error": "Falta el local"}), 400


@app.route("/mermar", methods=["POST"])
def mermar():
    return request.form["motivo"]


app.run(port=5000)
'''

BUENA = r'''from flask import Flask, abort, jsonify, redirect, render_template_string, request

app = Flask(__name__)
INICIO = """<a href="/ajustar" data-bs-toggle="modal">Ajustar</a> <a href="/quitar" class="quitar">Quitar</a> <a href="/admin">Admin</a>
<form method="post" action="/alta"><input name="nombre" required><button type="submit">Alta</button></form>
<form method="post" action="/precio"><input type="number" name="precio" required><button type="submit">Precio</button></form>
<form method="post" action="/corto"><input name="codigo" required><button type="submit">Código</button></form>
<form method="post" action="/api/venta" id="venta"><input type="number" name="total" required><button type="submit">Vender</button></form>
<form method="post" action="/privado"><input name="dato" required><button type="submit">Privado</button></form>
<script src="/static/app.js"></script>"""


@app.route("/")
def inicio():
    return render_template_string(INICIO)


@app.route("/alta", methods=["POST"])
def alta():
    return render_template_string("<p class=error>Ese nombre ya existe</p>" + INICIO), 400


@app.route("/precio", methods=["POST"])
def precio():
    return render_template_string("<p class=error>El precio no vale</p>"), 422


@app.route("/corto", methods=["POST"])
def corto():
    abort(400, "El código debe tener 13 dígitos")


@app.route("/api/venta", methods=["POST"])
def venta():
    return jsonify(total=request.get_json()["total"])


@app.route("/privado", methods=["POST"])
def privado():
    return jsonify(error="Solo el administrador"), 403


@app.route("/admin")
def admin():
    abort(403)


@app.route("/ajustar", methods=["POST"])
@app.route("/quitar", methods=["POST"])
def ajustar():
    return redirect("/")


app.run(port=5000)
'''

APP_JS = r'''document.getElementById('venta').addEventListener('submit', function (e) {
  e.preventDefault();
  fetch('/api/venta', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({total: 1})});
});
document.querySelectorAll('.quitar').forEach(a => a.addEventListener('click', e => { e.preventDefault(); fetch(a.href, {method: 'POST'}); }));
'''


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
@unittest.skipUnless(CONECTADO, "el recorrido aún no usa agente/rechazos.py")
class ConLaWeb(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_rechazos_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def recorrer(self, app):
        (self.dir / "app.py").write_text(app, encoding="utf-8")
        (self.dir / "static").mkdir(exist_ok=True)
        (self.dir / "static" / "app.js").write_text(APP_JS, encoding="utf-8")
        return recorrido_web.recorrer(self.dir / "app.py", PY_FLASK, [])

    def test_enlace_405_y_formularios_rechazados(self):
        errores = self.recorrer(MALA)["errores"]
        self.assertEqual(sorted(e["estado"] for e in errores), [400, 400, 405, 415], errores)
        self.assertTrue(all(e["pista"] and e["traza"] == "" for e in errores))

    def test_una_web_que_rechaza_bien_no_tiene_errores(self):
        r = self.recorrer(BUENA)
        self.assertEqual(r["errores"], [])
        self.assertGreaterEqual(r["formularios"], 5)

    def test_el_mensaje_de_verificar(self):
        from agente import verificacion

        (self.dir / "app.py").write_text(MALA, encoding="utf-8")
        inf = verificacion.Informe()
        verificacion.probar_web(self.dir, self.dir / "app.py", PY_FLASK, inf)
        dicho = "\n".join(inf.errores)
        self.assertIn("al pulsar el enlace «Ajustar» de / (/ajustar?id=", dicho)
        self.assertIn("la web responde 415: la ruta lee JSON", dicho)
        self.assertIn("en la pantalla queda el JSON de error", dicho)
        self.assertIn("Falta el local", dicho)


if __name__ == "__main__":
    unittest.main()
