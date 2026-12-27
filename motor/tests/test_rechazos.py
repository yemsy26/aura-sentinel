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
from typing import ClassVar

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

    def test_preguntar_antes_de_enviar_no_es_enviarlo_un_script(self):
        # m4334: onclick="return confirm('…')" dejaba el botón sin juzgar
        for pregunta in ("return confirm('¿Marcar como entregada?')", 'return confirm("¿Seguro?");', "return window.confirm(`¿Borrar?`)"):
            self.assertFalse(self.dudoso("415", formulario({"onsubmit": pregunta})), pregunta)
            boton = formulario()
            boton["campos"][-1]["onclick"] = pregunta
            self.assertFalse(self.dudoso("415", boton), pregunta)
        for otro in ("return confirm(mensaje(this))", "return confirm('x') && enviar()", "enviar(); return confirm('x')", "return enviar('x')"):
            self.assertTrue(self.dudoso("415", formulario({"onsubmit": otro})), otro)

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


class FaltaUnDato(unittest.TestCase):
    ALTA = '<form method="post"><input name="nombre"></form>'
    TEXTO: ClassVar = {"tipo": "text", "name": "nombre"}

    @staticmethod
    def web(abrir, enviar):
        """Un recorrido de mentira: abrir es lo que da un GET; enviar, lo que da repetir el envío."""
        return SimpleNamespace(salida="", base="http://127.0.0.1:1/", js_leidos={},
                               pedir=lambda ruta, datos=None, *a, **k: (200, ruta, abrir if datos is None else enviar))

    def aviso(self, dicho, campo=TEXTO, valor="Prueba", pagina=ALTA, despues=None, etiqueta='<p class="aviso error" role="alert">%s</p>',
              al_repetir=None):
        respuesta = etiqueta % dicho + self.ALTA
        r = self.web(despues if despues is not None else pagina, respuesta if al_repetir is None else al_repetir)
        malo = rechazos.de_formulario(r, "enviar", "/", r.base, r.base + "x", formulario(campos=[campo]), [(campo["name"], valor)],
                                      SimpleNamespace(texto=pagina), 200, respuesta, r.base + "x")
        return malo

    def test_la_ruta_pide_algo_que_la_pantalla_no_envia(self):
        for dicho in ("Falta puesto.", "Falta el nombre", "Faltan datos", "Elige un vehículo.", "Selecciona el proveedor",
                      "El motivo es obligatorio.", "Los campos teléfono y puesto son requeridos", "Completa todos los campos",
                      "Missing role", "Position is required", "Error: Falta stock máximo.", "Atenci&oacute;n: falta la descripci&oacute;n"):
            malo = self.aviso(dicho)
            self.assertIsNotNone(malo, dicho)
            self.assertIn("la web no guarda nada y contesta", malo["pista"])
        self.assertIn("«Falta puesto.»", self.aviso("Falta puesto.")["pista"])
        self.assertIsNotNone(self.aviso("Falta puesto", etiqueta='<div class="alert alert-danger"><strong>%s</strong></div>'))

    def test_los_demas_rechazos_no(self):
        for dicho in ("Ya existe un empleado con ese nombre", "No hay stock suficiente", "Falta abrir la caja", "Faltan 3 unidades",
                      "Falta dinero en caja", "Elige una contraseña más larga", "Elige otro nombre", "Elige un vehículo de ese cliente",
                      "Elige una hora disponible", "La fecha de entrega es obligatorio que sea posterior", "Empleado guardado",
                      "No falta nada por aquí"):
            self.assertIsNone(self.aviso(dicho), dicho)

    def test_lo_que_no_es_un_aviso_de_este_envio(self):
        ya = '<p class="aviso">Falta puesto</p>' + self.ALTA
        self.assertIsNone(self.aviso("Falta puesto", pagina=ya))  # ya estaba antes de enviar
        self.assertIsNone(self.aviso("Falta puesto", despues=ya))  # un texto fijo de la página a la que lleva
        self.assertIsNone(self.aviso("Falta puesto", valor=""))  # fue vacío
        self.assertIsNone(self.aviso("Falta el pago", campo={"tipo": "hidden", "name": "orden_id"}, valor="1"))  # solo un botón
        self.assertIsNone(self.aviso("Falta puesto", etiqueta="<p>%s</p>"))
        self.assertIsNone(self.aviso("Falta puesto", etiqueta='<p class="error" style="display: none">%s</p>'))
        self.assertIsNone(self.aviso("Falta puesto", etiqueta='<template><p class="error">%s</p></template>'))
        self.assertIsNone(self.aviso("Elige un producto", pagina='<form method="post"><input name="nombre" list="l"><datalist id="l"></datalist></form>'))

    def test_a_un_boton_sin_campos_se_le_pide_un_dato(self):
        # m4334: «Entregar» contestaba «Fecha: escribe una fecha válida.» sin tener dónde escribirla: ninguna orden se podía entregar
        oculto = {"tipo": "hidden", "name": "csrf_token"}
        for dicho in ("Fecha: escribe una fecha válida.", "Cantidad: escribe un número.", "Falta Nota.", "Elige Mecánico."):
            malo = self.aviso(dicho, campo=oculto, valor="abc")
            self.assertIsNotNone(malo, dicho)
            self.assertIn("el botón nunca funciona", malo["pista"])
        for dicho in ("Falta el pago", "Falta abrir la caja", "La cuenta tiene un saldo pendiente.", "Esta orden ya no está activa.",
                      "No hay suficiente Producto: quedan 0.", "Elige la sucursal donde trabaja.", "Faltan 3 unidades"):
            self.assertIsNone(self.aviso(dicho, campo=oculto, valor="abc"), dicho)
        self.assertIsNone(self.aviso("Falta Nota.", campo=oculto, valor=""))  # un oculto vacío lo puede llenar un script

    def test_un_aviso_que_quedo_de_un_envio_anterior_no(self):
        # m4330: un envío dio 500, su aviso quedó pendiente y apareció en la respuesta del siguiente
        self.assertIsNone(self.aviso("Elige Mecánico.", al_repetir='<p class="aviso ok">Guardado</p>' + self.ALTA))

    def test_si_un_script_puede_poner_lo_que_falta_no(self):
        script = "<script>document.querySelector('form').addEventListener('submit', e => { e.preventDefault() })</script>"
        self.assertIsNone(self.aviso("Falta puesto", pagina=self.ALTA + script))

    def test_el_app_js_de_la_base_no_calla_los_rechazos(self):
        # m4331: su buscador sin name y sus form[data-...] callaban todo en las apps hechas sobre la base
        js = (Path(rechazos.__file__).parent / "bases" / "negocio" / "static" / "app.js").read_text(encoding="utf-8")
        pagina = f"{self.ALTA}<script>{js}</script>"
        self.assertIsNotNone(self.aviso("Falta puesto.", pagina=pagina))
        codigo = js + "\ni.name = 'puesto';"  # un script que sí puede poner el campo
        self.assertIsNone(self.aviso("Falta puesto.", pagina=f"{self.ALTA}<script>{codigo}</script>"))

    def test_una_regla_de_fechas_o_cantidades_no(self):
        for dicho in ("Elige una fecha a partir de mañana.", "Elige una hora dentro del horario.", "Selecciona al menos un producto",
                      "Elige una fecha que no haya pasado", "La fecha es obligatoria antes del cierre", "Selecciona un día entre semana",
                      "Elige un horario sin reservas."):
            self.assertIsNone(self.aviso(dicho), dicho)

    def test_la_nota_de_una_pantalla_de_confirmacion_no(self):
        nota = '<p class="mensaje">La puntualidad es obligatoria.</p>'

        def enviar(respuesta, redirigido):
            r = self.web(self.ALTA, respuesta)
            r.redirigido = redirigido
            return rechazos.de_formulario(r, "enviar", "/", r.base, r.base + "x", formulario(campos=[self.TEXTO]), [("nombre", "Prueba")],
                                          SimpleNamespace(texto=self.ALTA), 200, respuesta, r.base + "x")

        self.assertIsNone(enviar("<h1>Turno reservado</h1>" + nota, False))  # otra pantalla, sin redirigir
        self.assertIsNotNone(enviar(nota + self.ALTA, False))  # vuelve a pintar el formulario
        self.assertIsNotNone(enviar(nota, True))  # redirige a otra parte con el aviso
        for bien in ('<p class="aviso ok">Listo</p>', '<div class="alert alert-success">Hecho</div>', '<p class="aviso">Cita registrada</p>'):
            self.assertIsNone(enviar(bien + nota + self.ALTA, True), bien)
        self.assertIsNotNone(enviar('<p class="aviso">No se ha guardado</p>' + nota, True))

    def test_el_paso_siguiente_de_un_asistente_no(self):
        # los datos viajan en campos ocultos y el aviso pide lo del paso que viene
        aviso = '<p class="aviso">Selecciona un horario para Prueba</p><form method="post">'
        paso2 = aviso + '<input type="hidden" name="nombre" value="Prueba"><select name="hora"></select></form>'

        def enviar(respuesta):
            r = self.web(self.ALTA, respuesta)
            r.redirigido = False
            return rechazos.de_formulario(r, "enviar", "/", r.base, r.base + "x", formulario(campos=[self.TEXTO]), [("nombre", "Prueba")],
                                          SimpleNamespace(texto=self.ALTA), 200, respuesta, r.base + "x")

        self.assertIsNone(enviar(paso2))
        self.assertIsNotNone(enviar(paso2.replace('type="hidden" ', "")))  # el mismo campo, otra vez a la vista

    def test_un_campo_opcional_vacio_no_calla_los_demas(self):
        pantalla = ('<form method="post"><label>Nombre <input name="nombre"></label>'
                    '<label>Categoría <select name="categoria_id"><option value="">Ninguna</option></select></label></form>')
        campos = [self.TEXTO, {"tipo": "select", "name": "categoria_id"}]

        def aviso(dicho):
            respuesta = f'<p class="aviso error">{dicho}</p>{pantalla}'
            r = self.web(pantalla, respuesta)
            return rechazos.de_formulario(r, "enviar", "/", r.base, r.base + "x", formulario(campos=campos),
                                          [("nombre", "Prueba"), ("categoria_id", "")], SimpleNamespace(texto=pantalla), 200,
                                          respuesta, r.base + "x")

        self.assertIsNotNone(aviso("Falta stock máximo."))
        self.assertIsNone(aviso("Elige una categoría."))

    def test_la_opcion_de_relleno_de_un_select_no_es_un_dato(self):
        # «-- Seleccione un cliente --» con value="0": quien usa la web elige otra; si solo está ella, no hay nada que elegir
        opciones = [{"valor": "0", "texto": "-- Seleccione un cliente --", "desactivada": False},
                    {"valor": "1", "texto": "Ana", "desactivada": False}]
        campo = {"tipo": "select", "name": "cliente", "value": "0", "opciones": opciones}
        solo = {**campo, "opciones": opciones[:1]}
        self.assertEqual(recorrido_web.valor_de_campo(campo, "2026-01-01"), "1")
        self.assertEqual(recorrido_web.valor_de_campo(solo, "2026-01-01"), "0")
        self.assertIsNone(self.aviso("Selecciona un cliente", campo=solo, valor="0"))
        # control: con un cliente de verdad elegido, pedirlo otra vez sí es un defecto
        self.assertIsNotNone(self.aviso("Selecciona un cliente", campo=campo, valor="1"))

    def test_el_aviso_informativo_del_paso_siguiente_no(self):
        def enviar(clase, despues_del_aviso):
            respuesta = f'<div class="alert alert-{clase}">Selecciona los productos</div>{despues_del_aviso}'
            r = self.web(self.ALTA, respuesta)
            return rechazos.de_formulario(r, "enviar", "/", r.base, r.base + "x", formulario(campos=[self.TEXTO]), [("nombre", "Prueba")],
                                          SimpleNamespace(texto=self.ALTA), 200, respuesta, r.base + "x")

        self.assertIsNone(enviar("info", "<h1>Pedido 1</h1>"))
        # controles: pintado como error, o como información sobre el mismo formulario, sigue siendo que no guardó
        self.assertIsNotNone(enviar("danger", "<h1>Pedido 1</h1>"))
        self.assertIsNotNone(enviar("info", self.ALTA))

    # Las dos listas largas: lo que sí es un dato que la pantalla no envía y lo que es el negocio, una regla o un permiso.
    SI_FALTA = (
        "Falta puesto", "Falta el nombre", "Faltan datos", "Faltan campos por completar", "Falta el número de teléfono",
        "Falta el número de mesa", "Falta el formato", "Falta la fecha de validez", "Falta el dígito de control", "Falta la letra del DNI",
        "Falta stock máximo.", "Falta el stock mínimo", "Falta capacidad del salon", "Falta el número de documento en el formulario",
        "Faltan datos para guardar", "Elige un ingrediente", "Selecciona los ingredientes", "Elige un rol de la lista.",
        "El motivo es obligatorio.", "El tipo de permiso es obligatorio", "El nombre de la sesión es obligatorio",
        "Este campo es obligatorio.", "Completa este campo, es obligatorio", "Esta información es obligatoria",
        "El saldo inicial es obligatorio", "Las existencias son obligatorias", "El puesto es un campo obligatorio",
        "Los campos teléfono y puesto son requeridos", "Todos los campos son obligatorios", "Completa todos los campos",
        "Debes completar todos los campos", "Por favor, llena todos los campos", "Rellene los campos obligatorios",
        "Debe seleccionar un puesto", "Debes elegir un puesto", "Tienes que seleccionar un puesto", "Nombre y puesto obligatorios",
        "Campos obligatorios incompletos", "Campos obligatorios", "Missing role", "Position is required", "This field is required.",
        "All fields are required", "Name and position are required",
    )
    NO_FALTA = (
        # existencias y dinero
        "No hay stock suficiente", "Falta abrir la caja", "Falta dinero en caja", "Faltan ingredientes para preparar el plato",
        "Faltan ingredientes", "Falta stock", "Falta stock para ese pedido", "Falta efectivo en la caja para el vuelto",
        "Falta materia prima para producir", "Faltan materiales", "Faltan insumos", "Faltan fondos", "Falta saldo en la cuenta",
        "Falta mercadería en el depósito", "Falta personal para ese turno", "Falta margen en esa fecha", "Elige un producto con stock",
        "Debes elegir un producto con saldo", "Es obligatorio tener saldo", "More ingredients are required",
        # repetidos, reglas de fechas, cantidades y negocio
        "Ya existe un empleado con ese nombre", "Elige otro nombre", "Elige un vehículo de ese cliente", "Elige una hora disponible",
        "Debe seleccionar un horario disponible", "Debes elegir una fecha futura", "Debes seleccionar al menos un producto",
        # formato del dato inventado
        "El nombre y el DNI son obligatorios (el DNI solo admite números)", "El teléfono es obligatorio y debe tener diez dígitos",
        "Completa todos los campos correctamente", "El email es obligatorio y debe ser válido", "La fecha es obligatoria (formato DD/MM/AAAA)",
        "La contraseña es obligatoria y tiene que tener ocho caracteres", "El precio es obligatorio y no puede ser negativo",
        "La cantidad es obligatoria y debe ser un número", "El código es obligatorio, solo letras",
        "Las contraseñas son obligatorias y deben coincidir", "Name is required and must be at least three characters",
        "A valid email is required", "Price is required and must be a number", "Phone is required (digits only)",
        "Los datos son obligatorios y tienen que ser correctos", "Elige una contraseña más larga",
        # permisos y sesión
        "Es obligatorio iniciar sesión", "Debes iniciar sesión", "Es obligatorio abrir la caja", "Login is required",
        "Authentication is required", "Admin permissions are required", "Supervisor approval is required",
    )

    def test_frases_de_un_dato_que_falta(self):
        for dicho in self.SI_FALTA:
            self.assertIsNotNone(self.aviso(dicho), dicho)

    def test_frases_del_negocio_de_formato_o_de_permisos(self):
        for dicho in self.NO_FALTA:
            self.assertIsNone(self.aviso(dicho), dicho)

    def test_de_una_lista_que_no_se_lee_tampoco_con_debe(self):
        pantalla = '<input list="p" name="nombre"><datalist id="p"><option value="Pan"></datalist>'
        self.assertIsNone(self.aviso("Debe seleccionar un producto", pagina=pantalla))

    def test_un_aviso_que_depende_de_lo_escrito_no(self):
        pantalla = '<form method="post"><label>Año <input name="anio"></label></form>'
        respuesta = '<p class="aviso error">Todos los campos son obligatorios</p>' + pantalla

        def probar(vale):
            r = self.web(pantalla, respuesta)
            r.pedir = lambda ruta, datos=None, *a, **k: (200, ruta, pantalla if datos is None or vale(dict(datos)["anio"]) else respuesta)
            return rechazos.de_formulario(r, "enviar", "/", r.base, r.base + "x", formulario(campos=[{"tipo": "text", "name": "anio"}]),
                                          [("anio", "Prueba")], SimpleNamespace(texto=pantalla), 200, respuesta, r.base + "x")

        self.assertIsNone(probar(str.isdigit))  # int("Prueba") fallaba: era el dato inventado
        self.assertIsNotNone(probar(lambda v: False))  # con cualquier dato sigue saliendo: falta algo

    def test_el_aviso_que_viaja_en_la_direccion_no_es_texto_fijo(self):
        respuesta = '<div class="alert alert-danger">Falta puesto</div>' + self.ALTA

        def probar(cola, sale):
            r = self.web(self.ALTA, respuesta)
            r.pedir = lambda ruta, datos=None, *a, **k: (200, ruta, respuesta if datos is not None or sale(ruta) else self.ALTA)
            return rechazos.de_formulario(r, "enviar", "/", r.base, r.base + "x", formulario(campos=[self.TEXTO]), [("nombre", "Prueba")],
                                          SimpleNamespace(texto=self.ALTA), 200, respuesta, r.base + cola)

        self.assertIsNotNone(probar("?error=Falta+puesto", lambda u: "error=" in u))
        self.assertIsNotNone(probar("?v=2&error=1", lambda u: "error=1" in u))
        self.assertIsNotNone(probar("?que=Falta%20puesto", lambda u: "que=" in u))
        self.assertIsNone(probar("?id=3&error=1", lambda u: "id=3" in u))  # una nota fija de esa ficha: el resto de la consulta se conserva

    def test_el_aviso_en_una_lista(self):
        for lista in ("<ul class=flashes><li>%s</li></ul>", '<ul class="flashes">\n  <li>%s</li>\n</ul>', '<ol class="errorlist"><li>%s</li></ol>',
                      "<div class=flash>%s</div>", "<div role=alert>%s</div>"):
            self.assertIsNotNone(self.aviso("Falta puesto.", etiqueta=lista), lista)
        for lista in ("<ul class=flashes hidden><li>%s</li></ul>", "<ul class=menu><li>%s</li></ul>",
                      '<ul class="flashes"><li style="display:none">%s</li></ul>'):
            self.assertIsNone(self.aviso("Falta puesto.", etiqueta=lista), lista)


FALTA = r'''from flask import Flask, flash, redirect, render_template_string, request

app = Flask(__name__)
app.secret_key = "solo-pruebas"
AVISOS = '{% for t, m in get_flashed_messages(with_categories=true) %}<p class="aviso {{ t }}" role="alert">{{ m }}</p>{% endfor %}'


def pantalla(cuerpo):
    return render_template_string(AVISOS + cuerpo)


@app.route("/")
def inicio():
    return pantalla('<a href="/alta">Alta</a> <a href="/repetido">Repetido</a> <a href="/turno">Turno</a>')


@app.route("/turno", methods=["GET", "POST"])
def turno():
    if request.method == "POST":  # confirma en su propia pantalla, sin redirigir, con una nota que parece un rechazo
        return pantalla('<h1>Turno reservado</h1><p class="mensaje">La puntualidad es obligatoria.</p>')
    return pantalla('<form method="post"><input name="nombre" required><button type="submit">Reservar</button></form>')


@app.route("/alta", methods=["GET", "POST"])
def alta():
    if request.method == "POST":
        if not request.form.get("puesto"):
            flash("Falta puesto.", "error")
        return redirect(request.referrer or "/sin-referer")  # como la base: sin Referer el recorrido acababa en otra parte
    return pantalla('<form method="post"><input name="nombre" required><button type="submit">Guardar</button></form>')


@app.route("/repetido", methods=["GET", "POST"])
def repetido():
    if request.method == "POST":
        flash("Ya existe un empleado con ese nombre", "error")
        return redirect("/repetido")
    return pantalla('<form method="post"><input name="nombre" required><button type="submit">Guardar</button></form>')


app.run(port=5000)
'''


VUELVE = '''from flask import Flask, abort, redirect, request, session

app = Flask(__name__)
app.secret_key = "x"
USUARIOS = {"admin": ("admin123", "admin")}


@app.route("/")
def inicio():
    return '<a href="/panel">Ir</a>'


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = USUARIOS.get(request.form["usuario"])
        if u and u[0] == request.form["password"]:
            session["u"] = request.form["usuario"]
            return redirect("/panel")
    return '<form method="post"><input name="usuario"><input type="password" name="password"><button type="submit">Entrar</button></form>'


@app.route("/panel")
def panel():
    if "u" not in session:
        return redirect("/login")
    return '<a href="/usuarios">Usuarios</a> <a href="/caja">Caja</a>'


@app.route("/caja")
def caja():
    return "<h1>Caja</h1>" if "u" in session else redirect("/login")


@app.route("/usuarios", methods=["GET", "POST"])
def usuarios():
    if "u" not in session:
        return redirect("/login")
    if USUARIOS[session["u"]][1] != "admin":
        abort(403)
    if request.method == "POST":
        USUARIOS[request.form["usuario"]] = (request.form["password"], request.form["rol"])
        return redirect(request.referrer)  # sin «Referer» aquí se rompe
    return ('<form method="post" action="/usuarios"><label>Usuario <input name="usuario" required></label>'
            '<label>Clave <input type="password" name="password" required></label><label>Rol <select name="rol">'
            '<option value="admin">Administrador</option><option value="empleado">Empleado</option></select></label>'
            '<button type="submit">Crear</button></form>')


if __name__ == "__main__":
    app.run(port=5050)
'''


@unittest.skipUnless(PY_FLASK, "sin un Python con Flask")
@unittest.skipUnless(CONECTADO, "el recorrido aún no usa agente/rechazos.py")
class ConLaWeb(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="test_rechazos_"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def escribir(self, app):
        (self.dir / "app.py").write_text(app, encoding="utf-8")
        (self.dir / "static").mkdir(exist_ok=True)
        (self.dir / "static" / "app.js").write_text(APP_JS, encoding="utf-8")
        return self.dir / "app.py"

    def recorrer(self, app):
        return recorrido_web.recorrer(self.escribir(app), PY_FLASK, [])

    def test_enlace_405_y_formularios_rechazados(self):
        errores = self.recorrer(MALA)["errores"]
        self.assertEqual(sorted(e["estado"] for e in errores), [400, 400, 405, 415], errores)
        self.assertTrue(all(e["pista"] and e["traza"] == "" for e in errores))

    def test_el_alta_del_empleado_vuelve_a_la_pantalla_de_donde_vino(self):
        res = recorrido_web.recorrer(self.escribir(VUELVE), PY_FLASK, [("admin", "admin123")])
        self.assertTrue(res["empleado"], res["empleado_motivo"])

    def test_un_alta_que_pide_un_dato_que_la_pantalla_no_tiene(self):
        errores = self.recorrer(FALTA)["errores"]
        self.assertEqual(len(errores), 1, errores)
        self.assertIn("/alta", errores[0]["que"])
        self.assertIn("«Falta puesto.»", errores[0]["pista"])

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
